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

# app.util.chat_history_util は database.engine を import する。他のテスト
# （test_log_util.py, test_job_status_store.py 等）と同じ慣習で、実DB接続を
# 避けるためスタブに差し替える。
_FAKE_ENGINE = object()

if 'database' not in sys.modules:
    database_stub = types.ModuleType('database')
    database_stub.Prompt = object
    database_stub.Config = object
    database_stub.KnowledgeStore = object
    database_stub.KnowledgeDocument = object
    database_stub.SessionLocal = lambda: None
    database_stub.engine = _FAKE_ENGINE

    def _fake_get_db():
        yield None

    database_stub.get_db = _fake_get_db
    sys.modules['database'] = database_stub
else:
    # 他のテストファイルが先にstubを設定していた場合でも、このファイルが
    # 使うengine属性が確実に存在するようにする。
    if not hasattr(sys.modules['database'], 'engine'):
        sys.modules['database'].engine = _FAKE_ENGINE
    _FAKE_ENGINE = sys.modules['database'].engine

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


def test_wrapper_passes_engine_to_platform(monkeypatch):
    from app.util import chat_history_util

    captured = {}

    def _fake_get_chat_message_history(prompt_identifier, session_id, history_size, **kwargs):
        captured['args'] = (prompt_identifier, session_id, history_size)
        captured['kwargs'] = kwargs
        return 'sentinel'

    monkeypatch.setattr(chat_history_util, '_get_chat_message_history', _fake_get_chat_message_history)

    result = chat_history_util.get_chat_message_history('prompt-1', 'session-1', history_size=20)

    assert result == 'sentinel'
    assert captured['args'] == ('prompt-1', 'session-1', 20)
    assert captured['kwargs'] == {'db_engine': _FAKE_ENGINE}
