"""LiteLLMのモデル一覧（model_prices_and_context_window.json）からAIモデルを作る。

LiteLLM（https://github.com/BerriAI/litellm）が公開しているモデルの価格・対応機能の一覧を読み、
Gen2Goで使えるモデルを AIModel の値（オプションを含む）に変換する。
オプションの形式は console/ai_model_options.py を参照。
"""

import json
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional

DEFAULT_URL = 'https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json'

# LiteLLMのプロバイダー -> (モデルクラス, モデル名の接頭辞)
PROVIDERS = {
    'openai': ('OPENAI', ''),
    'anthropic': ('ANTHROPIC', ''),
    'gemini': ('GOOGLE', 'gemini/'),
    'cohere': ('COHERE', ''),
}
# LiteLLMのmode -> モデルタイプ
MODES = {
    'chat': 'LLM',
    'responses': 'LLM',
    'embedding': 'EMBEDDING',
    'image_generation': 'IMAGE',
}
# Gen2Goが呼び出せる (モデルタイプ, モデルクラス)
SUPPORTED = {
    ('LLM', 'OPENAI'), ('LLM', 'ANTHROPIC'), ('LLM', 'GOOGLE'),
    ('EMBEDDING', 'OPENAI'), ('EMBEDDING', 'COHERE'),
    ('IMAGE', 'OPENAI'), ('IMAGE', 'GOOGLE'),
}
# チャットに使えない特殊な用途のモデル（名前に含まれる文字列）
EXCLUDED_NAME_PARTS = (
    'tts', 'transcribe', 'audio', 'realtime', 'computer-use', 'robotics', 'customtools',
    'search-preview', 'gemma',
)
# モデルクラス -> LiteLLMのキーの接頭辞（登録済みモデルを一覧で探すとき）
CLASS_PREFIXES = {
    'OPENAI': '', 'OPENAI_REASONING': '', 'ANTHROPIC': '', 'GOOGLE': 'gemini/', 'COHERE': '',
}


class CatalogError(Exception):
    pass


@dataclass
class CatalogModel:
    key: str                # LiteLLMのキー（例: gemini/gemini-3-flash-preview）
    ai_model_type: str
    ai_model_class: str
    ai_model_name: str      # APIに渡すモデル名
    entry: dict

    def flag(self, name) -> bool:
        return self.entry.get(name) is True

    @property
    def input_price(self) -> Optional[float]:
        return _per_million(self._cost('input'))

    @property
    def output_price(self) -> Optional[float]:
        return _per_million(self._cost('output'))

    def _cost(self, direction):
        # 画像生成モデルは、画像のトークンの価格を使う（なければ文字のトークンの価格）
        if self.ai_model_type == 'IMAGE':
            value = self.entry.get(f'{direction}_cost_per_image_token')
            if value is not None:
                return value
        return self.entry.get(f'{direction}_cost_per_token')

    @property
    def deprecation_date(self) -> Optional[date]:
        value = self.entry.get('deprecation_date')
        try:
            return date.fromisoformat(value) if value else None
        except (TypeError, ValueError):
            return None

    def is_retired(self, today: date) -> bool:
        deprecation = self.deprecation_date
        return deprecation is not None and deprecation <= today


def _per_million(value) -> Optional[float]:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return round(value * 1_000_000, 6)


# ---------------------------------------------------------------------------
# 読み込み
# ---------------------------------------------------------------------------

def load(url: Optional[str] = None, file: Optional[str] = None) -> dict:
    """一覧を読む。fileがあればファイル、なければURL（既定はGitHub）から。"""
    try:
        if file:
            text = Path(file).read_text(encoding='utf-8')
        else:
            request = urllib.request.Request(url or DEFAULT_URL, headers={'User-Agent': 'gen2go'})
            with urllib.request.urlopen(request, timeout=60) as response:
                text = response.read().decode('utf-8')
        data = json.loads(text)
    except (OSError, ValueError) as exc:
        raise CatalogError(f'LiteLLMの一覧を読めません（{file or url or DEFAULT_URL}）: {exc}')
    if not isinstance(data, dict):
        raise CatalogError('LiteLLMの一覧の形式が違います')
    return data


