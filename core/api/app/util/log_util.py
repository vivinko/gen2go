"""LogUtilの薄いラッパー。

生成ログの読み書きの実体は gen2go_platform.kvstore.generation_log_store にある。

このファイルには、`GenerationLogStore`に属さない純粋なビジネスロジック
（`context_docs_to_logs`によるcontext_docsの整形、ロガー初期化、
`get_usage_tokens`）と、既存呼び出し規約（`LogUtil(db=Depends(get_db))`と
してインスタンス化し、`save_generation_log`/`lookup_generation_log`/
`get_generation_log_by_date`/`get_generation_log_by_timestamp`を呼ぶ、
routers/services側の計10箇所以上）を変更せずに済ませるための薄いラッパー
のみを残す。`db_session_factory`を解決してplatform側の実装に渡すのがこのファイルの役割。
"""

from fastapi import Depends
from decimal import Decimal
from typing import Optional
from datetime import datetime as dt, timedelta
import pytz
from langchain_core.messages.ai import AIMessage
from database import KnowledgeStore, KnowledgeDocument, get_db, SessionLocal
from gen2go_platform.kvstore.generation_log_store import GenerationLogStore
import logging
import sys

logger = logging.getLogger('uvicorn')
logger.setLevel(logging.DEBUG)
if not logger.hasHandlers():
    handler = logging.StreamHandler(sys.stdout)
    formatter = logging.Formatter('%(name)s %(message)s')
    handler.setFormatter(formatter)
    logger.addHandler(handler)

def get_logger(debug: bool=False):
    if debug:
        logger.setLevel(logging.DEBUG)
    return logger

async def shutdown_logger():
    await logger.shutdown()


def _build_generation_log_store() -> GenerationLogStore:
    return GenerationLogStore(db_session_factory=SessionLocal)


