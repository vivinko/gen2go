from pathlib import Path
import sys
import os
import types

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.append(str(PROJECT_ROOT))
APP_DIR = PROJECT_ROOT / 'app'
if str(APP_DIR) not in sys.path:
    sys.path.append(str(APP_DIR))

# app.util.log_util は database.SessionLocal を import する
# （gen2go_platform.kvstore.generation_log_store.GenerationLogStore を
# settings/SessionLocalで薄くラップしているだけ）。test_job_status_store.py と
# 同じ慣習で、実DB接続を避けるためスタブに差し替える。
if 'database' not in sys.modules:
    database_stub = types.ModuleType('database')
    database_stub.Prompt = object
    database_stub.Config = object
    database_stub.KnowledgeStore = object
    database_stub.KnowledgeDocument = object
    database_stub.SessionLocal = lambda: None
    database_stub.engine = object()

    def _fake_get_db():
        yield None

    database_stub.get_db = _fake_get_db
    sys.modules['database'] = database_stub

_REQUIRED_ENV = {
    'API_ROOT': 'http://localhost',
    'OPENAI_API_KEY': 'test-key',
    'AZURE_OPENAI_API_KEY': 'test',
    'AZURE_OPENAI_ENDPOINT': 'https://example.openai.azure.com',
    'GOOGLE_API_KEY': 'test',
    'ANTHROPIC_API_KEY': 'test',
    'GROQ_API_KEY': 'test',
    'COHERE_API_KEY': 'test',
    'TAVILY_API_KEY': 'test',
    'GOOGLE_CSE_ID': 'test',
    'GOOGLE_CSE_API_KEY': 'test',
    'TOKEN_COUNT_ENCODING': 'cl100k_base',
    'DEFAULT_ALLOW_ORIGINS': '*',
    'PG_DATABASE': 'gen2go',
    'PG_HOST': 'localhost',
    'PG_PORT': '5432',
    'PG_USER': 'postgres',
    'PG_PASSWORD': 'postgres',
    'MANAGEMENT_API_ROOT': 'http://localhost',
    'MANAGEMENT_API_KEY': 'test',
    'NO_CHARGE_PLAN_AMOUNT': '0',
}

for key, value in _REQUIRED_ENV.items():
    os.environ.setdefault(key, value)


def test_wrapper_uses_session_local():
    # 呼び出し規約 LogUtil(db=Depends(get_db))（routers/core.py・routers/jobs.py・
    # routers/image_generation.py・routers/logs.py等）を維持しつつ、
    # database.SessionLocalをplatform側のGenerationLogStoreに渡していることを確認する。
    from app.util.log_util import LogUtil

    log_util = LogUtil(db=None)

    assert log_util._store._db_session_factory is sys.modules['database'].SessionLocal


def test_context_docs_to_logs_returns_none_for_empty_input():
    from app.util.log_util import LogUtil

    log_util = LogUtil(db=None)

    assert log_util.context_docs_to_logs(None, knowledge_store=None) is None
    assert log_util.context_docs_to_logs([], knowledge_store=None) is None


def test_context_docs_to_logs_copies_page_content_and_metadata():
    from app.util.log_util import LogUtil

    class _FakeDoc:
        def __init__(self, page_content, metadata):
            self.page_content = page_content
            self.metadata = metadata

    log_util = LogUtil(db=None)
    docs = [_FakeDoc('hello world', {'score': 0.9, 'source': 'faq.pdf'})]

    logs = log_util.context_docs_to_logs(docs, knowledge_store=None)

    assert logs == [{'page_content': 'hello world', 'score': 0.9, 'source': 'faq.pdf'}]


def test_get_usage_tokens_returns_none_pair_when_no_usage_metadata():
    from app.util.log_util import get_usage_tokens

    class _FakeAIMessage:
        usage_metadata = None

    assert get_usage_tokens(_FakeAIMessage()) == (None, None)


def test_get_usage_tokens_extracts_input_and_output_tokens():
    from app.util.log_util import get_usage_tokens

    class _FakeAIMessage:
        usage_metadata = {'input_tokens': 10, 'output_tokens': 20}

    assert get_usage_tokens(_FakeAIMessage()) == (10, 20)


def test_context_docs_to_logs_converts_decimal_to_float_for_json():
    # RAGのスコアなど、metadataにDecimalが入っていてもjson.dumpsできること。
    import json
    from decimal import Decimal
    from app.util.log_util import LogUtil

    class _FakeDoc:
        def __init__(self, page_content, metadata):
            self.page_content = page_content
            self.metadata = metadata

    log_util = LogUtil(db=None)
    logs = log_util.context_docs_to_logs([_FakeDoc('hello', {'score': Decimal('0.75'), 'page_label': 3})], knowledge_store=None)

    assert logs == [{'page_content': 'hello', 'score': 0.75, 'page_label': 3}]
    assert isinstance(logs[0]['score'], float)
    json.dumps(logs)

