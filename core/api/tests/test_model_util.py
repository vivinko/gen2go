from pathlib import Path
import json
import sys
import types

APP_DIR = Path(__file__).resolve().parents[1] / 'app'
if str(APP_DIR) not in sys.path:
    sys.path.append(str(APP_DIR))

# util.model_util は database.Prompt を import する。実DB接続を避けるためスタブにする
# （他のテストファイルと同じ慣習）。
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

import pytest
from pydantic import BaseModel

from util.model_util import ModelUtil


class _Logger:
    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class _LogUtil:
    def get_logger(self):
        return _Logger()


def _prompt(ai_model_class, ai_model_name, options):
    ai_model = types.SimpleNamespace(
        ai_model_class=ai_model_class, ai_model_name=ai_model_name,
        options=json.dumps(options), consumption_credits_ft=None,
    )
    return types.SimpleNamespace(ai_models=ai_model, custom_model_name='')


class _Answer(BaseModel):
    answer: str


@pytest.mark.parametrize('ai_model_class,ai_model_name,options', [
    ('OPENAI', 'gpt-6-luna', {'temperature': False, 'reasoning': {'effort_types': ['none', 'low'], 'default_effort': 'none'}, 'web_search': True, 'structured_output': True}),
    ('OPENAI_REASONING', 'o3', {'temperature': False, 'max_tokens': True}),
    ('ANTHROPIC', 'claude-opus-5-5', {'temperature': False, 'reasoning': {'effort_types': ['low', 'high'], 'default_effort': 'low'}, 'structured_output': True}),
    ('ANTHROPIC', 'claude-sonnet-4-5-20250929', {'reasoning': {'effort_types': ['none', 'high'], 'default_effort': 'none', 'method': 'budget'}}),
    ('GOOGLE', 'gemini-3-flash-preview', {'temperature': False, 'reasoning': {'effort_types': ['minimal', 'low'], 'default_effort': 'minimal'}, 'structured_output': True}),
    ('GOOGLE', 'gemini-2.5-flash', {'reasoning': {'effort_types': ['none', 'high'], 'default_effort': 'none'}}),
])
def test_get_model_builds_each_provider(ai_model_class, ai_model_name, options):
    util = ModelUtil(log_util=_LogUtil())
    loaded = util.get_model(_prompt(ai_model_class, ai_model_name, options), {}, 0.7, 1000, output_schema=_Answer)
    assert loaded is not None
    assert loaded['structured_output_enabled'] is (options.get('structured_output') is True)


def test_get_model_ignores_effort_outside_effort_types():
    util = ModelUtil(log_util=_LogUtil())
    options = {'reasoning': {'effort_types': ['low', 'high'], 'default_effort': 'low'}}
    loaded = util.get_model(_prompt('ANTHROPIC', 'claude-opus-5-5', options), {}, 0.7, 1000, effort='max')
    assert loaded['effort'] == 'low'
    assert loaded['llm'].effort == 'low'
