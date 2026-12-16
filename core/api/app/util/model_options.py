"""AIモデルのオプション（ai_models.options）を、プロバイダーごとのパラメーターに変換する。

オプションはプロバイダーに依存しない共通の形式で書く（JSON）:

    {
      "temperature": false,          # temperatureを送るか（既定: true）
      "max_tokens": true,            # 最大トークン数を送るか（既定: true）
      "reasoning": {                 # 推論（思考）の強さを選べるモデルだけ書く
        "effort_types": ["none", "low", "medium", "high"],  # 画面で選べる値
        "default_effort": "none",    # 既定の値
        "method": "budget"           # 指定の方式（プロバイダーごと。下記）
      },
      "web_search": true,            # プロバイダー組み込みのWeb検索を使うか
      "structured_output": true,     # 構造化出力（JSONスキーマ）を使うか
      "extra": {}                    # APIにそのまま渡す追加のパラメーター（Anthropicのみ）
    }

effortの値は none / minimal / low / medium / high / xhigh / max。プロバイダーごとの変換:

- OpenAI: reasoning.effort にそのまま渡す。
- Anthropic: method が "adaptive"（既定）なら thinking を adaptive にして effort を渡す。
  "budget" なら thinking の budget_tokens に換算する（adaptive に対応していないモデル用）。
  none なら thinking を送らない。
- Google: method が "level"（Gemini 3以降の既定）なら thinking_level、
  "budget"（それより前の既定）なら thinking_budget に換算する。

互換のため、OpenAIの "web_search_preview" も "web_search" として読む。
"""

import json
from typing import Any, Optional

EFFORTS = ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')

KNOWN_KEYS = {
    'temperature', 'max_tokens', 'reasoning', 'web_search', 'web_search_preview',
    'structured_output', 'extra', 'azure_deployment', 'web_search_tool',
}

ANTHROPIC_EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')
ANTHROPIC_THINKING_BUDGETS = {
    'minimal': 1024, 'low': 2048, 'medium': 8192, 'high': 16384, 'xhigh': 24576, 'max': 32000,
}
ANTHROPIC_DEFAULT_MAX_TOKENS = 8192
ANTHROPIC_WEB_SEARCH_TOOL = 'web_search_20250305'

GOOGLE_THINKING_LEVELS = ('minimal', 'low', 'medium', 'high')
GOOGLE_THINKING_BUDGETS = {
    'none': 0, 'minimal': 512, 'low': 1024, 'medium': 8192, 'high': 24576, 'xhigh': 24576, 'max': 24576,
}


def load_options(text) -> dict:
    """ai_models.options の文字列を辞書にする。空・不正なJSONなら空の辞書。"""
    if isinstance(text, dict):
        return dict(text)
    if not text or not str(text).strip():
        return {}
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def sends_temperature(options: dict) -> bool:
    return options.get('temperature', True) is not False


def sends_max_tokens(options: dict) -> bool:
    return options.get('max_tokens', True) is not False


def uses_web_search(options: dict, ai_model_class: str) -> bool:
    if 'web_search' in options:
        return options['web_search'] is True
    if 'web_search_preview' in options:
        return options['web_search_preview'] is True
    # Anthropicのモデルは、以前は指定がなくても組み込みのWeb検索を使っていた
    return ai_model_class == 'ANTHROPIC'


def uses_structured_output(options: dict) -> bool:
    return options.get('structured_output') is True


def reasoning_config(options: dict) -> Optional[dict]:
    reasoning = options.get('reasoning')
    return reasoning if isinstance(reasoning, dict) else None


def resolve_effort(options: dict, requested: Optional[str] = None) -> Optional[str]:
    """使うeffortを決める。推論の設定がなければNone。

    requested（リクエストで指定された値）は、effort_types に含まれるときだけ使う。
    """
    reasoning = reasoning_config(options)
    if reasoning is None:
        return None
    effort_types = reasoning.get('effort_types') or []
    if requested and (not effort_types or requested in effort_types):
        return requested
    default = reasoning.get('default_effort')
    if default:
        return default
    return effort_types[0] if effort_types else None


# ---------------------------------------------------------------------------
# プロバイダーごとのパラメーター
# ---------------------------------------------------------------------------

def openai_kwargs(options: dict, temperature, max_tokens, effort) -> dict:
    """ChatOpenAI に渡す追加のパラメーター。"""
    kwargs: dict[str, Any] = {}
    if sends_temperature(options) and temperature is not None:
        kwargs['temperature'] = temperature
    if sends_max_tokens(options) and max_tokens:
        kwargs['max_tokens'] = max_tokens
    if reasoning_config(options) is not None:
        if effort:
            kwargs['reasoning'] = {'effort': effort, 'summary': 'auto'}
        kwargs['output_version'] = 'responses/v1'
    return kwargs


