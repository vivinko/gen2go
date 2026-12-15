from fastapi import Depends
import asyncio
from langchain_core.language_models.llms import LLM
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.documents.base import Document
from langchain_community.retrievers import TavilySearchAPIRetriever
from langchain_google_community import GoogleSearchAPIWrapper
from langchain_core.tools import StructuredTool, BaseTool
from pydantic.v1 import Field, BaseModel, create_model
from langchain_classic.agents import AgentExecutor, create_tool_calling_agent
from langchain_experimental.agents.agent_toolkits import create_pandas_dataframe_agent
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware
from RestrictedPython import compile_restricted
from RestrictedPython.Eval import default_guarded_getiter, default_guarded_getitem
from RestrictedPython.Guards import guarded_iter_unpack_sequence, safer_getattr, safe_builtins, full_write_guard
from RestrictedPython.PrintCollector import PrintCollector
from google.ai.generativelanguage_v1beta.types import Tool as GenAITool
from typing import Optional, Callable, List
from decimal import Decimal
import requests
import json
import pandas as pd
import io
from enum import Enum
from sqlalchemy.orm import joinedload
from database import get_db, Prompt, Tool, ToolParam, Config, KnowledgeStore
from config import settings
from util.model_util import ModelUtil
from util.rag_util import RagUtil
from util.log_util import LogUtil, get_usage_tokens
from util.data_util import *
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_core.callbacks import BaseCallbackHandler
import tiktoken


class _QueueTokenCallback(BaseCallbackHandler):
    """Forward LLM token deltas to an asyncio.Queue for SSE."""
    def __init__(self, loop: asyncio.AbstractEventLoop, queue: asyncio.Queue, on_token=None):
        self._loop = loop
        self._queue = queue
        self._on_token = on_token

    def on_llm_new_token(self, token: str, **kwargs):
        try:
            if token:
                self._loop.call_soon_threadsafe(self._queue.put_nowait, {"output": token})
                if callable(self._on_token):
                    try:
                        self._on_token(token)
                    except Exception:
                        pass
        except Exception:
            pass

class ToolMode(Enum):
    NONE = 0
    AGENT_EXECUTOR = 1
    LANG_GRAPH = 2

class DataAnalysisMode(Enum):
    NONE = 0
    PROMPT = 1
    PANDAS = 2


