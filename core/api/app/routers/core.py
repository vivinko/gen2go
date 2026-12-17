from fastapi import APIRouter, Header, Path, Request, status, Depends, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.prompt_values import ChatPromptValue
from langchain_core.prompts.few_shot import FewShotChatMessagePromptTemplate
from langchain_core.messages import SystemMessage, HumanMessage
from langchain_core.example_selectors import SemanticSimilarityExampleSelector
from langchain_core.output_parsers import JsonOutputParser
from langchain_core.exceptions import OutputParserException
from pydantic import BaseModel, Field, create_model
from langchain_community.vectorstores import FAISS
from langchain_community.embeddings.spacy_embeddings import SpacyEmbeddings
from util.chat_history_util import get_chat_message_history
from langchain_community.retrievers import TavilySearchAPIRetriever
from langchain_google_community import GoogleSearchAPIWrapper
from sqlalchemy.orm import Session, joinedload
import tiktoken
from typing import Optional, List, Any, Literal
from uuid import UUID, uuid4
import json
import requests
import base64
import pytz
import io
import copy
import traceback
import asyncio
from datetime import datetime as dt, timezone
import fitz
from database import get_db, Prompt, KnowledgeStore, SearchEngine, GroupProfile, Config, PromptExample, OutputParam, Tool, AIModel
from config import settings
from decimal import Decimal
from models import *
from util.model_util import ModelUtil
from util import model_options
from util.log_util import LogUtil
from util.rag_util import RagUtil
from util.tool_util import ToolUtil, ToolMode, DataAnalysisMode
from util.data_util import *
from util.system_message_util import render_system_message
from util.answer_payload import split_trailing_payload, merge_payload

router = APIRouter()


