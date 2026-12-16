from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parents[1] / 'app'
if str(APP_DIR) not in sys.path:
    sys.path.append(str(APP_DIR))

import pytest
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI

from util import model_options as mo


def _reasoning(effort_types, default, method=None):
    reasoning = {'effort_types': effort_types, 'default_effort': default}
    if method:
        reasoning['method'] = method
    return {'reasoning': reasoning}


# ---------------------------------------------------------------------------
# 共通
# ---------------------------------------------------------------------------

def test_load_options_handles_empty_and_invalid():
    assert mo.load_options('') == {}
    assert mo.load_options(None) == {}
    assert mo.load_options('{broken') == {}
    assert mo.load_options('[1]') == {}
    assert mo.load_options('{"temperature": false}') == {'temperature': False}


def test_resolve_effort_uses_requested_only_when_allowed():
    options = _reasoning(['none', 'low', 'high'], 'none')
    assert mo.resolve_effort(options, 'high') == 'high'
    assert mo.resolve_effort(options, 'max') == 'none'
    assert mo.resolve_effort(options, None) == 'none'
    assert mo.resolve_effort({}, 'high') is None


def test_web_search_flags():
    assert mo.uses_web_search({'web_search': True}, 'GOOGLE')
    assert mo.uses_web_search({'web_search_preview': True}, 'OPENAI')
    assert not mo.uses_web_search({}, 'OPENAI')
    # Anthropicは、指定がなければ以前と同じく使う
    assert mo.uses_web_search({}, 'ANTHROPIC')
    assert not mo.uses_web_search({'web_search': False}, 'ANTHROPIC')
    assert mo.web_search_tool('OPENAI', {'web_search': True}) == {'type': 'web_search_preview'}
    assert mo.web_search_tool('ANTHROPIC', {}) == {'type': 'web_search_20250305', 'name': 'web_search'}
    assert mo.web_search_tool('ANTHROPIC', {'web_search_tool': 'web_search_20260318'})['type'] == 'web_search_20260318'
    assert mo.web_search_tool('GOOGLE', {'web_search': True}) == {'google_search': {}}
    assert mo.web_search_tool('GOOGLE', {}) is None


def test_reasoning_texts_for_each_provider():
    assert mo.reasoning_texts({'type': 'reasoning', 'summary': [{'text': 'a'}, {'text': ''}, {'text': 'b'}]}) == ['a', 'b']
    assert mo.reasoning_texts({'type': 'thinking', 'thinking': 'c', 'index': 0}) == ['c']
    assert mo.reasoning_texts({'type': 'thinking', 'signature': 'x'}) == []
    assert mo.reasoning_texts({'type': 'text', 'text': 'd'}) == []
    assert mo.is_reasoning_part({'type': 'thinking'})
    assert not mo.is_reasoning_part('text')


# ---------------------------------------------------------------------------
# OpenAI
# ---------------------------------------------------------------------------

def test_openai_reasoning_and_flags():
    options = {'temperature': False, 'max_tokens': True, **_reasoning(['none', 'low'], 'none')}
    kwargs = mo.openai_kwargs(options, 0.7, 1000, 'low')
    assert kwargs == {'max_tokens': 1000, 'reasoning': {'effort': 'low', 'summary': 'auto'}, 'output_version': 'responses/v1'}
    llm = ChatOpenAI(api_key='test', model='gpt-6-luna', **kwargs)
    assert llm.temperature is None


def test_openai_without_reasoning_sends_temperature():
    assert mo.openai_kwargs({}, 0.3, None, None) == {'temperature': 0.3}


# ---------------------------------------------------------------------------
# Anthropic
# ---------------------------------------------------------------------------

def _anthropic_payload(kwargs, model='claude-opus-5-5'):
    llm = ChatAnthropic(anthropic_api_key='test', model_name=model, **kwargs)
    payload = llm._get_request_payload([HumanMessage('hi')])
    payload.pop('messages')
    return payload


def test_anthropic_adaptive_thinking_with_effort():
    options = {'temperature': False, **_reasoning(['low', 'medium', 'high'], 'medium')}
    payload = _anthropic_payload(mo.anthropic_kwargs(options, 0.7, 4000, 'high'))
    assert payload['thinking'] == {'type': 'adaptive', 'display': 'summarized'}
    assert payload['output_config'] == {'effort': 'high'}
    assert payload['max_tokens'] == 4000
    assert 'temperature' not in payload