def catalog_models(data: dict) -> list:
    """一覧のうち、Gen2Goで使えるモデル。"""
    models = []
    for key, entry in data.items():
        model = to_catalog_model(key, entry)
        if model is not None:
            models.append(model)
    return sorted(models, key=lambda m: m.key)


def to_catalog_model(key, entry) -> Optional[CatalogModel]:
    # sample_spec は一覧の項目を説明するための見本
    if not isinstance(entry, dict) or key == 'sample_spec':
        return None
    provider = PROVIDERS.get(entry.get('litellm_provider'))
    ai_model_type = MODES.get(entry.get('mode'))
    if provider is None or ai_model_type is None:
        return None
    ai_model_class, prefix = provider
    if (ai_model_type, ai_model_class) not in SUPPORTED:
        return None
    if prefix:
        if not key.startswith(prefix):
            return None
        name = key[len(prefix):]
    else:
        name = key
    # ファインチューニング・サイズ別の価格などの派生キーは除く
    if not name or '/' in name or ':' in name:
        return None
    if any(part in name for part in EXCLUDED_NAME_PARTS):
        return None
    if ai_model_class == 'GOOGLE' and not name.startswith('gemini-'):
        return None
    # Responses APIだけのモデルは、推論モデル（Responses APIで呼ぶ）のときだけ使える
    if entry.get('mode') == 'responses' and entry.get('supports_reasoning') is not True:
        return None
    if ai_model_type == 'IMAGE':
        if ai_model_class == 'OPENAI' and not name.startswith('gpt-image'):
            return None
        if ai_model_class == 'GOOGLE' and not (name.startswith('gemini-') and 'image' in name):
            return None
    return CatalogModel(key, ai_model_type, ai_model_class, name, entry)


def find(models: list, ai_model_class: str, ai_model_name: str) -> Optional[CatalogModel]:
    """登録済みのモデル（モデルクラスとモデル名）に当たる一覧のモデル。"""
    prefix = CLASS_PREFIXES.get(ai_model_class)
    if prefix is None:
        return None
    key = prefix + ai_model_name
    for model in models:
        if model.key == key:
            return model
    return None


# ---------------------------------------------------------------------------
# AIModelの値への変換
# ---------------------------------------------------------------------------

def build_options(model: CatalogModel) -> dict:
    if model.ai_model_type != 'LLM':
        return {}
    builders = {'OPENAI': _openai_options, 'ANTHROPIC': _anthropic_options, 'GOOGLE': _google_options}
    options = builders[model.ai_model_class](model)
    if model.flag('supports_web_search'):
        options['web_search'] = True
    if model.flag('supports_native_structured_output') or (
        model.ai_model_class != 'ANTHROPIC' and model.flag('supports_response_schema')
    ):
        options['structured_output'] = True
    return options


def _reasoning(effort_types, default, method=None) -> dict:
    reasoning = {'effort_types': effort_types, 'default_effort': default}
    if method:
        reasoning['method'] = method
    return reasoning


def _openai_options(model: CatalogModel) -> dict:
    if not model.flag('supports_reasoning'):
        return {'temperature': True, 'max_tokens': True}
    effort_types = []
    if model.flag('supports_none_reasoning_effort'):
        effort_types.append('none')
    if model.flag('supports_minimal_reasoning_effort'):
        effort_types.append('minimal')
    effort_types += ['low', 'medium', 'high']
    if model.flag('supports_xhigh_reasoning_effort'):
        effort_types.append('xhigh')
    if model.flag('supports_max_reasoning_effort'):
        effort_types.append('max')
    default = 'none' if 'none' in effort_types else ('minimal' if 'minimal' in effort_types else 'low')
    return {'temperature': False, 'max_tokens': True, 'reasoning': _reasoning(effort_types, default)}