@router.post(
    '/{identifier}/generate',
    tags=['Generation'],
    summary='文章生成',
    description='文章を生成します。',
    response_model=GenerateResponse,
    responses={
        400: {'model': ErrorResponse, 'description': 'リクエストに問題がある場合'},
        402: {'model': ErrorResponse, 'description': 'APIキーがセットされていないか誤っている場合'},
        404: {'model': ErrorResponse, 'description': 'プロンプトまたは生成結果が見つからない場合'},
        500: {'model': ErrorResponse, 'description': 'サーバでの処理に問題が発生した場合'},
    },
    response_model_exclude_none=True,
)
async def generate(
    request: Request,
    query: GenerateQuery,
    identifier: str = Path(description='プロンプト識別子をセットします。'),
    x_api_key: Optional[str] = Header(default=None, description='プロンプトごとに発行されるAPIキーをセットします。フロントエンドから呼び出す場合は、プロンプトの許可オリジンにセットされたオリジンからのアクセスであればAPIキーのセットは不要です。'),
    db: Session = Depends(get_db),
    model_util: ModelUtil = Depends(ModelUtil),
    rag_util: RagUtil = Depends(RagUtil),
    log_util: LogUtil = Depends(LogUtil),
    tool_util: ToolUtil = Depends(ToolUtil),
    forward_call: bool = False):
    
    logger = log_util.get_logger(query.debug)
    logger.info(('generate', request.path_params, query.debug))

    total_start_time = dt.now(timezone.utc)

    # Promptの取得
    try:
        identifier_uuid = UUID(identifier)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Identifier is invalid UUID format')
    prompt = (
        db.query(Prompt)
        .filter(Prompt.identifier == identifier_uuid)
        .options(
            joinedload(Prompt.knowledge_stores)
                .joinedload(KnowledgeStore.ai_models),
            joinedload(Prompt.knowledge_stores)
                .joinedload(KnowledgeStore.knowledge_documents_collection),
        )
        .first()
    )
    logger.info('prompt loaded %f' % (dt.now(timezone.utc) - total_start_time).total_seconds())
    if prompt is None:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={'detail': 'Prompt not found'})
    
    # CORSまたはAPIキーの確認
    origin = request.headers.get('Origin')
    if origin is None:
        if x_api_key is None:
            return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'API Key required'})
        if x_api_key != prompt.api_key:
            return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'API Key invalid'})
    logger.info('cors or api confirmed %f' % (dt.now(timezone.utc) - total_start_time).total_seconds())

    # 課金状況の確認（SAAS_FEATURES_ENABLED=0（既定）ではスキップする）
    group_profile: GroupProfile = db.query(GroupProfile).filter(GroupProfile.auth_group == prompt.auth_group).first()
    if settings.SAAS_FEATURES_ENABLED == '1' and (group_profile is None or group_profile.charge_plan == 'NO_CHARGE_PLAN'):
        if prompt.ai_models.consumption_credits == 1.0:
            url = '%s/usage.json' % settings.MANAGEMENT_API_ROOT
            res = requests.post(url, headers={
                'Content-Type': 'application/json',
                'x-api-key': settings.MANAGEMENT_API_KEY
            }, json={
                'group_id': prompt.auth_group.id
            })
            if res.status_code != 200:
                return JSONResponse(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, content={'detail': 'Get cunsumption units error'})
            response = res.json()
            group_profile.monthly_consumption_credits = response['total_consumption_credits']
            group_profile.monthly_consumption_updated_at = dt.now(timezone.utc)
            db.commit()
            if Decimal(response['total_consumption_credits']) > Decimal(settings.NO_CHARGE_PLAN_AMOUNT):
                return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'Charge plan required (MONTHLY LIMIT OVER)'})
        else:
            return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'Charge plan required (NO CHARGE PLAN)'})
    logger.info('charge plan confirmed %f' % (dt.now(timezone.utc) - total_start_time).total_seconds())

    # forward_promptの取得
    flow_responses = []
    if not forward_call:
        forward_prompt_tool: Tool = db.query(Tool).filter(Tool.prompt_id == prompt.id, Tool.enabled == True, Tool.tool_type == 'forward_prompt').first()
        if forward_prompt_tool:
            forward_prompt = db.query(Prompt).filter(Prompt.id == forward_prompt_tool.invoke_prompt_id).first()
            if not forward_prompt:
                return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={'detail': 'Forward prompt not found'})
            try:
                # 元のプロンプトを実行する
                forward_from_query = copy.deepcopy(query)
                forward_from_query.streaming = False
                forward_from_query.session = False
                forward_from_response: GenerateResponse = await generate(request, forward_from_query, identifier, prompt.api_key, db=db, model_util=model_util, rag_util=rag_util, log_util=log_util, tool_util=tool_util, forward_call=True)
                flow_responses.append(forward_from_response)
            except Exception as e:
                raise e
            # 転送先のプロンプトにすり替える
            forward_from_ai_message = flow_responses[-1]['ai_message']
            try:
                if type(forward_from_ai_message) == str:
                    forward_from_ai_message_data = json.loads(forward_from_ai_message)
                elif type(forward_from_ai_message) == dict:
                    forward_from_ai_message_data = forward_from_ai_message
                else:
                    logger.error('forward_from_ai_message type invalid: %s' % type(forward_from_ai_message))
                    forward_from_ai_message_data = {}
                forward_from_ai_message = json_to_markdown(forward_from_ai_message_data)
            except json.JSONDecodeError as e:
                pass
            query.prompt = '%s\n\n%s\n\n%s' % (query.prompt, forward_prompt_tool.description, forward_from_ai_message,)
            prompt = forward_prompt

    # アカウント設定の取得
    config = {}
    rows = db.query(Config).filter(Config.auth_group == prompt.auth_group).all()
    for row in rows:
        if row.config_value is not None and row.config_value != '':
            config[row.config_key] = row.config_value

    temperature = query.temperature if query.temperature is not None else prompt.temperature
    max_tokens = query.max_tokens if query.max_tokens is not None else prompt.max_tokens
    effort = query.reasoning_effort if query.reasoning_effort is not None else None
    # session_rag_mode は rag_params.prompt.session_rag_mode に移行（トップレベルは廃止）
    logger.info('config loaded %f' % (dt.now(timezone.utc) - total_start_time).total_seconds())

    # LLMの選択
    base_llm = None
    loaded_model = model_util.get_model(prompt, config, temperature, max_tokens, effort)
    if loaded_model:
        llm = loaded_model['llm']
        base_llm = llm
        model_api_key_mode = loaded_model['model_api_key_mode']
        is_system2human = loaded_model['is_system2human']
        is_no_system = loaded_model['is_no_system']
        is_custom_model = loaded_model['is_custom_model']
        context_window = loaded_model['context_window']
        structured_output_enabled = loaded_model['structured_output_enabled']
        structured_output_method = loaded_model['structured_output_method']
        logger.info('llm initialized %f' % (dt.now(timezone.utc) - total_start_time).total_seconds())
        logger.info('reasoning effort=%s' % loaded_model['effort'])
    else:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={'detail': 'LLM %s not support' % prompt.ai_models.ai_model_class})

    # プロンプトの組み立て
    template = []
    params = {}
    store: KnowledgeStore = prompt.knowledge_stores
    search_engine: SearchEngine = prompt.search_engines
    context_docs = []
    history = None

    # Tool
    # TODO: https://github.com/langchain-ai/langchain/discussions/26888
    tool_mode = ToolMode.NONE
    tool_data_analysis_mode = False
    if (query.base64_image is None or len(query.base64_image) < 1) \
        and (query.base64_pdf is None or len(query.base64_pdf) < 1):
        tool_mode = await tool_util.bind_tools(
            llm, prompt,
            csv_data=query.csv_data,
            data=query.base64_data,
        )
        if tool_mode == ToolMode.AGENT_EXECUTOR:
            template.append(('placeholder', '{agent_scratchpad}'))
        tool_data_analysis_mode = tool_util.data_analysis_mode
        # Apply per-request recursion_limit override if provided
        try:
            if query.tool_recursion_limit and isinstance(query.tool_recursion_limit, int):
                tool_util.recursion_limit = max(1, min(200, query.tool_recursion_limit))
                logger.info(f'override recursion_limit={tool_util.recursion_limit}')
        except Exception:
            pass
    logger.info('tool mode:%s, tool_data_analysis_mode:%s' % (tool_mode, tool_data_analysis_mode))
    logger.info('tool loaded %f' % (dt.now(timezone.utc) - total_start_time).total_seconds())
    # Streaming / reasoning flags
    try:
        logger.info('streaming:%s responses_v1:%s' % (
            query.streaming,
            (hasattr(llm, 'output_version') and getattr(llm, 'output_version', None) == 'responses/v1')
        ))
    except Exception:
        pass

    # データ分析しない場合のCSVやExcelをプロンプトに加える
    if tool_data_analysis_mode != DataAnalysisMode.PANDAS:
        csv_data = []
        if query.csv_data:
            if isinstance(query.csv_data, list):
                for csv in query.csv_data:
                    csv_data.append(csv)
            elif isinstance(query.csv_data, str):
                csv_data.append(query.csv_data)
        elif query.base64_data:
            if isinstance(query.base64_data, list):
                for data in query.base64_data:
                    csv_data.append(data)
            elif isinstance(query.base64_data, str):
                csv_data.append(query.base64_data)
        for i, csv in enumerate(csv_data):
            query.prompt = '%s\n\n{csv_data_%s}' % (query.prompt, i)
            if query.params is None:
                query.params = {f'csv_data_{i}': csv}
            else:
                query.params[f'csv_data_{i}'] = csv
        logger.debug(query.params)

    if query.params is None:
        query_prompt = query.prompt.replace('{', '{{').replace('}', '}}')
    else:
        params_prompt_template = ChatPromptTemplate.from_template(query.prompt)
        query_prompt = params_prompt_template.invoke(query.params)

    # Output Parser
    parser = None
    output_schema = None
    uses_answer_payload = bool(query.ai_app or query.auto_suggest)
    logger.info('ai_app:%s, auto_suggest:%s, json_output:%s, json_list_output:%s' % (query.ai_app, query.auto_suggest, prompt.json_output, prompt.json_list_output))
    if query.ai_app:
        fields = {
            'answer': (str, Field(..., description='回答（質問または最終成果物）。他で禁止されていなければMarkdown で読みやすく整形してよい。')),
            'type': (Literal['none', 'choice', 'multi_choice'], Field(..., description='入力タイプ')),
            'options': (List[str], Field(..., description='選択肢（type が none の場合は空配列）')),
        }
        OutputModel = create_model('OutputModel', **fields, __base__=BaseModel)
        parser = JsonOutputParser(pydantic_object=OutputModel)
        output_schema = OutputModel
    elif query.auto_suggest:
        fields = {
            'answer': (str, Field(..., description='質問に対する回答。他で禁止されていなければMarkdown で整形してよい。')),
            'type': (Literal['suggest'], Field(..., description='入力タイプ')),
            'options': (Optional[List[str]], Field(..., description='次の質問候補のリスト（最大3件）。生成できない場合は null')),
        }
        OutputModel = create_model('OutputModel', **fields, __base__=BaseModel)
        parser = JsonOutputParser(pydantic_object=OutputModel)
        output_schema = OutputModel
    elif prompt.json_output:
        fields = {}
        output_params: List[OutputParam] = db.query(OutputParam).filter(OutputParam.prompt_id == prompt.id).all()
        for param in output_params:
            if param.param_key == 'forward_message':
                continue

            if param.required:
                fields[param.param_key] = (str, Field(..., description=param.description, min_length=1))
            else:
                default_val = param.param_value if param.param_value is not None else ''
                fields[param.param_key] = (
                    Optional[str],
                    Field(
                        default=default_val,
                        description=param.description,
                        min_length=0,
                    ),
                )
        OutputModel = create_model('OutputModel', **fields, __base__=BaseModel)
        if prompt.json_list_output:
            OutputModelList = create_model('OutputModelList', items=(List[OutputModel], ...), __base__=BaseModel)
            class OutputModelListConfig:
                arbitrary_types_allowed = True
            OutputModelList.Config = OutputModelListConfig
            parser = JsonOutputParser(pydantic_object=OutputModelList)
            output_schema = OutputModelList
        else:
            parser = JsonOutputParser(pydantic_object=OutputModel)
            output_schema = OutputModel

    # システムメッセージとセッション
    try:
        system_message = render_system_message(prompt=prompt, query=query, on_error='raise', logger=logger)
    except HTTPException as exc:
        return JSONResponse(status_code=exc.status_code, content={'detail': exc.detail})
    if parser:
        if query.ai_app:
            ai_app_message = '''## 役割（前提）
- あなたはユーザーの指示に基づき、適切なツールを活用して情報提供や選択肢を提示しながら、最終的な成果物を作成する優秀なアシスタントです。
## 出力フォーマットについての指示事項
- `answer`に回答や最終成果物となる文章をセットしてください。文章は他で禁止されていなければMarkdown（見出し・箇条書き・表など）を活用して読みやすく整形してください。
## 最終成果物の作成時の注意点
- 最終成果物の生成を依頼されたら、当初の依頼に会話内容を踏まえて`answer`に最終成果物を出力してください。会話に夢中になって最終成果物の生成を忘れないようにしてください。
- 最終成果物を作成する際は、当初の依頼内容を必ず踏まえて作成してください。章立てや出力内容が指示されている場合は、そのとおりになっているか厳重に確認しておいてください。
## 注意点
- 質問は1つずつ行うようにして、入力負担が高くないようにしてください。
- 会話の過程で、どのような検討を行えば良いかを提案すると良いでしょう。
'''
            if prompt.knowledge_stores and prompt.use_rag_tool:
                ai_app_message += f'''- ツールを使うと下記の情報が取得できます。何を質問するべきかや、最終成果物の作成時に**必ず**活用してください。
  - {prompt.knowledge_stores.description}
'''
            if prompt.use_examples:
                ai_app_message += '- サンプル文例を使う時は、文章のテイストを参考にするに留め、具体的な内容は都度異なるので、聞き出すようにしてください。'

            ai_app_message += '\n\n{format_instructions}\n\n%s\n\n**JSON以外の文字列や、出力するJSONを囲むMarkdownの出力は絶対に行わないでください。**' % '''
## ユーザーへの質問と選択肢の提示
- 質問はまとめてせずに、できるだけ選択肢から選べるような単位での質問を行ってください。
- 回答として1つを選ぶ選択肢の提案ができる場合は、`type`の値として'choice'を指定し、`options`に選択肢をリスト形式で指定してください。
- 回答として複数を選ぶ選択肢の提案ができる場合は、`type`の値として'multi_choice'を指定し、`options`に選択肢をリスト形式で指定してください。
- 選択肢の提案は行わない場合は、`type`の値として'none'を指定してください。
- 選択肢の提案を行うのは、**その選択によってユーザーの回答として充分となる場合に限定**してください。必ず選択肢にしないといけないわけではありません。
- 選択肢の提案を行う場合は、必ずしも選択肢から選ぶ必要はなく、フリー回答も可能であることも`answer`で**必ず**説明してください。
- ある程度の情報が揃ったら、最終成果物の作成に進むかどうかをユーザーに確認してください。
- 必ず`answer`/`type`/`options`の3キーをすべて含めてください。`type`が'none'の場合でも`options`は空配列`[]`を入れてください。
'''
            system_message += '\n\n' + ai_app_message
        else:
            logger.debug('auto_suggest: %s' % query.auto_suggest)
            if query.auto_suggest:
                system_message += '\n- `answer` では他で禁止されていなければMarkdown（見出し・箇条書きなど）を積極的に使って、短く要点を整理してください。'
                system_message += '\n- 次の会話に使えるユーザーからの質問候補を最大3件、以下の注意点を踏まえて簡潔な日本語で配列で必ず含めてください。**入力タイプは必ず`suggest`としてください。**＜注意点＞'
                if prompt.auto_suggest_prompt != '':
                    system_message += prompt.auto_suggest_prompt
                else:
                    system_message += 'ユーザーが次に質問するべき内容を提案してください。'
            system_message += '\n\n{format_instructions}\n**JSON以外の文字列や、出力するJSONを囲むMarkdownの出力は絶対に行わないでください。**'
            if query.auto_suggest:
                system_message += '\n必ず`answer`/`type`/`options`の3キーをすべて含めてください。候補が作れない場合は`options`は`null`にしてください。'
        logger.debug('system_message: %s' % system_message)
        params['format_instructions'] = parser.get_format_instructions()
    if not query.session:
        template.append(('system', system_message))
    else:
        if query.session_id is None:
            query.session_id = str(uuid4())
        history = get_chat_message_history(prompt.identifier, query.session_id, history_size=20)
        if len(history.messages) < 1:
            template.append(('system', system_message))
        template.append(MessagesPlaceholder('history'))
        if query.message_histories is not None:
            params['history'] = query.message_histories
        else:
            params['history'] = history.messages

    # Dynamic few-shot prompting
    use_examples = False
    if prompt.use_examples:
        examples = []
        prompt_examples = db.query(PromptExample).filter(PromptExample.prompt_id == prompt.id, PromptExample.enabled == True).all()
        for prompt_example in prompt_examples:
            examples.append({
                'input': prompt_example.question.replace('{', '{{').replace('}', '}}'),
                'output': prompt_example.answer.replace('{', '{{').replace('}', '}}'),
            })
        if len(prompt_examples) > 0:
            use_examples = True
            to_vectorize = [' '.join(example.values()) for example in examples]
            spacy_embeddings = SpacyEmbeddings(model_name='ja_core_news_sm')
            examples_vectorstore = FAISS.from_texts(to_vectorize, spacy_embeddings, metadatas=examples)
            logger.info('examples vectorized %i items %f' % (len(prompt_examples), (dt.now(timezone.utc) - total_start_time).total_seconds()),)
            example_selector = SemanticSimilarityExampleSelector(vectorstore=examples_vectorstore, k=1, input_keys=['input'])
            few_shot_prompt = FewShotChatMessagePromptTemplate(
                input_variables=['input'],
                example_selector=example_selector,
                example_prompt=ChatPromptTemplate.from_messages([
                    ('human', '{input}'),
                    ('ai', '{output}')
                ]),
            )
            template.append(few_shot_prompt)

    # ユーザープロンプト（RAG含む）
    context_docs = []
    logger.debug('use_rag_tool:%s, base64_data:%s, csv_data:%s' % (prompt.use_rag_tool, 'set' if query.base64_data is not None else 'none', 'set' if query.csv_data is not None else 'none'))
    # RAG parameters: default from Prompt/KnowledgeStore, overridden by request rag_params
    input_rag_params = getattr(query, 'rag_params', None)

    # Defaults from Prompt and KnowledgeStore (where appropriate)
    prompt_defaults = {
        'use_hybrid_search': getattr(prompt, 'use_hybrid_search', True),
        'top_k': getattr(prompt, 'top_k', 5),
        'reranker_top_n': getattr(prompt, 'reranker_top_n', 0),
        'condense_query': getattr(prompt, 'condense_query', None),
        'history_window': getattr(prompt, 'history_window', None),
        'session_rag_mode': getattr(prompt, 'session_rag_mode', None),
    }
    store = prompt.knowledge_stores
    store_defaults = {
        'alpha': getattr(store, 'alpha', None),
        'sparse_top_k': getattr(store, 'sparse_top_k', None),
        'similarity_cutoff': getattr(store, 'similarity_cutoff', None),
        'metadata_filter_mode': getattr(store, 'metadata_filter_mode', None),
    }

    # Accept namespaced inputs only: rag_params.prompt and rag_params.knowledge_store
    req_prompt_params = {}
    req_store_params = {}
    if input_rag_params and getattr(input_rag_params, 'prompt', None):
        p = input_rag_params.prompt
        for k in ('use_hybrid_search', 'top_k', 'reranker_top_n', 'condense_query', 'history_window', 'session_rag_mode'):
            v = getattr(p, k, None)
            if v is not None:
                req_prompt_params[k] = v
    if input_rag_params and getattr(input_rag_params, 'knowledge_store', None):
        ks = input_rag_params.knowledge_store
        for k in ('alpha', 'sparse_top_k', 'similarity_cutoff', 'metadata_filter_mode'):
            v = getattr(ks, k, None)
            if v is not None:
                req_store_params[k] = v

    prompt_rag = {**{k: v for k, v in prompt_defaults.items() if v is not None}, **req_prompt_params}
    # Resolve potential conflict with session_rag_mode
    session_mode = prompt_rag.get('session_rag_mode', None)
    if session_mode is None:
        session_mode = getattr(prompt, 'session_rag_mode', None) or 'latest'
    effective_prompt_rag = dict(prompt_rag)
    if session_mode == 'all' and 'history_window' in effective_prompt_rag:
        effective_prompt_rag.pop('history_window', None)
    # If 'window' selected but no window size provided from Prompt/API, set a small default
    if session_mode == 'window' and 'history_window' not in effective_prompt_rag:
        effective_prompt_rag['history_window'] = 3
    store_rag = {**{k: v for k, v in store_defaults.items() if v is not None}, **req_store_params}

    if prompt.use_rag_tool is False and (query.base64_data is None or len(query.base64_data) == 0) and query.csv_data is None:
        if store:
            if store.indexer_mode == 'llama-index':
                # prompt- and store-scoped params
                top_k = effective_prompt_rag.get('top_k', prompt.top_k)
                reranker_top_n = effective_prompt_rag.get('reranker_top_n', prompt.reranker_top_n)
                use_hybrid_search = effective_prompt_rag.get('use_hybrid_search', prompt.use_hybrid_search)
                if context_window is not None:
                    top_k = reranker_top_n = 1
                query_engine = rag_util.get_query_engine(
                    store,
                    use_hybrid_search=use_hybrid_search,
                    top_k=top_k,
                    reranker_top_n=reranker_top_n,
                    alpha=store_rag.get('alpha'),
                    sparse_top_k=store_rag.get('sparse_top_k'),
                    similarity_cutoff=store_rag.get('similarity_cutoff'),
                    metadata_filter_mode=store_rag.get('metadata_filter_mode', 'none'),
                    raw_query=f'{system_message}\n{query_prompt}',
                    use_rag_tool=False,
                )
                logger.info('vector loaded %f' % (dt.now(timezone.utc) - total_start_time).total_seconds())
                # session_rag_mode
                if query.session and history and session_mode in ('all', 'window'):
                    (template, params, context_docs) = rag_util.build_context_template(
                        template, params, query_prompt,
                        history_messages=history.messages,
                        query_engine=query_engine,
                        context_docs=context_docs,
                        rag_params=effective_prompt_rag,
                    )
                else:
                    (template, params, context_docs) = rag_util.build_context_template(template, params, query_prompt, query_engine=query_engine, context_docs=context_docs, rag_params=effective_prompt_rag)
            else:
                vector = rag_util.get_vector(store)
                logger.info('vector loaded %f' % (dt.now(timezone.utc) - total_start_time).total_seconds())
                retriever = vector.as_retriever()
                # session_rag_mode
                if query.session and history and session_mode in ('all', 'window'):
                    (template, params, context_docs) = rag_util.build_context_template(template, params, query_prompt, history_messages=history.messages, retriever=retriever, context_docs=context_docs, rag_params=effective_prompt_rag)
                else:
                    (template, params, context_docs) = rag_util.build_context_template(template, params, query_prompt, retriever=retriever, context_docs=context_docs, rag_params=effective_prompt_rag)

        if search_engine:
            try:
                if search_engine.id == 2:
                    search = GoogleSearchAPIWrapper(google_cse_id=settings.GOOGLE_CSE_ID, google_api_key=settings.GOOGLE_CSE_API_KEY)
                    if query.session and history and session_mode in ('all', 'window'):
                        (template, params, context_docs) = rag_util.build_context_template(template, params, query_prompt, history_messages=history.messages, search=search, context_docs=context_docs, rag_params=effective_prompt_rag)
                    else:
                        (template, params, context_docs) = rag_util.build_context_template(template, params, query_prompt, search=search, context_docs=context_docs, rag_params=effective_prompt_rag)
                elif search_engine.id == 3:
                    retriever = TavilySearchAPIRetriever(k=3, api_key=settings.TAVILY_API_KEY)
                    if query.session and history and session_mode in ('all', 'window'):
                        (template, params, context_docs) = rag_util.build_context_template(template, params, query_prompt, history_messages=history.messages, retriever=retriever, context_docs=context_docs, rag_params=effective_prompt_rag)
                    else:
                        (template, params, context_docs) = rag_util.build_context_template(template, params, query_prompt, retriever=retriever, context_docs=context_docs, rag_params=effective_prompt_rag)
            except requests.exceptions.HTTPError as e:
                logger.error(e)

    template.append(('user', '{input}'))
    params['input'] = query_prompt

    if is_system2human:
        anthropic_template = [template[0]]
        system_message = ''
        user_message = ''
        for i in range(1, len(template)):
            if type(template[i]) == tuple:
                if template[i][0] == 'system':
                    system_message += '\n\n' + template[i][1]
                elif template[i][0] == 'user':
                    user_message += '\n\n' + template[i][1]
        anthropic_template.append(('user', system_message + user_message))
        template = anthropic_template

    # o1モデルはsystemロールに対応していない
    if is_no_system:
        user_message = ''
        for i in range(0, len(template)):
            if type(template[i]) == tuple:
                user_message += '\n\n' + template[i][1]
        template = [('user', user_message)]

    # メッセージの作成
    logger.debug('template: %s' % template)
    logger.debug('params: %s' % params)
    prompt_template = ChatPromptTemplate.from_messages(template)
    input_messages = prompt_template.invoke(params)
    logger.debug('input_messages %s' % input_messages.to_json())
    logger.info('prompt and retriever ready %f' % (dt.now(timezone.utc) - total_start_time).total_seconds())

    for i in reversed(range(0, len(input_messages.messages))):
        if type(input_messages.messages[i]) == HumanMessage:
            content = [
                { 'type': 'text', 'text': input_messages.messages[i].content },
            ]
            
            # 画像対応
            if prompt.ai_models.support_image:
                base64_images = []
                mime_types = []
                if query.base64_image is not None:
                    if isinstance(query.base64_image, list):
                        base64_images.extend(query.base64_image)
                        mime_types.extend(query.image_base64_mime_type(i) for i in range(0, len(query.base64_image)))
                    else:
                        base64_images.append(query.base64_image)
                        mime_types.append(query.image_base64_mime_type())
                if not prompt.ai_models.support_pdf and query.base64_pdf is not None:
                    base64_pdfs = []
                    if isinstance(query.base64_pdf, list):
                        base64_pdfs.extend(query.base64_pdf)
                    else:
                        base64_pdfs.append(query.base64_pdf)
                    # PDFを画像化する際のスケール倍率（既定: 2.0）
                    try:
                        scale = float(query.pdf_image_scale) if getattr(query, 'pdf_image_scale', None) is not None else 2.0
                        if scale <= 0:
                            scale = 2.0
                    except Exception:
                        scale = 2.0
                    for j, base64_pdf in enumerate(base64_pdfs):
                        try:
                            # data URL 形式の場合はヘッダを取り除いてからデコード
                            # 可能ならモデルのヘルパーで抽出（未取得なら手動で分割）
                            b64_data = None
                            try:
                                b64_data = query.pdf_base64_string(j) if isinstance(query.base64_pdf, list) else query.pdf_base64_string()
                            except Exception:
                                b64_data = None
                            data_str = b64_data if b64_data else base64_pdf
                            if isinstance(data_str, str) and data_str.startswith('data:') and ',' in data_str:
                                data_str = data_str.split(',', 1)[1]

                            decorded = base64.b64decode(data_str)
                            # 軽いバリデーション（PDFヘッダ）
                            if not decorded.startswith(b'%PDF'):
                                raise ValueError('decoded bytes do not look like a PDF (missing %PDF header)')

                            bytes_io = io.BytesIO(decorded)
                            pdf_doc = fitz.open(stream=bytes_io, filetype='pdf')
                            for page_num in range(len(pdf_doc)):
                                page = pdf_doc.load_page(page_num)
                                # 指定倍率でレンダリング
                                pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale))
                                logger.debug('extract image from pdf page %i scale %f size %ix%i' % (page_num+1, scale, pix.width, pix.height))
                                img_bytes = pix.tobytes()
                                img_base64 = base64.b64encode(img_bytes).decode('utf-8')
                                mime_type = 'image/png'  # PixmapのデフォルトはPNG
                                base64_images.append(img_base64)
                                mime_types.append(mime_type)
                                logger.info('extract image from pdf %i/%i' % (page_num+1, len(pdf_doc)))
                        except Exception as e:
                            logger.error('extract image from pdf error: %s' % str(e))
                # OpenAI互換の image_url 形式に正規化（data URLで統一）
                logger.debug('image file count %i mime type %s' % (len(base64_images), mime_types))
                for j in range(0, len(base64_images)):
                    data = base64_images[j] or ''
                    mime_type = mime_types[j] if j < len(mime_types) and mime_types[j] else 'image/png'
                    # data が data: プレフィックスを含まない場合は付与
                    if isinstance(data, str) and not data.startswith('data:'):
                        data_url = f'data:{mime_type};base64,{data}'
                    else:
                        data_url = data
                    logger.debug('image data url length %i mime type %s' % (len(data_url), mime_type))
                    content.append({ 'type': 'image_url', 'image_url': { 'url': data_url } })
                    logger.info('append image %f' % (dt.now(timezone.utc) - total_start_time).total_seconds())
    
            # PDF対応（サポートモデルは file(base64) で渡す）
            if prompt.ai_models.support_pdf and query.base64_pdf is not None:
                base64_pdfs = []
                if isinstance(query.base64_pdf, list):
                    base64_pdfs.extend(query.base64_pdf)
                else:
                    base64_pdfs.append(query.base64_pdf)
                logger.debug('pdf data file count %i' % len(base64_pdfs))
                for j in range(0, len(base64_pdfs)):
                    data = base64_pdfs[j]
                    # data URL で来た場合はヘッダを剥がして生のBase64だけにする
                    if isinstance(data, str) and data.startswith('data:') and ',' in data:
                        try:
                            data = data.split(',', 1)[1]
                        except Exception:
                            pass
                    try:
                        # 軽い検証（無効なBase64は例外になる可能性があるため事前にデコードしてみる）
                        _ = base64.b64decode(data)
                    except Exception:
                        logger.error('Invalid base64 data for PDF at index %i' % j)
                        # そのまま渡すと下流で失敗するためスキップ
                        continue
                    logger.debug('pdf data length %i' % len(data))
                    # file(base64) 構造の data は生のBase64を渡す
                    content.append({ 'type': 'file', 'source_type': 'base64', 'data': data, 'mime_type': 'application/pdf', 'filename': f'input_{j}.pdf' })
                    logger.info('append pdf %f' % (dt.now(timezone.utc) - total_start_time).total_seconds())
            
            input_messages.messages[i] = HumanMessage(content=content)

    # トークンカウント
    enc = tiktoken.get_encoding(settings.TOKEN_COUNT_ENCODING)
    input_tokens = 0
    input_image_size = 0
    for message in input_messages.messages:
        if type(message.content) == str:
            message_tokens = len(enc.encode(message.content))
            input_tokens += message_tokens
        elif type(message.content) == list:
            for content in message.content:
                ctype = content.get('type') if isinstance(content, dict) else None
                if ctype == 'text':
                    message_tokens = len(enc.encode(content.get('text') or ''))
                    input_tokens += message_tokens
                elif ctype == 'image_url':
                    # data URL の場合のみサイズを概算
                    try:
                        url = content.get('image_url', {}).get('url')
                        if isinstance(url, str) and url.startswith('data:') and ',' in url:
                            b64 = url.split(',', 1)[1]
                            decorded = base64.b64decode(b64)
                            bytes_io = io.BytesIO(decorded)
                            input_image_size += len(bytes_io.getvalue())
                    except Exception:
                        pass
                elif ctype == 'file':
                    # file(base64) は data に素のBase64を想定
                    try:
                        decorded = base64.b64decode(content.get('data') or '')
                        bytes_io = io.BytesIO(decorded)
                        input_image_size += len(bytes_io.getvalue())
                    except Exception:
                        pass

    logger.info('token counted %f' % (dt.now(timezone.utc) - total_start_time).total_seconds())

    # Build a compact context block from recent tool calls (for finalization)
    def build_tool_context_lines(max_items: int = 2):
        tool_context_lines = []
        # Prefer the full RAG context collected during the tool run (KnowledgeStoreTool /
        # SearchEngineTool) over the truncated tool_requests/tool_responses trace below,
        # since that trace only keeps the first `max_items` calls with heavily truncated
        # content and can cause the finalizer to regenerate an ungrounded answer.
        try:
            collected_docs = getattr(tool_util, '_collected_context_docs', None)
            if collected_docs:
                for doc in collected_docs:
                    try:
                        metadata = getattr(doc, 'metadata', {}) or {}
                        title = metadata.get('title') or metadata.get('file_name') or 'context'
                        content = getattr(doc, 'page_content', '') or ''
                        tool_context_lines.append(f"- {title}\n{content}")
                    except Exception:
                        continue
                if tool_context_lines:
                    return tool_context_lines
        except Exception as e:
            logger.error(e)

        try:
            n = min(len(tool_util.tool_requests or []), len(tool_util.tool_responses or []), max_items)
            for i in range(n):
                req = tool_util.tool_requests[i] if i < len(tool_util.tool_requests) else None
                res = tool_util.tool_responses[i] if i < len(tool_util.tool_responses) else None
                if not req or not res:
                    continue
                name = req.get('name') or 'tool'
                args = req.get('arguments')
                arg_text = ''
                try:
                    if isinstance(args, dict):
                        arg_text = args.get('message') or args.get('query') or ''
                    elif isinstance(args, str):
                        parsed_args = json.loads(args)
                        if isinstance(parsed_args, dict):
                            arg_text = parsed_args.get('message') or parsed_args.get('query') or ''
                        else:
                            arg_text = args
                except Exception:
                    arg_text = str(args) if args else ''
                arg_text = (arg_text or '')[:100]

                content = res.get('content')
                content_text = ''
                if isinstance(content, str):
                    content_text = content
                elif isinstance(content, list):
                    parts = []
                    for c in content:
                        if isinstance(c, dict) and c.get('type') == 'text':
                            parts.append(c.get('text') or '')
                        elif isinstance(c, str):
                            parts.append(c)
                    content_text = '\n'.join(parts)
                content_text = (content_text or '')[:1200]
                tool_context_lines.append(f"- {name}: {arg_text}\n{content_text}")
        except Exception as e:
            logger.error(e)
        return tool_context_lines

    # Finalization: when tools/agents are used, force the *final* response to conform to the output schema
    # (ai_app / auto_suggest / prompt.json_output only).
    def finalize_with_schema(messages, tool_context_lines=None):
        if not parser or not output_schema:
            return None
        if base_llm is None:
            return None
        if not structured_output_enabled:
            logger.info('finalize_with_schema skipped: structured output not supported by this model')
            return None

        # Truncate to keep the finalizer call stable in long conversations.
        # Keep the first SystemMessage (if any), plus the last N non-system messages.
        MAX_TAIL_MESSAGES = 8
        sys_msg = None
        tail = []
        try:
            for m in messages:
                if sys_msg is None and isinstance(m, SystemMessage):
                    sys_msg = m
            non_system = [m for m in messages if not isinstance(m, SystemMessage)]
            tail = non_system[-MAX_TAIL_MESSAGES:]
        except Exception:
            tail = list(messages)[-MAX_TAIL_MESSAGES:]

        final_messages = ([sys_msg] if sys_msg is not None else []) + list(tail)

        # Add tool-derived context if available
        if tool_context_lines and len(tool_context_lines) > 0:
            context_block = (
                '以下はこれまでのツールで得られた補助情報です。必要に応じて参照して、正確で簡潔な最終回答を作成してください。\n\n"""\n'
                + '\n\n'.join(tool_context_lines)
                + '\n"""'
            )
            try:
                has_system = any(isinstance(m, SystemMessage) for m in final_messages)
                if has_system and (not is_no_system) and (not is_system2human):
                    final_messages = final_messages + [SystemMessage(content=context_block)]
                else:
                    final_messages = final_messages + [HumanMessage(content=context_block)]
            except Exception:
                pass

        try:
            if structured_output_method:
                structured_llm = base_llm.with_structured_output(output_schema, method=structured_output_method)
            else:
                structured_llm = base_llm.with_structured_output(output_schema)
            parsed = structured_llm.invoke(final_messages)
            if hasattr(parsed, 'model_dump'):
                result = parsed.model_dump()
            elif hasattr(parsed, 'dict'):
                result = parsed.dict()
            elif isinstance(parsed, dict):
                result = parsed
            else:
                result = None
            logger.warning(
                'finalize_with_schema fired: regenerated answer without full RAG context (tool_context_lines=%d items)',
                len(tool_context_lines) if tool_context_lines else 0,
            )
            return result
        except Exception as e:
            logger.error(e)
            return None
    
    # コードフェンス除去などの緩いクリーニング
    def strip_fence(text: str) -> str:
        t = text.strip()
        if t.startswith('```'):
            # 1行目の ```json などを取り除く
            t = t.lstrip('`')
            parts = text.split('\n', 1)
            if len(parts) == 2:
                t = parts[1]
            t = t.rstrip('`').strip()
        return t

    # parser.parse の前にクリーニングを試みる
    def parse_json_with_cleanup(raw_message: Any, log_errors: bool = False):
        if not parser or not isinstance(raw_message, str):
            return None
        candidates = [raw_message]
        fenced = strip_fence(raw_message)
        if fenced != raw_message:
            candidates.append(fenced)
        brace_start = raw_message.find('{')
        brace_end = raw_message.rfind('}')
        best_candidate = None
        if brace_start != -1 and brace_end != -1 and brace_end > brace_start:
            best_candidate = raw_message[brace_start:brace_end+1]
            candidates.append(best_candidate)
        last_error = None
        for c in candidates:
            try:
                return parser.parse(c)
            except Exception as e:
                last_error = e
                continue
        if log_errors:
            # Diagnose *why* it failed: distinguish a JSON syntax error (with exact
            # position) from a schema/validation error (JSON is syntactically valid
            # but doesn't match the expected fields).
            try:
                target = best_candidate or raw_message
                json_error_detail = None
                try:
                    json.loads(target)
                except json.JSONDecodeError as je:
                    start = max(0, je.pos - 60)
                    end = min(len(target), je.pos + 60)
                    json_error_detail = '%s at pos %d (line %d col %d) near: %r' % (
                        je.msg, je.pos, je.lineno, je.colno, target[start:end],
                    )
                logger.warning(
                    'parse_json_with_cleanup: all candidates failed. parser_error=%s | json_syntax_error=%s',
                    str(last_error)[:300] if last_error else None,
                    json_error_detail or '(JSON syntax OK; likely schema/validation failure)',
                )
            except Exception:
                pass
        return None

    # JSON文字列（コードフェンスや前後のノイズ付き含む）からanswer/payloadを緩く抽出
    def extract_answer_payload(raw_message: Any):
        if not isinstance(raw_message, str):
            return None, None

        def try_load(text: str):
            try:
                parsed = json.loads(text)
                return parsed if isinstance(parsed, dict) else None
            except Exception:
                return None

        # 1) そのまま
        candidates = [raw_message.strip()]

        # 2) コードフェンス除去
        fenced = strip_fence(raw_message)
        if fenced != raw_message:
            candidates.append(fenced)

        # 3) 最初の{〜最後の}を抜き出し
        brace_start = raw_message.find('{')
        brace_end = raw_message.rfind('}')
        if brace_start != -1 and brace_end != -1 and brace_end > brace_start:
            candidates.append(raw_message[brace_start:brace_end+1])

        parsed_obj = None
        for c in candidates:
            parsed_obj = try_load(c)
            if parsed_obj is not None:
                break

        if not parsed_obj:
            return None, None

        answer = parsed_obj.get('answer')
        payload = {
            'type': parsed_obj.get('type'),
            'options': parsed_obj.get('options'),
        }
        if payload.get('type') is None and payload.get('options') is None:
            payload = None
        return answer, payload

    # response_model(GenerateResponse.ai_message: str) に合わせて常に文字列へ正規化
    def coerce_ai_message_text(value: Any) -> str:
        if value is None:
            return ''
        if isinstance(value, str):
            return value
        if isinstance(value, (dict, list)):
            try:
                return json.dumps(value, ensure_ascii=False)
            except Exception:
                return str(value)
        return str(value)

    if query.streaming:
        start_time = dt.now(timezone.utc)
        async def invoke_astream(input_messages):
            try:
                ai_message = ''  # raw accumulation (may be JSON when parser is set)
                ai_message_plain = ''  # parsed answer text for ai_app / auto_suggest
                last_answer_len = 0
                output_data_stream = None
                extra_payload_stream = None
                reasoning_so_far = ''
                last_reasoning_phase = None
                # 初期のThinkingイベント（UI側で即時表示のトリガーにする）
                initial_reasoning = {
                    'generated_at': dt.now(timezone.utc).isoformat(),
                    'event': 'reasoning',
                    'text': 'Thinking…',
                    'final_response': False,
                }
                if query.session_id:
                    initial_reasoning['session_id'] = query.session_id
                # 先頭にのみ\nを付与し、プロキシ等によるバッファリングで最初のチャンクが
                # 出力されないのを防ぐ。以降のレコードは末尾\nのみで区切り、空行は挟まない。
                yield '\n' + json.dumps(initial_reasoning, ensure_ascii=False) + '\n'
                # forward_prompt mode
                if not parser:
                    if len(flow_responses) > 0:
                        ai_message = flow_responses[-1]['ai_message'] + '\n\n'
                        if query.session_id:
                            flow_responses[-1]['session_id'] = query.session_id
                        yield json.dumps(flow_responses[-1], ensure_ascii=False) + '\n'

                logger.info('streaming start %f, tool_mode:%s' % ((dt.now(timezone.utc) - total_start_time).total_seconds(), tool_mode))
                if tool_mode != ToolMode.NONE:
                    queue: asyncio.Queue = asyncio.Queue()
                    done_flag = {'done': False}

                    async def produce_tool_chunks():
                        try:
                            async for c in tool_util.astream(prompt_template, params):
                                await queue.put(c)
                        except Exception as e:
                            # exc_info=True so we get a full traceback here — this is the
                            # last line of defense once every fallback inside
                            # tool_util.astream() has itself failed, and the bare message
                            # alone isn't enough to locate where in the library it broke.
                            logger.error('produce_tool_chunks failed: %s', e, exc_info=True)
                        finally:
                            done_flag['done'] = True
                            await queue.put(None)

                    producer_task = asyncio.create_task(produce_tool_chunks())

                    while True:
                        chunk = await queue.get()
                        #logger.debug('chunk %s' % str(chunk))

                        delta_text = ''
                        if chunk is None:
                            break
                        # handle chunk as below
                        if 'reasoning' in chunk:
                            # セグメント境界の検出（idやphaseが変わったらリセット）
                            phase = chunk.get('phase')
                            if phase and phase != last_reasoning_phase and phase.startswith('tool:'):
                                reasoning_so_far = ''
                                last_reasoning_phase = phase
                            # 累積推論テキストとして連結して送出
                            new_text = chunk['reasoning']
                            if isinstance(new_text, str) and len(new_text) > 0:
                                reasoning_so_far += new_text
                            reasoning_event = {
                                'generated_at': dt.now(timezone.utc).isoformat(),
                                'event': 'reasoning',
                                'text': reasoning_so_far.split('\n')[-1],
                                'final_response': False,
                            }
                            if phase:
                                reasoning_event['phase'] = phase
                            logger.debug('emit reasoning (tool) %s' % reasoning_so_far.split('\n')[-1])
                            yield json.dumps(reasoning_event, ensure_ascii=False) + '\n'
                            continue
                        if 'output' not in chunk:
                            continue
                        delta_text = ''
                        # NOTE: use isinstance, not `type(x) is str` — langchain-core's
                        # AIMessageChunk.text returns a TextAccessor (a str subclass), which
                        # fails an exact-type check.
                        if isinstance(chunk['output'], str):
                            delta_text = chunk['output']
                            ai_message += delta_text
                        elif isinstance(chunk['output'], list):
                            parts = []
                            for output in chunk['output']:
                                if isinstance(output, dict) and 'text' in output:
                                    parts.append(output['text'])
                                elif isinstance(output, str):
                                    parts.append(output)
                            delta_text = ''.join(parts)
                            ai_message += delta_text
                        else:
                            logger.warning(
                                'unhandled chunk output type: %s (value=%r)',
                                type(chunk['output']).__name__, chunk['output'],
                            )

                        delta_answer = None
                        if parser:
                            try:
                                output_data_stream = parse_json_with_cleanup(ai_message)
                                if output_data_stream and uses_answer_payload:
                                    ai_message_plain = output_data_stream.get('answer') or ''
                                    ai_message_plain, _ = split_trailing_payload(ai_message_plain, partial=True)
                                    delta_answer = ai_message_plain[last_answer_len:]
                                    last_answer_len = len(ai_message_plain)
                                    extra_payload_stream = {
                                        'type': output_data_stream.get('type'),
                                        'options': output_data_stream.get('options'),
                                    }
                            except Exception:
                                pass

                        progress_ai = ai_message_plain if (uses_answer_payload and ai_message_plain) else ('' if (parser and uses_answer_payload) else ai_message)
                        progress_delta = delta_answer if delta_answer is not None else ('' if (parser and uses_answer_payload) else delta_text)

                        # emit progressive output
                        progress = {
                            'generated_at': dt.now(timezone.utc).isoformat(),
                            'system_message': prompt.system_message,
                            'human_message': query_prompt.messages[0].content if type(query_prompt) == ChatPromptValue else query_prompt,
                            'ai_message': progress_ai,
                            'delta': progress_delta,
                            'generation_time': (dt.now(timezone.utc) - start_time).total_seconds(),
                            'final_response': False,
                        }
                        if parser and output_data_stream and uses_answer_payload:
                            progress['extra_payload'] = extra_payload_stream
                        if query.session_id:
                            progress['session_id'] = query.session_id
                        yield json.dumps(progress, ensure_ascii=False) + '\n'
                    # Cleanup
                    try:
                        producer_task.cancel()
                    except Exception:
                        pass
                    # Streamed tool path finished. If truncated or empty, stream fallback via base LLM
                    try:
                        need_stream_fallback = False
                        logger.debug('tool_util.run_truncated:%s ai_message:%s' % (
                            tool_util.run_truncated,
                            (ai_message or '')[-10:] if isinstance(ai_message, str) else ai_message
                        ))
                        if tool_util.run_truncated:
                            need_stream_fallback = True
                        elif isinstance(ai_message, str) and len(ai_message.strip()) < 1:
                            need_stream_fallback = True
                        if need_stream_fallback:
                            fallback_notice = {
                                'generated_at': dt.now(timezone.utc).isoformat(),
                                'event': 'reasoning',
                                'phase': 'fallback',
                                'text': 'Falling back to base model…',
                                'final_response': False,
                            }
                            if query.session_id:
                                fallback_notice['session_id'] = query.session_id
                            yield json.dumps(fallback_notice, ensure_ascii=False) + '\n'

                            # Build tool-derived context to inject into fallback prompt.
                            # Reuses build_tool_context_lines(), which prefers the full RAG
                            # context collected during the tool run over a 2-item/1200-char
                            # truncated trace (see the finalize_with_schema fix above) — this
                            # matters especially here, since this fallback fires precisely when
                            # the tool loop errored out partway through and tool_requests/
                            # tool_responses may be incomplete.
                            tool_context_lines = build_tool_context_lines(max_items=2)

                            fallback_messages = input_messages.messages
                            if len(tool_context_lines) > 0:
                                context_block = '以下はこれまでのツールで得られた補助情報です。必要に応じて参照して、正確で簡潔な最終回答を作成してください。\n\n"""\n' + '\n\n'.join(tool_context_lines) + '\n"""'
                                try:
                                    # Prefer system role if available in current prompt
                                    has_system = any(isinstance(m, SystemMessage) for m in input_messages.messages)
                                    if has_system and (not is_no_system) and (not is_system2human):
                                        fallback_messages = list(input_messages.messages) + [SystemMessage(content=context_block)]
                                    else:
                                        fallback_messages = list(input_messages.messages) + [HumanMessage(content=context_block)]
                                except Exception:
                                    fallback_messages = input_messages.messages

                            # Update input token accounting for fallback call (approximation)
                            try:
                                fb_in_tokens = 0
                                for m in fallback_messages:
                                    if isinstance(m.content, str):
                                        fb_in_tokens += len(enc.encode(m.content))
                                    elif isinstance(m.content, list):
                                        for c in m.content:
                                            if isinstance(c, dict) and c.get('type') == 'text':
                                                fb_in_tokens += len(enc.encode(c.get('text') or ''))
                                            elif isinstance(c, str):
                                                fb_in_tokens += len(enc.encode(c))
                                if tool_util.input_tokens is None:
                                    tool_util.input_tokens = fb_in_tokens
                                else:
                                    tool_util.input_tokens += fb_in_tokens
                            except Exception as e:
                                logger.error(e)

                            stream = llm.astream(fallback_messages)
                            fb_out_tokens = 0
                            async for chunk in stream:
                                delta_text = ''
                                if type(chunk.content) is list:
                                    for content in chunk.content:
                                        if 'type' in content:
                                            if content['type'] == 'text':
                                                delta_text = content['text']
                                                ai_message += delta_text
                                                try:
                                                    fb_out_tokens += len(enc.encode(delta_text))
                                                except Exception:
                                                    pass
                                            elif model_options.is_reasoning_part(content):
                                                for new_text in model_options.reasoning_texts(content):
                                                    reasoning_so_far += new_text
                                                    reasoning_event = {
                                                        'generated_at': dt.now(timezone.utc).isoformat(),
                                                        'event': 'reasoning',
                                                        'text': reasoning_so_far.split('\n')[-1],
                                                        'final_response': False,
                                                    }
                                                    yield json.dumps(reasoning_event, ensure_ascii=False) + '\n'
                                        elif type(content) is str:
                                            delta_text = content
                                            ai_message += delta_text
                                else:
                                    delta_text = chunk.content
                                    ai_message += delta_text
                                    try:
                                        fb_out_tokens += len(enc.encode(delta_text))
                                    except Exception:
                                        pass

                                delta_answer = None
                                if parser:
                                    try:
                                        output_data_stream = parse_json_with_cleanup(ai_message)
                                        if output_data_stream and uses_answer_payload:
                                            ai_message_plain = output_data_stream.get('answer') or ''
                                            ai_message_plain, _ = split_trailing_payload(ai_message_plain, partial=True)
                                            delta_answer = ai_message_plain[last_answer_len:]
                                            last_answer_len = len(ai_message_plain)
                                            extra_payload_stream = {
                                                'type': output_data_stream.get('type'),
                                                'options': output_data_stream.get('options'),
                                            }
                                    except Exception:
                                        pass

                                progress_ai = ai_message_plain if (uses_answer_payload and ai_message_plain) else ('' if (parser and uses_answer_payload) else ai_message)
                                progress_delta = delta_answer if delta_answer is not None else ('' if (parser and uses_answer_payload) else delta_text)

                                progress = {
                                    'generated_at': dt.now(timezone.utc).isoformat(),
                                    'system_message': prompt.system_message,
                                    'human_message': query_prompt.messages[0].content if type(query_prompt) == ChatPromptValue else query_prompt,
                                    'ai_message': progress_ai,
                                    'delta': progress_delta if 'delta_text' in locals() else None,
                                    'generation_time': (dt.now(timezone.utc) - start_time).total_seconds(),
                                    'final_response': False,
                                }
                                if parser and output_data_stream and uses_answer_payload:
                                    progress['extra_payload'] = extra_payload_stream
                                if query.session_id:
                                    progress['session_id'] = query.session_id
                                yield json.dumps(progress, ensure_ascii=False) + '\n'
                            try:
                                if tool_util.output_tokens is None:
                                    tool_util.output_tokens = fb_out_tokens
                                else:
                                    tool_util.output_tokens += fb_out_tokens
                            except Exception:
                                pass
                    except Exception as e:
                        logger.error(e)
                else:
                    stream = llm.astream(input_messages)
                    async for chunk in stream:
                        delta_text = ''
                        if type(chunk.content) is list:
                            #logger.debug(chunk)
                            for content in chunk.content:
                                if 'type' in content:
                                    if content['type'] == 'text':
                                        delta_text = content['text']
                                        ai_message += delta_text
                                    elif model_options.is_reasoning_part(content):
                                        logger.debug('reasoning %s' % content)
                                        for new_text in model_options.reasoning_texts(content):
                                            logger.debug('reasoning summary delta: %s' % new_text)
                                            reasoning_so_far += new_text
                                            reasoning_event = {
                                                'generated_at': dt.now(timezone.utc).isoformat(),
                                                'event': 'reasoning',
                                                'text': reasoning_so_far.split('\n')[-1],
                                                'final_response': False,
                                            }
                                            logger.debug('reasoning summary: %s' % reasoning_so_far.split('\n')[-1])
                                            yield json.dumps(reasoning_event, ensure_ascii=False) + '\n'
                                    else:
                                        logger.warning(content)
                                elif type(content) is str:
                                    delta_text = content
                                    ai_message += delta_text
                                else:
                                    logger.warning(content)
                        else:
                            delta_text = chunk.content
                            ai_message += delta_text

                        delta_answer = None
                        if parser:
                            try:
                                output_data_stream = parse_json_with_cleanup(ai_message)
                                if output_data_stream and uses_answer_payload:
                                    ai_message_plain = output_data_stream.get('answer') or ''
                                    ai_message_plain, _ = split_trailing_payload(ai_message_plain, partial=True)
                                    delta_answer = ai_message_plain[last_answer_len:]
                                    last_answer_len = len(ai_message_plain)
                                    extra_payload_stream = {
                                        'type': output_data_stream.get('type'),
                                        'options': output_data_stream.get('options'),
                                    }
                            except Exception:
                                pass

                        progress_ai = ai_message_plain if (uses_answer_payload and ai_message_plain) else ('' if (parser and uses_answer_payload) else ai_message)
                        progress_delta = delta_answer if delta_answer is not None else ('' if (parser and uses_answer_payload) else delta_text)

                        result = {
                            'generated_at': start_time.isoformat(),
                            'system_message': prompt.system_message,
                            'human_message': query_prompt.messages[0].content if type(query_prompt) == ChatPromptValue else query_prompt,
                            'ai_message': progress_ai,
                            'delta': progress_delta if 'delta_text' in locals() else None,
                            'generation_time': (dt.now(timezone.utc) - start_time).total_seconds(),
                            'final_response': False,
                        }
                        if parser and output_data_stream and uses_answer_payload:
                            result['extra_payload'] = extra_payload_stream
                        if query.session_id:
                            result['session_id'] = query.session_id
                        response = json.dumps(result, ensure_ascii=False) + '\n'
                        #logger.debug(response)
                        yield response
                end_time = dt.now(timezone.utc)
                generation_time = end_time - start_time
                total_generation_time = end_time - total_start_time
                logger.debug('total generation time %f' % total_generation_time.total_seconds())

                # Fallback first: empty/placeholder output handling
                try:
                    if tool_mode != ToolMode.NONE:
                        msg = (ai_message or '') if isinstance(ai_message, str) else ''
                        lower_msg = msg.lower()
                        if (not msg.strip()) or ('need more steps' in lower_msg):
                            logger.info('Fallback: empty or need-more-steps output; invoking base LLM for finalization')
                            try:
                                base_resp = llm.invoke(input_messages)
                                if type(base_resp.content) is list:
                                    for res in base_resp.content:
                                        if isinstance(res, dict) and res.get('type') == 'text':
                                            ai_message = res.get('text')
                                            break
                                else:
                                    ai_message = base_resp.content
                            except Exception as e:
                                logger.error(e)
                except Exception:
                    pass

                # final response (after potential fallback)
                output_data = None

                # If tools/agents were used, prefer already-parsed output and only finalize if needed.
                if parser and (tool_mode != ToolMode.NONE) and structured_output_enabled:
                    if output_data_stream is not None:
                        output_data = output_data_stream
                    else:
                        try:
                            output_data = parse_json_with_cleanup(ai_message, log_errors=True)
                        except Exception:
                            output_data = None
                    if output_data is None:
                        logger.warning(
                            'output_data_stream unset after streaming (stream-final); falling to finalize_with_schema. ai_message tail: %s',
                            (ai_message or '')[-10:] if isinstance(ai_message, str) else ai_message,
                        )
                        tool_context_lines = build_tool_context_lines(max_items=2)
                        output_data = finalize_with_schema(input_messages.messages, tool_context_lines=tool_context_lines)
                    if output_data is not None and len(flow_responses) > 0:
                        output_data['forward_message'] = flow_responses[-1]['ai_message']

                elif parser and isinstance(ai_message, str) and ai_message.strip():
                    try:
                        output_data = parse_json_with_cleanup(ai_message)
                        if output_data is not None and len(flow_responses) > 0:
                            output_data['forward_message'] = flow_responses[-1]['ai_message']
                    except Exception as e:
                        logger.error(e)
                        try:
                            raw_msg = ai_message if isinstance(ai_message, str) else str(ai_message)
                            logger.error('invalid json output (stream-final): %s', raw_msg[:2000])
                        except Exception:
                            pass

                fallback_answer, fallback_payload = extract_answer_payload(ai_message) if parser else (None, None)

                ai_message_output = ai_message_plain if ai_message_plain else (fallback_answer if fallback_answer is not None else ai_message)
                extra_payload_value = None
                if output_data and uses_answer_payload:
                    ai_message_output = output_data.get('answer') or ai_message_output
                    extra_payload_value = {
                        'type': output_data.get('type'),
                        'options': output_data.get('options'),
                    }
                else:
                    if fallback_payload:
                        extra_payload_value = fallback_payload
                ai_message_output = coerce_ai_message_text(ai_message_output)
                if uses_answer_payload:
                    ai_message_output, trailing_payload = split_trailing_payload(ai_message_output)
                    extra_payload_value = merge_payload(extra_payload_value, trailing_payload)

                tool_util.apply_tool_context(context_docs)
                context = None
                if query.response_context:
                    context = log_util.context_docs_to_logs(context_docs, knowledge_store=store, use_decimal=False)
                    if context is None or len(context) < 1:
                        context = tool_util.result_to_logs(store)
                output_data_response = output_data if getattr(prompt, 'json_output', False) else None

                result = {
                    'prompt_name': prompt.name,
                    'generated_at': start_time.isoformat(),
                    'system_message': prompt.system_message,
                    'human_message': query_prompt.messages[0].content if type(query_prompt) == ChatPromptValue else query_prompt,
                    'ai_message': ai_message_output,
                    'output_data': output_data_response,
                    'generation_time': (dt.now(timezone.utc) - start_time).total_seconds(),
                    'final_response': True,
                    'context': context,
                }
                if parser and uses_answer_payload:
                    result['extra_payload'] = extra_payload_value
                
                if query.session_id:
                    result['session_id'] = query.session_id
                if len(flow_responses) > 0:
                    result['flow_responses'] = flow_responses
                response = json.dumps(result, ensure_ascii=False) + '\n'
                #logger.debug(response)
                yield response

                # セッションの保存
                try:
                    if history is not None:
                        for message in input_messages.messages:
                            if type(message) is SystemMessage:
                                if len(history.messages) < 1:
                                    # 最初だけSystemMessageを保存
                                    history.add_message(message)
                            elif type(message) is HumanMessage:
                                # 通常のHumanMessageのみ保存（画像でない）
                                if type(message.content) is str:
                                    history.add_message(message)
                                elif type(message.content) is list:
                                    for content in message.content:
                                        if content['type'] == 'text':
                                            history.add_user_message(content['text'])
                        # 生成されたAIMessageを保存
                        history.add_ai_message(ai_message_output)
                except Exception as e:
                    logger.error(e)
                    traceback.print_exc()

                # 生成ログの保存（安全側の上乗せを含む）
                effective_input_tokens = tool_util.input_tokens if tool_util.input_tokens is not None else (input_tokens + tool_util.approximate_extra_input_tokens())
                log_util.save_generation_log(
                    prompt=prompt,
                    input_tokens=effective_input_tokens,
                    output_tokens=len(enc.encode(ai_message_output)) if tool_util.output_tokens is None else tool_util.output_tokens,
                    system_message=prompt.system_message,
                    human_message=query_prompt.messages[0].content if type(query_prompt) == ChatPromptValue else query_prompt,
                    ai_message=ai_message_output,
                    start_time=start_time,
                    generation_time=generation_time,
                    total_generation_time=total_generation_time,
                    knowledge_store=prompt.knowledge_stores,
                    context_docs=context_docs,
                    save_content=config['save_generation_log'] == '1',
                    model_api_key_mode=model_api_key_mode,
                    is_custom_model=is_custom_model,
                    lookup_key=query.lookup_key,
                    input_image_size=input_image_size if input_image_size > 0 else None,
                    session_id=query.session_id,
                    user_key=query.user_key,
                    use_examples=use_examples,
                    use_tool=(tool_mode != ToolMode.NONE),
                    tool_requests=tool_util.tool_requests if tool_mode == ToolMode.LANG_GRAPH else None,
                    tool_responses=tool_util.tool_responses if tool_mode == ToolMode.LANG_GRAPH else None,
                    params=query.params,
                    system_params=query.system_params,
                    ai_app=query.ai_app,
                )
            except Exception as e:
                logger.error(e)
                traceback.print_exc()
                yield json.dumps({'detail': str(e), 'error': e.__class__.__name__}) + '\n'

        # Use event-stream to reduce buffering by proxies/browsers
        return StreamingResponse(
            invoke_astream(input_messages),
            media_type='text/event-stream',
            headers={
                'Cache-Control': 'no-cache',
                'X-Accel-Buffering': 'no',
            }
        )

    else:
        # 生成の実行
        start_time = dt.now(timezone.utc)
        # ai_message は分岐により代入されないケースがあるため、先に初期化しておく
        ai_message = ''
        if tool_mode != ToolMode.NONE:
            ai_message = await tool_util.invoke(prompt_template, params)
            # Fallback for empty/placeholder outputs from agent invoke
            try:
                msg = (ai_message or '') if isinstance(ai_message, str) else ''
                if (not msg.strip()) or ('need more steps' in msg.lower()):
                    logger.info('Fallback (non-stream): empty or need-more-steps; invoking base LLM')
                    # Build tool-derived context into fallback prompt (see build_tool_context_lines:
                    # prefers the full RAG context collected during the tool run over a
                    # 2-item/1200-char truncated trace).
                    tool_context_lines = build_tool_context_lines(max_items=2)

                    fallback_messages = input_messages.messages
                    if len(tool_context_lines) > 0:
                        context_block = '以下はこれまでのツールで得られた補助情報です。必要に応じて参照して、正確で簡潔な最終回答を作成してください。\n\n"""\n' + '\n\n'.join(tool_context_lines) + '\n"""'
                        try:
                            has_system = any(isinstance(m, SystemMessage) for m in input_messages.messages)
                            if has_system and (not is_no_system) and (not is_system2human):
                                fallback_messages = list(input_messages.messages) + [SystemMessage(content=context_block)]
                            else:
                                fallback_messages = list(input_messages.messages) + [HumanMessage(content=context_block)]
                        except Exception:
                            fallback_messages = input_messages.messages

                    # Update input token accounting for fallback (approximation)
                    try:
                        fb_in_tokens = 0
                        for m in fallback_messages:
                            if isinstance(m.content, str):
                                fb_in_tokens += len(enc.encode(m.content))
                            elif isinstance(m.content, list):
                                for c in m.content:
                                    if isinstance(c, dict) and c.get('type') == 'text':
                                        fb_in_tokens += len(enc.encode(c.get('text') or ''))
                                    elif isinstance(c, str):
                                        fb_in_tokens += len(enc.encode(c))
                        if tool_util.input_tokens is None:
                            tool_util.input_tokens = fb_in_tokens
                        else:
                            tool_util.input_tokens += fb_in_tokens
                    except Exception as e:
                        logger.error(e)

                    base_resp = llm.invoke(fallback_messages)
                    if type(base_resp.content) is list:
                        for res in base_resp.content:
                            if isinstance(res, dict) and res.get('type') == 'text':
                                ai_message = res.get('text')
                                break
                    else:
                        ai_message = base_resp.content
            except Exception as e:
                logger.error(e)
        else:
            response = llm.invoke(input_messages)
            logger.debug(response)
            if type(response.content) is list:
                for res in response.content:
                    if res['type'] == 'text':
                        ai_message = res['text']
                        break
                    else:
                        continue
            else:
                ai_message = response.content
        
        # OutputParser
        output_data = None
        if parser:
            if tool_mode != ToolMode.NONE and structured_output_enabled:
                try:
                    logger.debug('=== OutputParser (tool/non-stream) ===')
                    output_data = parse_json_with_cleanup(ai_message, log_errors=True)
                except Exception:
                    output_data = None
                if output_data is None:
                    logger.warning(
                        'output_data unset after parse_json_with_cleanup (non-stream); falling to finalize_with_schema. ai_message tail: %s',
                        (ai_message or '')[-500:] if isinstance(ai_message, str) else ai_message,
                    )
                    tool_context_lines = build_tool_context_lines(max_items=2)
                    output_data = finalize_with_schema(input_messages.messages, tool_context_lines=tool_context_lines)
                if output_data is not None and len(flow_responses) > 0:
                    output_data['forward_message'] = flow_responses[-1]['ai_message']
            else:
                need_retry = False
                try:
                    logger.debug('=== OutputParser ===')
                    logger.debug(parser)
                    logger.debug(ai_message)
                    output_data = parse_json_with_cleanup(ai_message)
                except OutputParserException as e:
                    logger.error(e)
                    try:
                        raw_msg = ai_message if isinstance(ai_message, str) else str(ai_message)
                        logger.error('invalid json output (non-stream primary): %s', raw_msg[:2000])
                    except Exception:
                        pass
                    need_retry = True
                if need_retry:
                    if tool_mode != ToolMode.NONE:
                        ai_message = tool_util.invoke(prompt_template, params)
                        try:
                            output_data = parse_json_with_cleanup(ai_message)
                        except OutputParserException as e:
                            logger.error(e)
                            try:
                                raw_msg = ai_message if isinstance(ai_message, str) else str(ai_message)
                                logger.error('invalid json output (non-stream retry tool): %s', raw_msg[:2000])
                            except Exception:
                                pass
                            output_data = None
                    else:
                        response = llm.invoke(input_messages)
                        logger.debug(response)
                        if type(response.content) is list:
                            for res in response.content:
                                if res['type'] == 'text':
                                    ai_message = res['text']
                                    break
                                else:
                                    continue
                        else:
                            ai_message = response.content
                        try:
                            output_data = parse_json_with_cleanup(ai_message)
                        except OutputParserException as e:
                            logger.error(e)
                            try:
                                raw_msg = ai_message if isinstance(ai_message, str) else str(ai_message)
                                logger.error('invalid json output (non-stream retry base): %s', raw_msg[:2000])
                            except Exception:
                                pass
                            output_data = None

        fallback_answer, fallback_payload = extract_answer_payload(ai_message) if parser else (None, None)

        ai_message_output = ai_message
        extra_payload_value = None
        if output_data and uses_answer_payload:
            ai_message_output = output_data.get('answer') or ai_message_output
            extra_payload_value = {
                'type': output_data.get('type'),
                'options': output_data.get('options'),
            }
        else:
            if fallback_answer is not None:
                ai_message_output = fallback_answer
            if fallback_payload:
                extra_payload_value = fallback_payload
        ai_message_output = coerce_ai_message_text(ai_message_output)
        if uses_answer_payload:
            ai_message_output, trailing_payload = split_trailing_payload(ai_message_output)
            extra_payload_value = merge_payload(extra_payload_value, trailing_payload)

        end_time = dt.now(timezone.utc)
        generation_time = end_time - start_time
        total_generation_time = end_time - total_start_time
        logger.debug('total generation time %f' % total_generation_time.total_seconds())

        # セッションの保存
        if history is not None:
            for message in input_messages.messages:
                if type(message) is SystemMessage:
                    if len(history.messages) < 1:
                        # 最初だけSystemMessageを保存
                        history.add_message(message)
                elif type(message) is HumanMessage:
                    # 通常のHumanMessageのみ保存（画像でない）
                    if type(message.content) is str:
                        history.add_message(message)
                    elif type(message.content) is list:
                        for content in message.content:
                            if content['type'] == 'text':
                                history.add_user_message(content['text'])
        # 生成されたAIMessageを保存
        if history is not None:
            history.add_ai_message(ai_message_output)
        
        # tool経由で収集したRAG文脈をcontext_docsへ統合
        tool_util.apply_tool_context(context_docs)

        # 生成ログの保存（安全側の上乗せを含む）
        effective_input_tokens = tool_util.input_tokens if tool_util.input_tokens is not None else (input_tokens + tool_util.approximate_extra_input_tokens())
        if tool_util.output_tokens is None:
            if ai_message_output is None:
                output_tokens = 0
            elif isinstance(ai_message_output, str):
                output_tokens = len(enc.encode(ai_message_output))
            else:
                try:
                    output_tokens = len(enc.encode(str(ai_message_output)))
                except Exception:
                    logger.error('output token count failed')
                    output_tokens = 0
        else:
            output_tokens = tool_util.output_tokens
        log_util.save_generation_log(
            prompt=prompt,
            input_tokens=effective_input_tokens,
            output_tokens=output_tokens,
            system_message=prompt.system_message,
            human_message=query_prompt.messages[0].content if type(query_prompt) == ChatPromptValue else query_prompt,
            ai_message=ai_message_output,
            start_time=start_time,
            generation_time=generation_time,
            total_generation_time=total_generation_time,
            knowledge_store=store,
            context_docs=context_docs,
            save_content=config['save_generation_log'] == '1',
            model_api_key_mode=model_api_key_mode,
            is_custom_model=is_custom_model,
            lookup_key=query.lookup_key,
            input_image_size=input_image_size if input_image_size > 0 else None,
            session_id=query.session_id,
            user_key=query.user_key,
            use_examples=use_examples,
            use_tool=(tool_mode != ToolMode.NONE),
            tool_requests=tool_util.tool_requests if tool_mode == ToolMode.LANG_GRAPH else None,
            tool_responses=tool_util.tool_responses if tool_mode == ToolMode.LANG_GRAPH else None,
            params=query.params,
            system_params=query.system_params,
            ai_app=query.ai_app,
        )

        # forward_prompt mode
        if parser and output_data is not None:
            if len(flow_responses) > 0:
                output_data['forward_message'] = flow_responses[-1]['ai_message']
        else:
            if len(flow_responses) > 0:
                ai_message = flow_responses[-1]['ai_message'] + '\n\n' + ai_message
                ai_message_output = flow_responses[-1]['ai_message'] + '\n\n' + ai_message_output
        context = None
        if query.response_context:
            context = log_util.context_docs_to_logs(context_docs, knowledge_store=store, use_decimal=False)
            if context is None or len(context) < 1:
                context = tool_util.result_to_logs(store)
        output_data_response = output_data if getattr(prompt, 'json_output', False) else None

        result = {
            'prompt_name': prompt.name,
            'generated_at': start_time.isoformat(),
            'system_message': prompt.system_message,
            'human_message': query_prompt.messages[0].content if type(query_prompt) == ChatPromptValue else query_prompt,
            'ai_message': ai_message_output,
            'output_data': output_data_response,
            'generation_time': generation_time.total_seconds(),
            'session_id': query.session_id,
            'context': context,
        }
        if parser and uses_answer_payload:
            result['extra_payload'] = extra_payload_value
        if len(flow_responses) > 0:
            result['flow_responses'] = flow_responses
        return result