class LogUtil(object):
    def __init__(self, db=Depends(get_db)):
        self.db = db
        self._store = _build_generation_log_store()

    def get_logger(self, debug: bool=False):
        if debug:
            logger.setLevel(logging.DEBUG)
        return logger

    def save_generation_log(
            self,
            prompt,
            input_tokens,
            output_tokens,
            system_message,
            human_message,
            ai_message,
            start_time,
            generation_time,
            total_generation_time,
            knowledge_store,
            context_docs,
            save_content,
            model_api_key_mode,
            is_custom_model,
            lookup_key,
            session_id=None,
            input_image_size=None,
            user_key=None,
            use_examples=False,
            use_tool=False,
            use_deep_research=False,
            use_image_model=False,
            tool_requests=None,
            tool_responses=None,
            params=None,
            system_params=None,
            ai_app=False,
            image_url=None,
            image_key=None,
        ):

        generation_log = {
            'prompt_identifier': str(prompt.identifier),
            'generated_at': start_time.isoformat(),
            'group_id': prompt.group_id,
            'status': 'SUCCESS',
            'temperature': prompt.temperature,
            'max_tokens': prompt.max_tokens,
            'input_tokens': input_tokens,
            'input_image_size': input_image_size,
            'output_tokens': output_tokens,
            'generation_time': generation_time.total_seconds(),
            'total_generation_time': total_generation_time.total_seconds(),
            'save_content': save_content,
            'system_message': None,
            'human_message': None,
            'ai_message': None,
            'context': None,
            'knowledge_store_identifier': str(knowledge_store.identifier) if knowledge_store is not None else None,
            'search_engine_id': prompt.search_engine_id,
            'use_model_id': prompt.use_model_id if not use_image_model else prompt.use_image_model_id,
            'custom_model_name': prompt.custom_model_name if is_custom_model else None,
            'model_api_key_mode': model_api_key_mode,
            'use_examples': use_examples,
            'use_tool': use_tool,
            'use_deep_research': use_deep_research,
            'use_image_model': use_image_model,
            'top_k': prompt.top_k,
            'reranker_top_n': prompt.reranker_top_n,
            'ai_app': ai_app,
        }
        if save_content:
            generation_log['system_message'] = system_message
            generation_log['human_message'] = human_message
            generation_log['ai_message'] = ai_message
            generation_log['context'] = self.context_docs_to_logs(context_docs, knowledge_store=knowledge_store, use_decimal=False)
            generation_log['tool_requests'] = tool_requests
            generation_log['tool_responses'] = tool_responses
            generation_log['params'] = params
            generation_log['system_params'] = system_params
            generation_log['image_url'] = image_url
            generation_log['image_key'] = image_key
        if lookup_key:
            generation_log['lookup_key'] = lookup_key
        if session_id:
            generation_log['session_id'] = session_id
        if user_key:
            generation_log['user_key'] = user_key
            generation_log['prompt_user_identifier'] = '%s_%s' % (str(prompt.identifier), user_key)

        logger.debug(generation_log)

        try:
            self._store.put_log(generation_log)
        except Exception as e:
            logger.error(e)

    def context_docs_to_logs(self, context_docs: Optional[list], knowledge_store: KnowledgeStore, use_decimal: bool=True):
        # use_decimal は呼び出し側との互換のため引数として残しているが未使用。
        # 戻り値はチャットの応答（json.dumps）と生成ログ（JSONB）の両方に使うため、Decimalは常にfloatにする。
        if context_docs is None or len(context_docs) < 1:
            return None
        context_logs = []
        for doc in context_docs:
            context_log = {
                'page_content': doc.page_content,
            }
            for meta_key, meta_value in doc.metadata.items():
                context_log[meta_key] = float(meta_value) if isinstance(meta_value, Decimal) else meta_value
            if 'knowledge_document_identifier' in context_log:
                context_log['knowledge_store_identifier'] = str(knowledge_store.identifier)
                row = self.db.query(KnowledgeDocument).filter(KnowledgeDocument.identifier == context_log['knowledge_document_identifier']).first()
                if row:
                    if row.source_type in ['FILE', 'CSV']:
                        context_log['title'] = row.text_source
            context_logs.append(context_log)
        return context_logs

    def lookup_generation_log(self, prompt_identifier, lookup_key):
        return self._store.query_by_lookup_key(prompt_identifier, lookup_key)

    def get_generation_log_by_date(self, prompt_identifier, end_date=None, days=7, user_key=None):
        if end_date is None:
            jst = pytz.timezone('Asia/Tokyo')
            end_date = dt.now(jst)

        start_date = end_date - timedelta(days=days)
        start_date = start_date.replace(hour=0, minute=0, second=0, microsecond=0)
        end_date = end_date.replace(hour=23, minute=59, second=59, microsecond=999999)
        start_iso = start_date.astimezone(pytz.utc).isoformat()
        end_iso = end_date.astimezone(pytz.utc).isoformat()

        if user_key:
            prompt_user_identifier = '%s_%s' % (str(prompt_identifier), user_key)
            logger.debug(prompt_user_identifier)
            return self._store.query_by_user_session(prompt_user_identifier, start_iso, end_iso)
        return self._store.query_by_prompt(prompt_identifier, start_iso, end_iso)

    def get_generation_log_by_timestamp(self, prompt_identifier, start_timestamp, end_timestamp):
        return self._store.query_by_prompt(
            prompt_identifier,
            start_timestamp.astimezone(pytz.utc).isoformat(),
            end_timestamp.astimezone(pytz.utc).isoformat(),
        )


def get_usage_tokens(ai_message: AIMessage):
    if ai_message.usage_metadata is None:
        return (None, None)
    return (
        ai_message.usage_metadata['input_tokens'] if 'input_tokens' in ai_message.usage_metadata else None,
        ai_message.usage_metadata['output_tokens'] if 'output_tokens' in ai_message.usage_metadata else None,
    )