def _anthropic_options(model: CatalogModel) -> dict:
    if not model.flag('supports_reasoning'):
        return {'temperature': True, 'max_tokens': True}
    if model.flag('supports_adaptive_thinking'):
        effort_types = ['low', 'medium', 'high']
        if model.flag('supports_xhigh_reasoning_effort'):
            effort_types.append('xhigh')
        if model.flag('supports_max_reasoning_effort'):
            effort_types.append('max')
        # adaptive thinking のモデルはtemperatureを受け付けない
        return {'temperature': False, 'max_tokens': True, 'reasoning': _reasoning(effort_types, 'low')}
    return {
        'temperature': True, 'max_tokens': True,
        'reasoning': _reasoning(['none', 'low', 'medium', 'high'], 'none', method='budget'),
    }


def _is_gemini_3_or_later(name: str) -> bool:
    try:
        return int(name.split('-')[1].split('.')[0]) >= 3
    except (IndexError, ValueError):
        return False


def _google_options(model: CatalogModel) -> dict:
    if not model.flag('supports_reasoning'):
        return {'temperature': True, 'max_tokens': True}
    minimal = model.flag('supports_minimal_reasoning_effort')
    if _is_gemini_3_or_later(model.ai_model_name):
        # thinking_level。Flash系は minimal / medium も選べる
        effort_types = (['minimal', 'low', 'medium', 'high'] if minimal else ['low', 'high'])
        return {
            'temperature': False, 'max_tokens': True,
            'reasoning': _reasoning(effort_types, 'minimal' if minimal else 'low'),
        }
    effort_types = ['low', 'medium', 'high']
    if model.entry.get('supports_none_reasoning_effort') is not False:
        effort_types.insert(0, 'none')
    return {
        'temperature': True, 'max_tokens': True,
        'reasoning': _reasoning(effort_types, effort_types[0]),
    }


def consumption_credits(model: CatalogModel) -> float:
    """SaaS機能の消費クレジットの目安（価格から換算。AIModel.price_ratio と同じ基準）。"""
    if model.ai_model_type == 'EMBEDDING':
        return 0
    total = (model.input_price or 0) + (model.output_price or 0)
    return max(1, round(total / (2.5 + 10.0) * 5.0))


def build_record(model: CatalogModel, name: Optional[str] = None, enabled=True, sort_order=100,
                 today: Optional[date] = None) -> dict:
    """AIModel を作るための値。"""
    options = build_options(model)
    today = today or date.today()
    memo = f'LiteLLMの一覧から追加（{today.isoformat()}）'
    if model.deprecation_date:
        memo += f'。提供終了予定: {model.deprecation_date.isoformat()}'
    return {
        'name': name or model.ai_model_name,
        'enabled': enabled,
        'sort_order': sort_order,
        'ai_model_type': model.ai_model_type,
        'ai_model_class': model.ai_model_class,
        'ai_model_name': model.ai_model_name,
        'options': json.dumps(options, ensure_ascii=False) if options else '',
        'consumption_credits': consumption_credits(model),
        'dimensions': (model.entry.get('output_vector_size') or 0) if model.ai_model_type == 'EMBEDDING' else 0,
        'support_image': model.ai_model_type == 'LLM' and model.flag('supports_vision'),
        'support_pdf': model.ai_model_type == 'LLM' and model.flag('supports_pdf_input'),
        'consumption_credits_ft': None,
        'input_token_price': model.input_price or 0,
        'output_token_price': model.output_price or 0,
        'memo': memo,
        'model_card_url': None,
    }


def capabilities(model: CatalogModel) -> str:
    labels = []
    for flag, label in (('supports_vision', '画像'), ('supports_pdf_input', 'PDF'),
                        ('supports_reasoning', '推論'), ('supports_web_search', 'Web検索')):
        if model.flag(flag):
            labels.append(label)
    if model.ai_model_type == 'EMBEDDING' and model.entry.get('output_vector_size'):
        labels.append(f'{model.entry["output_vector_size"]}次元')
    return ','.join(labels)