@router.post(
    '/{identifier}/lookup',
    tags=['Generation'],
    summary='文章生成結果の再取得',
    description='文章生成結果をlookup_keyで検索して取得します。このAPIを使用して文章生成結果を取得するには、コンソールから「生成ログを保存する」をONに設定してください。',
    response_model=LookupResponse,
    responses={
        402: {'model': ErrorResponse, 'description': 'APIキーがセットされていないか誤っている場合'},
        404: {'model': ErrorResponse, 'description': 'プロンプトまたは生成結果が見つからない場合'},
        500: {'model': ErrorResponse, 'description': 'サーバでの処理に問題が発生した場合'},
    }
)
async def lookup(
    request: Request,
    query: LookupQuery,
    identifier: str = Path(description='プロンプト識別子をセットします。'),
    x_api_key: Optional[str] = Header(default=None, description='プロンプトごとに発行されるAPIキーをセットします。フロントエンドから呼び出す場合は、プロンプトの許可オリジンにセットされたオリジンからのアクセスであればAPIキーのセットは不要です。'),
    db: Session = Depends(get_db),
    log_util: LogUtil = Depends(LogUtil)):

    logger = log_util.get_logger()

    # Promptの取得
    try:
        identifier_uuid = UUID(identifier)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Identifier is invalid UUID format')
    prompt = db.query(Prompt).filter(Prompt.identifier == identifier_uuid).first()
    if prompt is None:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={'detail': 'Prompt not found'})

    # CORSまたはAPIキーの確認
    origin = request.headers.get('Origin')
    if origin is None:
        if x_api_key is None:
            return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'API Key required'})
        if x_api_key != prompt.api_key:
            return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'API Key invalid'})
    logger.info('cors or api confirmed')

    # forward_prompt構成の考慮
    # 最終結果は転送先プロンプトに保存されるため、forward先のログを優先して取得する。
    final_prompt_identifier = identifier_uuid
    try:
        forward_prompt_tool: Tool | None = db.query(Tool).filter(
            Tool.prompt_id == prompt.id,
            Tool.enabled == True,
            Tool.tool_type == 'forward_prompt',
        ).first()
        if forward_prompt_tool:
            forward_prompt = db.query(Prompt).filter(Prompt.id == forward_prompt_tool.invoke_prompt_id).first()
            if forward_prompt:
                final_prompt_identifier = forward_prompt.identifier
    except Exception:
        pass

    # ログのルックアップ（最終→元の順で探索）
    final_item = log_util.lookup_generation_log(prompt_identifier=final_prompt_identifier, lookup_key=query.lookup_key)
    origin_item = None
    if final_prompt_identifier != identifier_uuid:
        origin_item = log_util.lookup_generation_log(prompt_identifier=identifier_uuid, lookup_key=query.lookup_key)
    else:
        # forwardなしの場合はfinal=origin
        origin_item = final_item

    if final_item is None and origin_item is None:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={'detail': 'Item not found'})

    def map_item_to_response(item, pid: str):
        if item is None:
            return None
        log_ref = item.get('lookup_key') or item.get('session_id') or pid
        system_segments = normalize_message_segments(item.get('system_message'), logger=logger, role='system', log_ref=log_ref)
        human_segments = normalize_message_segments(item.get('human_message'), logger=logger, role='user', log_ref=log_ref)
        ai_segments = normalize_message_segments(item.get('ai_message'), logger=logger, role='ai', log_ref=log_ref)
        return {
            'prompt_identifier': pid,
            'input_tokens': item.get('input_tokens'),
            'output_tokens': item.get('output_tokens'),
            'system_message': system_segments[0],
            'human_message': human_segments[0],
            'ai_message': '\n'.join(ai_segments),
            'start_time': item.get('generated_at'),
            'generation_time': item.get('generation_time'),
            'knowledge_store_identifier': item.get('knowledge_store_identifier'),
            'lookup_key': item.get('lookup_key'),
        }

    # レスポンス: 最終結果をトップ、forward元はflow_responsesに格納
    final_pid_str = str(final_prompt_identifier)
    origin_pid_str = str(identifier_uuid)
    final_resp = map_item_to_response(final_item, final_pid_str) if final_item else map_item_to_response(origin_item, origin_pid_str)
    flow_responses = None
    if forward_prompt_tool and origin_item:
        flow_responses = [map_item_to_response(origin_item, origin_pid_str)]
    if final_resp and flow_responses:
        final_resp['flow_responses'] = flow_responses
    return final_resp


