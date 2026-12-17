"""ai_app / auto_suggest の回答文の後ろに付いたJSONを切り離す。

モデルによっては、回答のJSONの`answer`の中に（または回答文のすぐ後ろに）
`{"type": "suggest", "options": [...]}` のようなJSONをそのまま書いてしまう。
そのままだと画面にJSONが出て、次の質問候補も表示されないため、
回答文の末尾にあるこの形のJSONを取り除き、追加情報（extra_payload）として扱う。
"""
import json
import re
from typing import Any, Optional, Tuple

_PAYLOAD_KEYS = ('type', 'options')
_DECODER = json.JSONDecoder()
_TRAILING_FENCE = re.compile(r'\s*```\s*$')
_OPENING_FENCE = re.compile(r'```(?:json)?\s*$', re.IGNORECASE)
# ストリーミング途中で、まだ閉じていないJSONの書き出しとみなす形
_PARTIAL_STARTS = ('{"type"', '{"options"')


def _is_payload(obj: Any) -> bool:
    return isinstance(obj, dict) and bool(obj) and set(obj).issubset(_PAYLOAD_KEYS) and 'options' in obj


def _strip_opening_fence(text: str) -> str:
    return _OPENING_FENCE.sub('', text).rstrip()


def split_trailing_payload(answer: Any, partial: bool = False) -> Tuple[Any, Optional[dict]]:
    """回答文の末尾にある`{"type": ..., "options": [...]}`を切り離す。

    戻り値は（JSONを除いた回答文, 切り離したJSON）。末尾にJSONがなければ
    （回答文そのまま, None）を返す。`partial=True`のときは、ストリーミング途中の
    閉じていないJSONの書き出しも回答文から除く（この場合JSONはNoneのまま）。
    """
    if not isinstance(answer, str) or '{' not in answer:
        return answer, None

    body = _TRAILING_FENCE.sub('', answer)
    pos = body.rfind('{')
    while pos != -1:
        try:
            obj, end = _DECODER.raw_decode(body, pos)
        except ValueError:
            obj, end = None, -1
        if end != -1 and not body[end:].strip():
            if _is_payload(obj):
                return _strip_opening_fence(body[:pos]), {'type': obj.get('type'), 'options': obj.get('options')}
            break
        pos = body.rfind('{', 0, pos)

    if partial:
        start = answer.rfind('{')
        tail = re.sub(r'\s', '', answer[start:])
        if '}' not in tail and any(p.startswith(tail) or tail.startswith(p) for p in _PARTIAL_STARTS):
            return _strip_opening_fence(answer[:start]), None

    return answer, None


def merge_payload(payload: Optional[dict], trailing: Optional[dict]) -> Optional[dict]:
    """本来の追加情報に選択肢がなければ、回答文から切り離したJSONで補う。"""
    if trailing is None:
        return payload
    if not payload or not payload.get('options'):
        merged = dict(trailing)
        if payload and payload.get('type') and not merged.get('type'):
            merged['type'] = payload['type']
        return merged
    return payload