def anthropic_kwargs(options: dict, temperature, max_tokens, effort) -> dict:
    """ChatAnthropic に渡す追加のパラメーター。"""
    kwargs: dict[str, Any] = {}
    max_tokens = max_tokens if (sends_max_tokens(options) and max_tokens) else None
    thinking = None
    reasoning = reasoning_config(options)
    if reasoning is not None and effort and effort != 'none':
        method = reasoning.get('method') or 'adaptive'
        if method == 'budget':
            budget = ANTHROPIC_THINKING_BUDGETS.get(effort, ANTHROPIC_THINKING_BUDGETS['medium'])
            thinking = {'type': 'enabled', 'budget_tokens': budget}
            # max_tokens は思考のトークンも含むため、予算の分を足す
            max_tokens = budget + (max_tokens or ANTHROPIC_DEFAULT_MAX_TOKENS)
        else:
            thinking = {'type': 'adaptive', 'display': 'summarized'}
            kwargs['effort'] = effort if effort in ANTHROPIC_EFFORTS else 'low'
    elif reasoning is not None and effort == 'none' and (reasoning.get('method') or 'adaptive') == 'adaptive':
        # 思考を止められないモデルもあるため、thinkingは送らず、effortを最小にする
        kwargs['effort'] = 'low'
    if thinking is not None:
        kwargs['thinking'] = thinking
    elif sends_temperature(options) and temperature is not None:
        # thinkingを使うときはtemperatureを送れない
        kwargs['temperature'] = temperature
    if max_tokens:
        kwargs['max_tokens'] = max_tokens
    model_kwargs = dict(options.get('extra') or {})
    # 共通の形式にない項目は、以前と同じくAPIにそのまま渡す
    model_kwargs.update({key: value for key, value in options.items() if key not in KNOWN_KEYS})
    if model_kwargs:
        kwargs['model_kwargs'] = model_kwargs
    return kwargs


def is_gemini_3_or_later(model_name: str) -> bool:
    name = (model_name or '').lower().replace('models/', '')
    if not name.startswith('gemini-'):
        return False
    try:
        return int(name.split('-')[1].split('.')[0]) >= 3
    except (IndexError, ValueError):
        return False


def google_kwargs(options: dict, model_name: str, temperature, max_tokens, effort) -> dict:
    """ChatGoogleGenerativeAI に渡す追加のパラメーター。"""
    kwargs: dict[str, Any] = {}
    if sends_temperature(options) and temperature is not None:
        kwargs['temperature'] = temperature
    if sends_max_tokens(options) and max_tokens:
        kwargs['max_output_tokens'] = max_tokens
    reasoning = reasoning_config(options)
    if reasoning is not None and effort:
        method = reasoning.get('method') or ('level' if is_gemini_3_or_later(model_name) else 'budget')
        if method == 'level':
            if effort in GOOGLE_THINKING_LEVELS:
                kwargs['thinking_level'] = effort
                kwargs['include_thoughts'] = True
        else:
            budget = GOOGLE_THINKING_BUDGETS.get(effort)
            if budget is not None:
                kwargs['thinking_budget'] = budget
                if budget > 0:
                    kwargs['include_thoughts'] = True
    return kwargs


def web_search_tool(ai_model_class: str, options: dict) -> Optional[dict]:
    """プロバイダー組み込みのWeb検索ツール。使わないならNone。"""
    if not uses_web_search(options, ai_model_class):
        return None
    if ai_model_class in ('OPENAI', 'OPENAI_REASONING'):
        return {'type': 'web_search_preview'}
    if ai_model_class == 'ANTHROPIC':
        return {'type': options.get('web_search_tool') or ANTHROPIC_WEB_SEARCH_TOOL, 'name': 'web_search'}
    if ai_model_class == 'GOOGLE':
        return {'google_search': {}}
    return None


def structured_output_method(ai_model_class: str) -> Optional[str]:
    """with_structured_output の method。Noneならライブラリの既定。"""
    if ai_model_class == 'ANTHROPIC':
        # 既定の function_calling はツールの強制呼び出しで、thinking と併用できない
        return 'json_schema'
    return None


# ---------------------------------------------------------------------------
# 応答の解析
# ---------------------------------------------------------------------------

def reasoning_texts(part) -> list:
    """応答のcontentの1要素から、表示する思考の文章を取り出す。

    OpenAI（Responses API）は {"type": "reasoning", "summary": [{"text": ...}]}、
    Anthropic と Google は {"type": "thinking", "thinking": ...} の形で返す。
    """
    if not isinstance(part, dict):
        return []
    ptype = part.get('type')
    if ptype == 'reasoning':
        texts = []
        for summary in part.get('summary') or []:
            text = summary.get('text') if isinstance(summary, dict) else None
            if isinstance(text, str) and text:
                texts.append(text)
        return texts
    if ptype == 'thinking':
        text = part.get('thinking')
        return [text] if isinstance(text, str) and text else []
    return []


def is_reasoning_part(part) -> bool:
    return isinstance(part, dict) and part.get('type') in ('reasoning', 'thinking')