class ForceToolUseMiddleware(AgentMiddleware):
    def __init__(self, tool_names: list[str]):
        self.tool_names = [name for name in tool_names if name]

    def _override_request(self, request):
        if not self.tool_names or not request.tools:
            return request

        used_tool_names = {
            getattr(message, 'name', None)
            for message in request.messages
            if isinstance(message, ToolMessage)
        }
        remaining_tool_names = [
            tool_name for tool_name in self.tool_names
            if tool_name not in used_tool_names
        ]
        if remaining_tool_names:
            remaining_tools = [
                tool for tool in request.tools
                if getattr(tool, 'name', None) in remaining_tool_names
            ]
            if remaining_tools:
                request = request.override(
                    tools=remaining_tools,
                    tool_choice='any',
                )
            else:
                request = request.override(tool_choice='any')

        return request

    def wrap_model_call(self, request, handler):
        return handler(self._override_request(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self._override_request(request))


custom_globals = {
    '__builins__': safe_builtins,
    '_getiter_': default_guarded_getiter,
    '_getitem_': default_guarded_getitem,
    '_getattr_': safer_getattr,
    '_iter_unpack_sequence_': guarded_iter_unpack_sequence,
    '_write_': full_write_guard,
    '_print_': PrintCollector,
    'requests': requests,
}

class ApiTool(object):
    def __init__(self, tool: Tool, tool_params: list[ToolParam]):
        self.tool = tool
        self.tool_params = tool_params

    def build_func(self):
        def exec_func(**kwargs):
            params = {}
            for param in self.tool_params:
                params[param.param_key] = param.param_value
            if self.tool.api_method == 'GET':
                response = requests.get(self.tool.api_url, params=params)
            elif self.tool.api_method == 'POST':
                response = requests.get(self.tool.api_url, headers={
                    'Content-Type': 'application/json'
                }, json=params)
            return json.dumps(response.json(), ensure_ascii=False)
        return exec_func

    def structured_tool(self):
        structured_tool = StructuredTool.from_function(
            func=self.build_func(),
            name=self.tool.name,
            description=self.tool.description,
        )
        return structured_tool


class PandasTool(object):
    def __init__(self, llm: LLM, csv_data: Optional[str|list[str]|None], data: Optional[str|list[str]|None]):
        self.llm = llm
        self.csv_data = csv_data
        self.data = data
        self.df = []
        self.fields = {}
        self.fields['message'] = (str, Field(description='得たい情報などの質問をセットします'))
        self.param_model = create_model('ParamModel', **self.fields, __base__=BaseModel)

        if self.csv_data:
            if isinstance(self.csv_data, list):
                for i, csv in enumerate(self.csv_data):
                    csv_buffer = io.StringIO(csv)
                    self.df.append(pd.read_csv(csv_buffer))
            elif isinstance(self.csv_data, str):
                csv_buffer = io.StringIO(self.csv_data)
                self.df.append(pd.read_csv(csv_buffer))
        if self.data:
            if isinstance(self.data, list):
                for i, data in enumerate(self.data):
                    excel_buffer = base64_to_excel(data)
                    if excel_buffer:
                        self.df.append(pd.read_excel(excel_buffer))
            elif isinstance(self.data, str):
                excel_buffer = base64_to_excel(self.data)
                if excel_buffer:
                    self.df.append(pd.read_excel(excel_buffer))

        for df in self.df:
            result, message = self.is_dataframe_suitable(df)
            if not result:
                raise ValueError(f'DataFrame is not suitable: {message}')

    def is_dataframe_suitable(self, df):
        print(f'Checking DataFrame suitability: {df.shape}')
        # 1. 行数・列数が極端に少ないまたは多い
        if df.shape[0] < 5 or df.shape[1] < 2:
            return False, "データ数が少なすぎます"
        if df.shape[0] > 50000 or df.shape[1] > 50:
            return False, "データ数が多すぎます"
        # 2. すべての列がobject型（文字列）かどうか
        if all(df.dtypes == 'object'):
            return False, "すべてのカラムが文字列型です"
        # 3. 欠損値が多すぎる列
        for col in df.columns:
            if df[col].isnull().mean() > 0.5:
                return False, f"{col} に欠損値が多すぎます"
        return True, "問題ありません"

    def build_func(self):
        def exec_func(message):
            if len(self.df) > 1:
                agent = create_pandas_dataframe_agent(self.llm, self.df, verbose=True, allow_dangerous_code=True, agent_type='tool-calling')
                result = agent.invoke(message)
                return result['output']
            elif len(self.df) == 1:
                agent = create_pandas_dataframe_agent(self.llm, self.df[0], verbose=True, allow_dangerous_code=True, agent_type='tool-calling')
                result = agent.invoke(message)
                return result['output']
            else:
                return None
        return exec_func
    
    def structured_tool(self):
        structured_tool = StructuredTool.from_function(
            func=self.build_func(),
            name='DataAnalysis',
            description='準備されたデータから質問に応じたデータ分析結果を返します',
            args_schema=self.param_model,
        )
        return structured_tool


class ExecCodeTool(object):
    def __init__(self, tool: Tool, tool_params: list[ToolParam]):
        self.tool = tool
        self.tool_params = tool_params

        self.fields = {}
        for param in self.tool_params:
            self.fields[param.param_key] = (str, Field(default=param.param_value, description=param.description))
        self.param_model = create_model('ParamModel', **self.fields, __base__=BaseModel)

    def build_func(self):
        def exec_func(**kwargs):
            compiled_code = compile_restricted(self.tool.exec_code, '<inline>', 'exec')
            exec_scope = custom_globals.copy()
            exec_scope.update(kwargs)
            exec(compiled_code, exec_scope, exec_scope)
            result = exec_scope[self.tool.name](**kwargs)
            return result
        return exec_func

    def structured_tool(self):
        structured_tool = StructuredTool.from_function(
            func=self.build_func(),
            name=self.tool.name,
            description=self.tool.description,
            args_schema=self.param_model,
        )
        return structured_tool


class InvokePromptTool(object):
    def __init__(self, tool: Tool, invoke_prompt: Prompt):
        self.tool = tool
        self.invoke_prompt = invoke_prompt

        self.fields = {}
        self.fields['message'] = (str, Field(description='取得したい情報などの質問をセットします'))
        self.param_model = create_model('ParamModel', **self.fields, __base__=BaseModel)

    def build_func(self):
        def exec_func(message):
            url = f'{settings.API_ROOT}/{self.invoke_prompt.identifier}/generate'
            params = {
                'prompt': message,
            }
            response = requests.post(url, headers={
                'Content-Type': 'application/json',
                'x-api-key': self.invoke_prompt.api_key,
            }, json=params)
            result = response.json()
            return result['ai_message']
        return exec_func

    def structured_tool(self):
        structured_tool = StructuredTool.from_function(
            func=self.build_func(),
            name=self.tool.name,
            description=self.tool.description,
            args_schema=self.param_model,
        )
        return structured_tool


class KnowledgeStoreTool(object):
    def __init__(self, prompt: Prompt, rag_util: RagUtil, context_callback: Optional[Callable[[str, str, List[Document]], None]] = None):
        self.prompt = prompt
        self.rag_util = rag_util
        self.store = prompt.knowledge_stores
        self.context_callback = context_callback

        self.fields = {}
        self.fields['message'] = (str, Field(description='取得したい情報などの質問をセットします'))
        self.param_model = create_model('ParamModel', **self.fields, __base__=BaseModel)

    def build_func(self):
        def exec_func(message):
            query_engine = None
            retriever = None
            if self.store.indexer_mode == 'llama-index':
                store_rag = {
                    'alpha': getattr(self.store, 'alpha', None),
                    'sparse_top_k': getattr(self.store, 'sparse_top_k', None),
                    'similarity_cutoff': getattr(self.store, 'similarity_cutoff', None),
                    'metadata_filter_mode': getattr(self.store, 'metadata_filter_mode', None),
                }
                query_engine = self.rag_util.get_query_engine(
                    self.store,
                    use_hybrid_search=self.prompt.use_hybrid_search,
                    top_k=self.prompt.top_k,
                    reranker_top_n=self.prompt.reranker_top_n,
                    alpha=store_rag.get('alpha'),
                    sparse_top_k=store_rag.get('sparse_top_k'),
                    similarity_cutoff=store_rag.get('similarity_cutoff'),
                    metadata_filter_mode=store_rag.get('metadata_filter_mode', 'none'),
                    raw_query=f'{self.prompt.system_message}\n{message}',
                    use_rag_tool=True,
                )
            else:
                vector = self.rag_util.get_vector(self.store)
                retriever = vector.as_retriever()
            (key, rag_message, current_context_docs) = self.rag_util.invoke(message, retriever=retriever, query_engine=query_engine)
            #print(current_context_docs)
            if callable(self.context_callback):
                try:
                    self.context_callback('knowledge_store', message, current_context_docs)
                except Exception:
                    pass
            context = []
            for i in range(0, len(current_context_docs)):
                context.append(current_context_docs[i].page_content)
            return '%s\n"""%s"""' % ('「%s」については、下記の情報を参考にしてください。' % message, '\n\n'.join(context))
        return exec_func

    def structured_tool(self):
        description = self.store.description
        if description is None or description == '':
            description = '%sについての情報を得ることができます。' % self.store.name
        structured_tool = StructuredTool.from_function(
            func=self.build_func(),
            name='KnowledgeStoreTool',
            description=description,
            args_schema=self.param_model,
        )
        return structured_tool


class SearchEngineTool(object):
    def __init__(self, prompt: Prompt, rag_util: RagUtil, context_callback: Optional[Callable[[str, str, List[Document]], None]] = None):
        self.prompt = prompt
        self.rag_util = rag_util
        self.search_engine = prompt.search_engines
        self.context_callback = context_callback

        self.fields = {}
        self.fields['message'] = (str, Field(description='取得したい情報などの質問をセットします'))
        self.param_model = create_model('ParamModel', **self.fields, __base__=BaseModel)

    def build_func(self):
        def exec_func(message):
            query_engine = None
            retriever = None
            search = None
            if self.search_engine.id == 1:
                retriever = TavilySearchAPIRetriever(k=3, api_key=settings.TAVILY_API_KEY)
            elif self.search_engine.id == 2:
                # Google CSE (langchain_google_community.GoogleSearchAPIWrapper)
                # Some versions do not accept locale params; stick to supported args.
                try:
                    search = GoogleSearchAPIWrapper(
                        google_cse_id=settings.GOOGLE_CSE_ID,
                        google_api_key=settings.GOOGLE_CSE_API_KEY,
                        k=10,
                    )
                except Exception:
                    # If construction fails for any reason, fall back to None so we return guidance below
                    search = None
            (key, rag_message, current_context_docs) = self.rag_util.invoke(message, retriever=retriever, search=search, query_engine=query_engine)
            #print(current_context_docs)
            if callable(self.context_callback):
                try:
                    self.context_callback('search_engine', message, current_context_docs)
                except Exception:
                    pass
            context = []
            for i in range(0, len(current_context_docs)):
                context.append(current_context_docs[i].page_content)
            return '%s\n"""%s"""' % ('「%s」については、下記の情報を参考にしてください。' % message, '\n\n'.join(context))
        return exec_func

    def structured_tool(self):
        description = '検索エンジンで必要な情報を検索して得ることができます。'
        structured_tool = StructuredTool.from_function(
            func=self.build_func(),
            name='SearchEngineTool',
            description=description,
            args_schema=self.param_model,
        )
        return structured_tool


class ToolUtil(object):
    def __init__(self, model_util=Depends(ModelUtil), rag_util=Depends(RagUtil), log_util: LogUtil=Depends(LogUtil), db=Depends(get_db)):
        self.model_util: ModelUtil = model_util
        self.rag_util: RagUtil = rag_util
        self.log_util: LogUtil = log_util
        self.logger = self.log_util.get_logger()
        self.db = db
        self.tool_mode = ToolMode.NONE
        self.tools = []
        self.llm = None
        self.binded_llm = None
        self.tool_requests = []
        self.tool_responses = []
        self.force_tool_names = []
        # Reported usage tokens (accumulated across model calls)
        self.input_tokens = None
        self.output_tokens = None
        self._input_tokens_total = 0
        self._output_tokens_total = 0
        self._collected_context_docs: List[Document] = []
        self._context_doc_keys: set = set()
        self._context_docs_applied = False
        self.data_analysis_mode = DataAnalysisMode.NONE
        self.run_truncated = False
        try:
            from config import settings
            self.recursion_limit = int(getattr(settings, 'TOOL_RECURSION_LIMIT', '40') or '40')
        except Exception:
            self.recursion_limit = 40
        try:
            self._enc = tiktoken.get_encoding(settings.TOKEN_COUNT_ENCODING)
        except Exception:
            self._enc = None

    def _collect_context_docs(self, source_type: str, query: str, docs: Optional[List[Document]]) -> None:
        if not docs:
            return
        for doc in docs:
            try:
                page_content = getattr(doc, 'page_content', None)
            except Exception:
                page_content = None
            if not page_content:
                continue
            try:
                metadata = dict(getattr(doc, 'metadata', {}) or {})
            except Exception:
                metadata = {}
            if source_type and 'context_source' not in metadata:
                metadata['context_source'] = source_type
            if query and 'context_query' not in metadata:
                metadata['context_query'] = query
            key = self._make_context_key(metadata, page_content)
            if key in self._context_doc_keys:
                continue
            self._context_doc_keys.add(key)
            self._collected_context_docs.append(Document(page_content=page_content, metadata=metadata))

    @staticmethod
    def _make_context_key(metadata: dict, page_content: str):
        source_hint = metadata.get('knowledge_document_identifier') or metadata.get('source') or metadata.get('title') or ''
        source_hint = str(source_hint)
        source_type = str(metadata.get('context_source') or '')
        snippet = (page_content or '')[:120]
        return (source_type, source_hint, snippet)

    @staticmethod
    def _context_doc_to_log(doc: Document, knowledge_store: Optional[KnowledgeStore]):
        context_log = {
            'page_content': getattr(doc, 'page_content', None),
        }
        try:
            metadata = dict(getattr(doc, 'metadata', {}) or {})
        except Exception:
            metadata = {}
        for meta_key, meta_value in metadata.items():
            if isinstance(meta_value, Decimal):
                context_log[meta_key] = float(meta_value)
            else:
                context_log[meta_key] = meta_value
        if knowledge_store and 'knowledge_store_identifier' not in context_log:
            context_log['knowledge_store_identifier'] = str(knowledge_store.identifier)
        return context_log

    def apply_tool_context(self, context_docs: Optional[List[Document]]) -> None:
        if context_docs is None or not self._collected_context_docs or self._context_docs_applied:
            return
        context_docs.extend(self._collected_context_docs)
        self._context_docs_applied = True

    @staticmethod
    def _parse_bool(value: Optional[str]) -> Optional[bool]:
        if value is None:
            return None
        normalized = value.strip().lower()
        if normalized in {'true', '1', 'yes', 'on'}:
            return True
        if normalized in {'false', '0', 'no', 'off'}:
            return False
        return None

    @staticmethod
    def _parse_float(value: Optional[str]) -> Optional[float]:
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _get_attr(row, attr_names: list[str]):
        for attr_name in attr_names:
            try:
                value = getattr(row, attr_name, None)
            except Exception:
                value = None
            if value is not None:
                return value
        return None

    def _should_force_tool_use(self, row, attr_names: Optional[list[str]] = None) -> bool:
        force_value = self._get_attr(row, attr_names or ['force_tool_use'])
        force_enabled = self._parse_bool(str(force_value)) if force_value is not None else None
        if force_enabled is None:
            force_enabled = bool(force_value) if not isinstance(force_value, str) else False
        return force_enabled

    async def _extend_with_mcp_tools(self, tool: Tool, params_map: dict[str, str]) -> None:
        endpoint = tool.api_url
        if not endpoint:
            self.logger.warning('MCP client tool %s skipped: endpoint not configured', tool.name)
            return

        transport = tool.api_method or 'streamable_http'
        connection: dict[str, object] = {
            'transport': transport,
            'url': endpoint
        }

        # Optional timeout handling (streamable_http uses timedeltas, SSE uses float seconds)
        timeout_value = self._parse_float(params_map.get('timeout_seconds'))
        sse_timeout_value = self._parse_float(params_map.get('sse_read_timeout_seconds'))
        if timeout_value is not None:
            if transport == 'streamable_http':
                from datetime import timedelta

                connection['timeout'] = timedelta(seconds=timeout_value)
            else:
                connection['timeout'] = timeout_value
        if sse_timeout_value is not None:
            if transport == 'streamable_http':
                from datetime import timedelta

                connection['sse_read_timeout'] = timedelta(seconds=sse_timeout_value)
            else:
                connection['sse_read_timeout'] = sse_timeout_value

        headers: dict[str, str] = {}
        access_token = params_map.get('access_token')
        if access_token:
            headers['Authorization'] = f'Bearer {access_token}'
        headers_json = params_map.get('headers')
        if headers_json:
            try:
                parsed_headers = json.loads(headers_json)
                if isinstance(parsed_headers, dict):
                    for key, value in parsed_headers.items():
                        headers[str(key)] = str(value)
                else:
                    self.logger.warning('headers for MCP tool %s must be a JSON object', tool.name)
            except json.JSONDecodeError:
                self.logger.warning('Invalid headers JSON for MCP tool %s', tool.name)
        if headers:
            connection['headers'] = headers

        server_name = tool.name or f'mcp_{tool.id}'
        client = MultiServerMCPClient({server_name: connection})

        try:
            remote_tools: list[BaseTool] = await client.get_tools(server_name=server_name)
        except Exception as exc:
            self.logger.error('Failed to load MCP tools from %s: %s', server_name, exc, exc_info=True)
            return

        if not remote_tools:
            self.logger.warning('No MCP tools available from %s', server_name)
            return

        for remote_tool in remote_tools:
            remote_tool.name = getattr(remote_tool, 'name', None) or 'remote_tool'
            metadata = getattr(remote_tool, 'metadata', None)
            try:
                if isinstance(metadata, dict):
                    metadata.setdefault('mcp_server', server_name)
                else:
                    remote_tool.metadata = {'mcp_server': server_name}
            except Exception:
                pass

        self.tools.extend(remote_tools)

    async def bind_tools(self, llm, prompt: Prompt, csv_data: Optional[str|list[str]|None], data: Optional[str|list[str]|None]):
        self.llm = llm
        # reset flags for each request
        self.run_truncated = False
        self._input_tokens_total = 0
        self._output_tokens_total = 0
        self.input_tokens = None
        self.output_tokens = None
        self.tool_mode = ToolMode.NONE
        self.data_analysis_mode = DataAnalysisMode.NONE
        self.binded_llm = None
        self.tools = []
        self.tool_requests = []
        self.tool_responses = []
        self.force_tool_names = []
        tools: list[Tool] = self.db.query(Tool).filter(Tool.prompt_id == prompt.id, Tool.enabled == True).all()
        for tool in tools:
            tool_params: list[ToolParam] = self.db.query(ToolParam).filter(ToolParam.tool_id == tool.id).all()
            self.logger.debug(tool.tool_type)
            if tool.tool_type == 'exec_code':
                exec_code_tool = ExecCodeTool(tool, tool_params)
                structured_tool = exec_code_tool.structured_tool()
                self.tools.append(structured_tool)
                if self._should_force_tool_use(tool):
                    self.force_tool_names.append(structured_tool.name)
            elif tool.tool_type == 'api':
                api_tool = ApiTool(tool, tool_params)
                structured_tool = api_tool.structured_tool()
                self.tools.append(structured_tool)
                if self._should_force_tool_use(tool):
                    self.force_tool_names.append(structured_tool.name)
            elif tool.tool_type == 'invoke_prompt':
                invoke_prompt = self.db.query(Prompt).filter(Prompt.id == tool.invoke_prompt_id).first()
                invoke_prompt_tool = InvokePromptTool(tool, invoke_prompt)
                structured_tool = invoke_prompt_tool.structured_tool()
                self.tools.append(structured_tool)
                if self._should_force_tool_use(tool):
                    self.force_tool_names.append(structured_tool.name)
            elif tool.tool_type == 'mcp_client':
                params_map = {param.param_key: param.param_value for param in tool_params}
                await self._extend_with_mcp_tools(tool, params_map)
            elif tool.tool_type == 'forward_prompt':
                pass

        if (csv_data or data) and prompt.use_data_agent:
            # アカウント設定の取得
            config = {}
            rows = self.db.query(Config).filter(Config.auth_group == prompt.auth_group).all()
            for row in rows:
                if row.config_value is not None and row.config_value != '':
                    config[row.config_key] = row.config_value
            model = self.model_util.get_model(prompt, config, 0)
            try:
                pandas_tool = PandasTool(model['llm'], csv_data, data)
                if pandas_tool.df and len(pandas_tool.df) > 0:
                    self.tools.append(pandas_tool.structured_tool())
                    self.tool_mode = ToolMode.AGENT_EXECUTOR
                    self.data_analysis_mode = DataAnalysisMode.PANDAS
            except ValueError as e:
                print(e)
                self.data_analysis_mode = DataAnalysisMode.PROMPT

        self.logger.debug('KnowledgeStore: %s, SearchEngine: %s, use_rag_tool: %s, data_analysis_mode: %s' % (prompt.knowledge_stores, prompt.search_engines, prompt.use_rag_tool, self.data_analysis_mode))
        if prompt.knowledge_stores and (prompt.use_rag_tool or self.data_analysis_mode != DataAnalysisMode.NONE):
            self.logger.debug('Adding KnowledgeStoreTool')
            # promptの再取得（遅延ロードをさせない）
            prompt = self.db.query(Prompt).filter(Prompt.id == prompt.id).options(joinedload(Prompt.knowledge_stores).joinedload(KnowledgeStore.ai_models)).first()
            knowledge_store_tool = KnowledgeStoreTool(prompt, self.rag_util, context_callback=self._collect_context_docs)
            structured_tool = knowledge_store_tool.structured_tool()
            self.tools.append(structured_tool)
            force_rag_tool_use = self._should_force_tool_use(prompt, ['force_rag_tool_use'])
            self.logger.debug('force_rag_tool_use: %s', force_rag_tool_use)
            if force_rag_tool_use:
                self.force_tool_names.append(structured_tool.name)
        if prompt.search_engines:
            # promptの再取得（遅延ロードをさせない）
            prompt = self.db.query(Prompt).filter(Prompt.id == prompt.id).options(joinedload(Prompt.search_engines)).first()
            if len(self.tools) < 1 and self.data_analysis_mode == DataAnalysisMode.NONE and prompt.search_engines.id == 1:
                # LLM組み込み
                try:
                    options = json.loads(prompt.ai_models.options)
                except json.decoder.JSONDecodeError:
                    options = {}
                if prompt.ai_models.ai_model_class == 'OPENAI' or prompt.ai_models.ai_model_class == 'OPENAI_REASONING':
                    if 'web_search_preview' in options and options['web_search_preview'] is True:
                        self.tools.append({'type': 'web_search_preview'})
                #elif prompt.ai_models.ai_model_class == 'GOOGLE':
                #    self.tools.append(GenAITool(google_search={}))
                elif prompt.ai_models.ai_model_class == 'ANTHROPIC':
                    self.tools.append({'type': 'web_search_20250305', 'name': 'web_search'})
            elif prompt.use_rag_tool:
                search_engine_tool = SearchEngineTool(prompt, self.rag_util, context_callback=self._collect_context_docs)
                self.tools.append(search_engine_tool.structured_tool())
        if self.force_tool_names:
            available_tool_names = {
                tool.name for tool in self.tools
                if isinstance(tool, BaseTool) and getattr(tool, 'name', None)
            }
            self.force_tool_names = [
                tool_name for tool_name in self.force_tool_names
                if tool_name in available_tool_names
            ]
            self.logger.info('force_tool_names:%s', self.force_tool_names)
        if len(self.tools) > 0:
            if self.tool_mode == ToolMode.AGENT_EXECUTOR:
                if self.force_tool_names:
                    self.logger.warning('Forced tool use is only supported in LANG_GRAPH mode')
                self.binded_llm = llm.bind_tools(self.tools)
            else:
                self.tool_mode = ToolMode.LANG_GRAPH
        self.logger.debug('%s %s' % (self.tool_mode, self.tools,))
        return self.tool_mode
    
    def agent_executor(self, input_messages):
        agent = create_tool_calling_agent(self.binded_llm, self.tools, input_messages)
        return AgentExecutor(agent=agent, tools=self.tools, verbose=True)

    def react_agent(self):
        middleware = []
        if self.force_tool_names:
            middleware.append(ForceToolUseMiddleware(self.force_tool_names))
        agent = create_agent(self.llm, self.tools, middleware=middleware)
        return agent

    # --- token accounting helpers ---
    def _count_tokens(self, text: str) -> int:
        try:
            if not text:
                return 0
            if self._enc is None:
                return len(text) // 3 + 1
            return len(self._enc.encode(text))
        except Exception:
            return max(1, len(text) // 3)

    def _record_output_token(self, token: str):
        try:
            n = self._count_tokens(token)
            self._output_tokens_total += n
            self.output_tokens = self._output_tokens_total or None
        except Exception:
            pass

    def _record_output_text(self, text: str):
        try:
            n = self._count_tokens(text)
            self._output_tokens_total += n
            self.output_tokens = self._output_tokens_total or None
        except Exception:
            pass

    def approximate_extra_input_tokens(self) -> int:
        total = 0
        try:
            max_items = 5
            max_per_item_tokens = 400
            # requests args
            if self.tool_requests:
                for req in self.tool_requests[:max_items]:
                    args = req.get('arguments') if isinstance(req, dict) else None
                    arg_text = ''
                    if isinstance(args, dict):
                        arg_text = args.get('message') or args.get('query') or ''
                    elif isinstance(args, str):
                        try:
                            parsed = json.loads(args)
                            if isinstance(parsed, dict):
                                arg_text = parsed.get('message') or parsed.get('query') or args
                            else:
                                arg_text = args
                        except Exception:
                            arg_text = args
                    if arg_text:
                        total += min(self._count_tokens(arg_text), max_per_item_tokens)
            # responses content
            if self.tool_responses:
                for res in self.tool_responses[:max_items]:
                    content = res.get('content') if isinstance(res, dict) else None
                    text = ''
                    if isinstance(content, str):
                        text = content
                    elif isinstance(content, list):
                        parts = []
                        for c in content:
                            if isinstance(c, dict) and c.get('type') == 'text':
                                parts.append(c.get('text') or '')
                            elif isinstance(c, str):
                                parts.append(c)
                        text = '\n'.join(parts)
                    if text:
                        total += min(self._count_tokens(text), max_per_item_tokens)
        except Exception:
            pass
        return total

    async def invoke(self, prompt_template, params):
        ai_messages = []
        if self.tool_mode == ToolMode.AGENT_EXECUTOR:
            response = await self.agent_executor(prompt_template).ainvoke(params)
            ai_messages.append(response['output'])
        elif self.tool_mode == ToolMode.LANG_GRAPH:
            input_messages = await prompt_template.ainvoke(params)
            step_count = 0
            agent = self.react_agent()
            async for step in agent.astream(input_messages, config={"recursion_limit": self.recursion_limit}):
                step_count += 1
                self.logger.debug(step)
                if 'tools' in step:
                    # ツールからのレスポンス
                    for message in step['tools']['messages']:
                        self.tool_responses.append({
                            'name': message.name,
                            'content': message.content,
                        })
                last_message = None
                if 'model' in step and step['model']['messages']:
                    last_message = step['model']['messages'][-1]
                    for message in step['model']['messages']:
                        if hasattr(message, 'additional_kwargs') and 'tool_calls' in message.additional_kwargs:
                            for tool_call in message.additional_kwargs['tool_calls']:
                                if tool_call['type'] == 'function':
                                    # ツールへのリクエスト
                                    self.tool_requests.append({
                                        'name': tool_call['function']['name'],
                                        'arguments': json.dumps(tool_call['function']['arguments'], ensure_ascii=False),
                                    })
                # Only perform token accounting and ai_messages append if last_message is present
                if last_message is not None:
                    (input_tokens, output_tokens) = get_usage_tokens(last_message)
                    try:
                        if isinstance(input_tokens, int):
                            self._input_tokens_total += input_tokens
                        if isinstance(output_tokens, int):
                            self._output_tokens_total += output_tokens
                        # expose totals via legacy fields
                        self.input_tokens = self._input_tokens_total or None
                        self.output_tokens = self._output_tokens_total or None
                    except Exception:
                        pass
                    if isinstance(last_message.content, str):
                        ai_messages.append(last_message.content)
                    elif isinstance(last_message.content, list):
                        for content in last_message.content:
                            if isinstance(content, str):
                                ai_messages.append(content)
                            elif isinstance(content, dict) and content.get('type') == 'text':
                                ai_messages.append(content.get('text') or "")
        # mark truncated if exceeded limit
        try:
            if step_count >= self.recursion_limit:
                self.run_truncated = True
        except Exception:
            pass
        #self.logger.debug(ai_messages)
        return '\n'.join(ai_messages)

    async def astream(self, prompt_template, params):
        chunk_size = 5
        if self.tool_mode == ToolMode.AGENT_EXECUTOR:
            response = await self.agent_executor(prompt_template).ainvoke(params)
            ai_message = response['output']
            for i in range(0, len(ai_message), chunk_size):
                yield {'output': ai_message[i:i+chunk_size]}
        elif self.tool_mode == ToolMode.LANG_GRAPH:
            input_messages = await prompt_template.ainvoke(params)
            loop = asyncio.get_running_loop()
            queue: asyncio.Queue = asyncio.Queue()

            def emit_text_from_content(content):
                try:
                    if isinstance(content, str):
                        if content:
                            loop.call_soon_threadsafe(queue.put_nowait, {'output': content})
                            self._record_output_text(content)
                    elif isinstance(content, list):
                        for part in content:
                            if isinstance(part, dict):
                                ptype = part.get('type')
                                if ptype == 'text':
                                    t = part.get('text') or ''
                                    if t:
                                        loop.call_soon_threadsafe(queue.put_nowait, {'output': t})
                                        self._record_output_text(t)
                                elif ptype == 'reasoning':
                                    summaries = part.get('summary') or []
                                    seg_id = part.get('id')
                                    for summary in summaries:
                                        text = summary.get('text') if isinstance(summary, dict) else None
                                        if text:
                                            loop.call_soon_threadsafe(queue.put_nowait, {'reasoning': text, 'segment_id': seg_id, 'phase': 'reasoning'})
                                elif ptype == 'web_search_call':
                                    action = part.get('action') or {}
                                    query = action.get('query') or ''
                                    seg_id = part.get('id')
                                    loop.call_soon_threadsafe(queue.put_nowait, {'reasoning': f"Searching: {query}", 'segment_id': seg_id, 'phase': 'tool:web_search_call'})
                            elif isinstance(part, str):
                                if part:
                                    loop.call_soon_threadsafe(queue.put_nowait, {'output': part})
                except Exception as e:
                    self.logger.error(e)

            def emit_reasoning_from_message(message):
                try:
                    if hasattr(message, 'content') and isinstance(message.content, list):
                        for part in message.content:
                            if isinstance(part, dict):
                                ptype = part.get('type')
                                if ptype == 'reasoning':
                                    summaries = part.get('summary') or []
                                    seg_id = part.get('id')
                                    for summary in summaries:
                                        text = summary.get('text') if isinstance(summary, dict) else None
                                        if text:
                                            loop.call_soon_threadsafe(queue.put_nowait, {'reasoning': text, 'segment_id': seg_id, 'phase': 'reasoning'})
                                elif ptype == 'web_search_call':
                                    action = part.get('action') or {}
                                    query = action.get('query') or ''
                                    seg_id = part.get('id')
                                    loop.call_soon_threadsafe(queue.put_nowait, {'reasoning': f"Searching: {query}", 'segment_id': seg_id, 'phase': 'tool:web_search_call'})
                except Exception as e:
                    self.logger.error(e)

            import json
            async def worker():
                try:
                    # Try callbacks-based token streaming first (async).
                    try:
                        if hasattr(self.llm, 'streaming'):
                            setattr(self.llm, 'streaming', True)
                    except Exception:
                        pass
                    agent = self.react_agent()
                    try:
                        step_count = 0
                        cb = _QueueTokenCallback(loop, queue, on_token=self._record_output_token)
                        async for step in agent.astream(input_messages, config={"callbacks": [cb], "recursion_limit": self.recursion_limit}):
                            step_count += 1
                            if 'tools' in step:
                                for message in step['tools']['messages']:
                                    self.tool_responses.append({'name': message.name, 'content': message.content})
                            if 'model' in step:
                                for message in step['model']['messages']:
                                    # Output text is emitted by callbacks; only emit reasoning/tool markers here.
                                    emit_reasoning_from_message(message)
                                    if hasattr(message, 'additional_kwargs') and 'tool_calls' in message.additional_kwargs:
                                        for tool_call in message.additional_kwargs['tool_calls']:
                                            if tool_call.get('type') == 'function':
                                                args_obj = tool_call['function']['arguments']
                                                try:
                                                    args_text = ''
                                                    if isinstance(args_obj, dict):
                                                        msg = args_obj.get('message') or args_obj.get('query') or ''
                                                        if msg:
                                                            args_text = f" — {str(msg)[:80]}"
                                                    elif isinstance(args_obj, str):
                                                        import json as _json
                                                        try:
                                                            parsed = _json.loads(args_obj)
                                                            msg = parsed.get('message') or parsed.get('query') or ''
                                                            if msg:
                                                                args_text = f" — {str(msg)[:80]}"
                                                        except Exception:
                                                            pass
                                                except Exception:
                                                    args_text = ''
                                                self.tool_requests.append({'name': tool_call['function']['name'], 'arguments': json.dumps(tool_call['function']['arguments'], ensure_ascii=False)})
                                                loop.call_soon_threadsafe(queue.put_nowait, {'reasoning': f"Calling tool: {tool_call['function']['name']}{args_text}", 'phase': 'tool:function'})
                                    elif hasattr(message, 'tool_calls'):
                                        for tool_call in message.tool_calls:
                                            if tool_call.get('type') == 'tool_call':
                                                args_obj = tool_call.get('args')
                                                try:
                                                    args_text = ''
                                                    if isinstance(args_obj, dict):
                                                        msg = args_obj.get('message') or args_obj.get('query') or ''
                                                        if msg:
                                                            args_text = f" — {str(msg)[:80]}"
                                                except Exception:
                                                    args_text = ''
                                                self.tool_requests.append({'name': tool_call['name'], 'arguments': json.dumps(tool_call['args'], ensure_ascii=False)})
                                                loop.call_soon_threadsafe(queue.put_nowait, {'reasoning': f"Calling tool: {tool_call['name']}{args_text}", 'phase': 'tool:function'})
                            last_message = step['model']['messages'][-1] if step.get('model', {}).get('messages') else None
                            if last_message is not None:
                                (input_tokens, output_tokens) = get_usage_tokens(last_message)
                                try:
                                    if isinstance(input_tokens, int):
                                        self._input_tokens_total += input_tokens
                                    if isinstance(output_tokens, int):
                                        self._output_tokens_total += output_tokens
                                    self.input_tokens = self._input_tokens_total or None
                                    self.output_tokens = self._output_tokens_total or None
                                except Exception:
                                    pass
                    except Exception:
                        # 2) Try LangGraph async event stream if available
                        self.logger.warning('Falling back to LangGraph async event stream')
                        try:
                            async for event in agent.astream_events(input_messages, version='v1', config={"recursion_limit": self.recursion_limit}):
                                et = event.get('event')
                                if et == 'on_chat_model_stream':
                                    chunk = event.get('data', {}).get('chunk')
                                    if hasattr(chunk, 'content'):
                                        emit_text_from_content(chunk.content)
                                elif et == 'on_chain_end':
                                    pass
                        except Exception:
                            # 3) Fallback to step-level async streaming
                            self.logger.warning('Falling back to step-level async streaming')
                            async for step in agent.astream(input_messages, config={"recursion_limit": self.recursion_limit}):
                                if 'tools' in step:
                                    for message in step['tools']['messages']:
                                        self.tool_responses.append({'name': message.name, 'content': message.content})
                                if 'model' in step:
                                    for message in step['model']['messages']:
                                        emit_reasoning_from_message(message)
                                last_message = step['model']['messages'][-1] if step.get('model', {}).get('messages') else None
                                if last_message is not None:
                                    emit_text_from_content(getattr(last_message, "content", ""))
                finally:
                    try:
                        if 'step_count' in locals() and step_count >= self.recursion_limit:
                            self.run_truncated = True
                    except Exception:
                        pass
                    loop.call_soon_threadsafe(queue.put_nowait, None)

            worker_task = asyncio.create_task(worker())
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield item
            finally:
                await worker_task

    def result_to_logs(self, knowledge_store: Optional[KnowledgeStore] = None):
        context = None
        if self._collected_context_docs:
            context = []
            for doc in self._collected_context_docs:
                context.append(self._context_doc_to_log(doc, knowledge_store))
            return context
        if self.tool_mode == ToolMode.LANG_GRAPH and self.tool_requests and self.tool_responses:
            context = []
            for i in range(0, len(self.tool_requests)):
                if self.tool_requests[i]['name'] != 'KnowledgeStoreTool':
                    continue
                arguments = json.loads(self.tool_requests[i]['arguments'])
                if isinstance(arguments, str):
                    arguments = json.loads(arguments)
                entry = {
                    'page_content': self.tool_responses[i]['content'],
                    'score': '',
                    'title': arguments.get('message'),
                }
                if knowledge_store and 'knowledge_store_identifier' not in entry:
                    entry['knowledge_store_identifier'] = str(knowledge_store.identifier)
                context.append(entry)
        return context
