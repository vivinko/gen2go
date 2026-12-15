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

# app.util.job_status_store は database.SessionLocal を import する
# （gen2go_platform.kvstore.job_status_store.JobStatusStore を
# SessionLocalで薄くラップしているだけ）。他のテスト
# （test_log_util.py 等）と同じ慣習で、実DB接続を避けるためスタブに差し替える。
if 'database' not in sys.modules:
    database_stub = types.ModuleType('database')
    database_stub.Prompt = object
    database_stub.Config = object
    database_stub.KnowledgeStore = object
    database_stub.KnowledgeDocument = object
    database_stub.SessionLocal = lambda: None
    database_stub.engine = object()  # test_chat_history_util.py 等、他のテストも参照する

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

def test_wrapper_uses_session_local_with_no_args():
    # 引数なしの呼び出し規約 JobStatusStore()（routers/jobs.py）を維持しつつ、
    # database.SessionLocalをplatform側の実装に渡していることを確認する。
    from app.util.job_status_store import JobStatusStore

    store = JobStatusStore()

    assert store._db_session_factory is sys.modules['database'].SessionLocal