def test_anthropic_adaptive_none_lowers_effort_without_thinking():
    options = _reasoning(['none', 'low'], 'none')
    payload = _anthropic_payload(mo.anthropic_kwargs(options, None, None, 'none'))
    assert 'thinking' not in payload
    assert payload['output_config'] == {'effort': 'low'}


def test_anthropic_budget_thinking_adds_budget_to_max_tokens():
    options = _reasoning(['none', 'low', 'high'], 'none', method='budget')
    payload = _anthropic_payload(mo.anthropic_kwargs(options, 0.7, 1000, 'high'), model='claude-sonnet-4-5-20250929')
    assert payload['thinking'] == {'type': 'enabled', 'budget_tokens': 16384}
    assert payload['max_tokens'] == 16384 + 1000
    assert 'temperature' not in payload
    assert 'output_config' not in payload


def test_anthropic_budget_none_sends_temperature():
    options = _reasoning(['none', 'low'], 'none', method='budget')
    payload = _anthropic_payload(mo.anthropic_kwargs(options, 0.5, 1000, 'none'), model='claude-sonnet-4-5-20250929')
    assert 'thinking' not in payload
    assert payload['temperature'] == 0.5


def test_anthropic_extra_and_unknown_keys_are_passed_through():
    options = {'web_search': True, 'extra': {'top_k': 5}, 'betas': ['x']}
    kwargs = mo.anthropic_kwargs(options, None, None, None)
    assert kwargs['model_kwargs'] == {'top_k': 5, 'betas': ['x']}


def test_anthropic_structured_output_avoids_forced_tool_use():
    assert mo.structured_output_method('ANTHROPIC') == 'json_schema'
    assert mo.structured_output_method('OPENAI') is None


# ---------------------------------------------------------------------------
# Google
# ---------------------------------------------------------------------------

def _google_thinking(kwargs, model):
    llm = ChatGoogleGenerativeAI(google_api_key='test', model=model, **kwargs)
    request = llm._prepare_request([HumanMessage('hi')])
    return llm, request['config'].thinking_config


def test_google_gemini3_uses_thinking_level():
    options = {'temperature': False, **_reasoning(['minimal', 'low', 'high'], 'minimal')}
    kwargs = mo.google_kwargs(options, 'gemini-3-flash-preview', 0.7, 2000, 'low')
    assert kwargs == {'max_output_tokens': 2000, 'thinking_level': 'low', 'include_thoughts': True}
    llm, thinking = _google_thinking(kwargs, 'gemini-3-flash-preview')
    assert thinking.thinking_level.value == 'LOW'
    assert thinking.include_thoughts is True
    # temperatureを送らないと、ライブラリはGemini 3の推奨値（1.0）を使う
    assert llm.temperature == 1.0


def test_google_gemini25_uses_thinking_budget():
    options = _reasoning(['none', 'low', 'high'], 'none')
    kwargs = mo.google_kwargs(options, 'gemini-2.5-flash', 0.3, None, 'none')
    assert kwargs == {'temperature': 0.3, 'thinking_budget': 0}
    _, thinking = _google_thinking(kwargs, 'gemini-2.5-flash')
    assert thinking.thinking_budget == 0
    kwargs = mo.google_kwargs(options, 'gemini-2.5-flash', 0.3, None, 'high')
    assert kwargs['thinking_budget'] == 24576 and kwargs['include_thoughts'] is True


def test_google_level_ignores_unsupported_effort():
    options = _reasoning(['none', 'low'], 'none', method='level')
    assert mo.google_kwargs(options, 'gemini-3-pro-preview', None, None, 'none') == {}


@pytest.mark.parametrize('name,expected', [
    ('gemini-3-pro-preview', True), ('models/gemini-3.5-flash', True), ('gemini-2.5-flash', False),
    ('gemini-10-ultra', True), ('gemma-3', False), ('', False),
])
def test_is_gemini_3_or_later(name, expected):
    assert mo.is_gemini_3_or_later(name) is expected
