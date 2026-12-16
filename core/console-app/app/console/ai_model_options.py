"""AIモデルのオプション（ai_models.options）の検証。

オプションはプロバイダーに依存しない共通の形式で書く。各項目の意味と、プロバイダーごとの
変換は core/api/app/util/model_options.py を参照。
"""

import json

EFFORTS = ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
REASONING_METHODS = ('adaptive', 'budget', 'level')
BOOLEAN_KEYS = ('temperature', 'max_tokens', 'web_search', 'web_search_preview', 'structured_output')

HELP_TEXT = (
    'JSONで指定します（空ならすべて既定）。例: '
    '{"temperature": false, "max_tokens": true, '
    '"reasoning": {"effort_types": ["none", "low", "medium", "high"], "default_effort": "none"}, '
    '"web_search": true, "structured_output": true}。'
    'temperature / max_tokens: 送るか（既定: true）。'
    'reasoning: 推論の強さを選べるモデルだけ書く。effort_types は none / minimal / low / medium / high / xhigh / max から選ぶ。'
    'method は Anthropic なら adaptive（既定）か budget（adaptive 非対応のモデル）、'
    'Google なら level（Gemini 3以降の既定）か budget。'
    'web_search: プロバイダー組み込みのWeb検索を使うか。structured_output: 構造化出力を使うか。'
    'extra: APIにそのまま渡す追加のパラメーター（Anthropicのみ）。azure_deployment: Azure OpenAIのデプロイ名。'
)


def validate_options(text) -> list:
    """オプションの文字列を検証し、問題の説明のリストを返す（問題がなければ空）。"""
    if text is None or not str(text).strip():
        return []
    try:
        options = json.loads(text)
    except ValueError as exc:
        return [f'JSONとして読めません: {exc}']
    if not isinstance(options, dict):
        return ['JSONのオブジェクト（{...}）で指定してください。']

    errors = []
    for key in BOOLEAN_KEYS:
        if key in options and not isinstance(options[key], bool):
            errors.append(f'{key} は true か false で指定してください。')
    if 'extra' in options and not isinstance(options['extra'], dict):
        errors.append('extra はオブジェクト（{...}）で指定してください。')
    if 'reasoning' in options:
        errors.extend(_validate_reasoning(options['reasoning']))
    return errors


def _validate_reasoning(reasoning) -> list:
    if not isinstance(reasoning, dict):
        return ['reasoning はオブジェクト（{...}）で指定してください。']
    errors = []
    effort_types = reasoning.get('effort_types')
    if not isinstance(effort_types, list) or not effort_types:
        errors.append('reasoning.effort_types に、選べる値のリストを指定してください。')
        effort_types = []
    else:
        unknown = [value for value in effort_types if value not in EFFORTS]
        if unknown:
            errors.append(f'reasoning.effort_types に不明な値があります: {unknown}（使える値: {", ".join(EFFORTS)}）')
    default = reasoning.get('default_effort')
    if default is not None and effort_types and default not in effort_types:
        errors.append(f'reasoning.default_effort（{default}）は effort_types のどれかにしてください。')
    method = reasoning.get('method')
    if method is not None and method not in REASONING_METHODS:
        errors.append(f'reasoning.method は {" / ".join(REASONING_METHODS)} のどれかにしてください。')
    return errors