@router.post(
    '/{identifier}/sessions',
    tags=['Session'],
    summary='チャットボット履歴の参照',
    description='チャットボットの履歴を指定した日数分取得します。',
    response_model=SessionsResponse,
    responses={
        402: {'model': ErrorResponse, 'description': 'APIキーがセットされていないか誤っている場合'},
        404: {'model': ErrorResponse, 'description': 'プロンプトまたは生成結果が見つからない場合'},
        500: {'model': ErrorResponse, 'description': 'サーバでの処理に問題が発生した場合'},
    },
    response_model_exclude_none=True,
)
async def sessions(
    request: Request,
    query: SessionsQuery,
    identifier: str = Path(description='プロンプト識別子をセットします。'),
    x_api_key: Optional[str] = Header(default=None, description='プロンプトごとに発行されるAPIキーをセットします。フロントエンドから呼び出す場合は、プロンプトの許可オリジンにセットされたオリジンからのアクセスであればAPIキーのセットは不要です。'),
    db: Session = Depends(get_db),
    log_util: LogUtil = Depends(LogUtil)):

    logger = log_util.get_logger()

    # Promptの取得
    try:
        identifier_uuid = UUID(identifier)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Identifier is invalid UUID format')
    prompt = db.query(Prompt).filter(Prompt.identifier == identifier_uuid).first()
    if prompt is None:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={'detail': 'Prompt not found'})

    # CORSまたはAPIキーの確認
    origin = request.headers.get('Origin')
    if origin is None:
        if x_api_key is None:
            return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'API Key required'})
        if x_api_key != prompt.api_key:
            return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'API Key invalid'})

    end_date = None
    if query.end_date is not None:
        try:
            jst = pytz.timezone('Asia/Tokyo')
            end_date = dt.strptime(query.end_date, '%Y-%m-%d').astimezone(jst)
        except Exception as e:
            pass
    logs = log_util.get_generation_log_by_date(identifier_uuid, end_date, query.days, query.user_key)

    results = []
    for log in logs:
        if 'session_id' not in log:
            continue
        idx = None
        session_id = log['session_id']
        for i in range(0, len(results)):
            if session_id == results[i]['session_id']:
                idx = i
                break
        ai_message = normalize_message_segments(log.get('ai_message'), logger=logger, role='ai', log_ref=session_id)
        human_message = normalize_message_segments(log.get('human_message'), logger=logger, role='user', log_ref=session_id)
        context = log['context'] if 'context' in log and log['context'] else []
        if len(context) < 1 and 'tool_requests' in log and log['tool_requests']:
            for i in range(0, len(log['tool_requests'])):
                if log['tool_requests'][i]['name'] == 'KnowledgeStoreTool':
                    arguments = json.loads(log['tool_requests'][i]['arguments'])
                    if type(arguments) == str:
                        arguments = json.loads(arguments)
                    context.append({
                        'page_content': log['tool_responses'][i]['content'],
                        'score': '',
                        'title': arguments['message'],
                    })
        if idx is None:
            results.append({
                'session_id': log['session_id'],
                'messages': [
                    { 'role': 'ai', 'message': ai_message, 'context': context },
                    { 'role': 'user', 'message': human_message },
                ],
                'generated_at': log['generated_at']
            })
        else:
            results[idx]['messages'].append({ 'role': 'ai', 'message': ai_message, 'context': context })
            results[idx]['messages'].append({ 'role': 'user', 'message': human_message })
    
    for i in range(0, len(results)):
        results[i]['messages'].reverse()

    return SessionsResponse(sessions=results)
