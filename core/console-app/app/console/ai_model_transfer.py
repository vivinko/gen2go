"""AIモデル（ai_models）のエクスポートとインポート。

ファイルの形式（JSON）:

    {
      "format": "gen2go.ai_models",
      "version": 1,
      "models": [
        {"id": 153, "name": "...", "ai_model_type": "LLM", "ai_model_class": "OPENAI",
         "ai_model_name": "...", ..., "created_at": "...", "modified_at": "..."},
        ...
      ]
    }

Djangoの dumpdata の形式（[{"model": "console.aimodel", "pk": 1, "fields": {...}}, ...]）も読める。

idの扱い:
- idは、プロンプトやナレッジストアから参照されるため、取り込むときも保つ。
- 取り込み先に同じidがあれば、モデルクラスとモデル名が一致するときだけ同じモデルとみなす。
  一致しなければ衝突として取り込みを止める（別のモデルにひも付けないため）。
- idのないモデルは、同じモデルクラス・モデル名のモデルがあればそれとみなし、なければ
  新しいidで追加する。
- 各環境で追加するモデルのidは LOCAL_ID_START から振る。これより小さいidは、
  取り込むモデル用に空けておく。
"""

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone as dt_timezone
from pathlib import Path
from typing import Optional

from django.db import connection, transaction
from django.utils import timezone

from console.ai_model_options import validate_options
from console.models import AIModel

FORMAT = 'gen2go.ai_models'
VERSION = 1
LOCAL_ID_START = 200

DATA_FIELDS = (
    'name', 'enabled', 'sort_order', 'ai_model_type', 'ai_model_class', 'ai_model_name',
    'options', 'consumption_credits', 'dimensions', 'support_image', 'support_pdf',
    'consumption_credits_ft', 'input_token_price', 'output_token_price', 'memo', 'model_card_url',
)
TIMESTAMP_FIELDS = ('created_at', 'modified_at')
REQUIRED_FIELDS = ('name', 'ai_model_type', 'ai_model_class', 'ai_model_name')


class TransferError(Exception):
    pass


# ---------------------------------------------------------------------------
# 読み込み
# ---------------------------------------------------------------------------

def load_file(path) -> list:
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise TransferError(f'{path}: 読み込めません: {exc}')
    return parse_document(data)


def parse_document(data) -> list:
    """ファイルの内容から、モデルの辞書のリストを返す。"""
    if isinstance(data, list):
        records = [_from_dumpdata(item) for item in data if item.get('model') == 'console.aimodel']
    elif isinstance(data, dict):
        if data.get('format') != FORMAT:
            raise TransferError(f'形式が違います（format: {data.get("format")!r}、期待する値: {FORMAT!r}）')
        if data.get('version') != VERSION:
            raise TransferError(f'対応していないバージョンです: {data.get("version")!r}')
        records = data.get('models')
        if not isinstance(records, list):
            raise TransferError('models がありません')
    else:
        raise TransferError('形式が違います')
    return [_normalize(record) for record in records]


def _from_dumpdata(item) -> dict:
    record = dict(item.get('fields') or {})
    if item.get('pk') is not None:
        record['id'] = item['pk']
    return record


def _normalize(record) -> dict:
    if not isinstance(record, dict):
        raise TransferError(f'モデルの形式が違います: {record!r}')
    label = record.get('name') or record.get('ai_model_name') or record.get('id')
    unknown = set(record) - set(DATA_FIELDS) - set(TIMESTAMP_FIELDS) - {'id'}
    if unknown:
        raise TransferError(f'{label!r}: 不明な項目があります: {sorted(unknown)}')
    missing = [name for name in REQUIRED_FIELDS if not record.get(name)]
    if missing:
        raise TransferError(f'{label!r}: 必須の項目がありません: {missing}')
    model_id = record.get('id')
    if model_id is not None and (isinstance(model_id, bool) or not isinstance(model_id, int) or model_id <= 0):
        raise TransferError(f'{label!r}: idが正の整数ではありません: {model_id!r}')
    valid_types = {choice for choice, _ in AIModel.MODEL_TYPE_CHOICES}
    if record['ai_model_type'] not in valid_types:
        raise TransferError(f'{label!r}: 不明なモデルタイプです: {record["ai_model_type"]!r}')
    for name in TIMESTAMP_FIELDS:
        if record.get(name) is not None:
            record[name] = _parse_datetime(record[name], label)
    return record


def _parse_datetime(value, label):
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise TransferError(f'{label!r}: 日時の形式が違います: {value!r}')
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, dt_timezone.utc)
    return parsed


def is_known_class(ai_model_class) -> bool:
    return ai_model_class in {choice for choice, _ in AIModel.MODEL_CLASS_CHOICES}


# ---------------------------------------------------------------------------
# 取り込みの計画と適用
# ---------------------------------------------------------------------------

@dataclass
class Change:
    record: dict
    target: Optional[AIModel] = None
    diff: dict = field(default_factory=dict)  # 項目名 -> (取り込み先の値, ファイルの値)


@dataclass
class ImportPlan:
    creates: list = field(default_factory=list)
    updates: list = field(default_factory=list)    # 差分があり、上書きするもの
    differs: list = field(default_factory=list)    # 差分があるが、上書きしないもの
    unchanged: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)  # 文字列
    warnings: list = field(default_factory=list)   # 文字列


def _key(ai_model_class, ai_model_name):
    return (ai_model_class, ai_model_name)


def plan_import(records, update=False) -> ImportPlan:
    """取り込みで何が起きるかを調べる（データベースは変えない）。"""
    plan = ImportPlan()
    existing = {model.id: model for model in AIModel.objects.all()}
    by_key = {}
    for model in existing.values():
        by_key.setdefault(_key(model.ai_model_class, model.ai_model_name), []).append(model)

    seen_ids = set()
    for record in records:
        record = dict(record)
        label = f'{record["name"]} ({record["ai_model_class"]}/{record["ai_model_name"]})'
        model_id = record.get('id')
        if model_id is not None:
            if model_id in seen_ids:
                plan.conflicts.append(f'id {model_id}: ファイルの中で重複しています')
                continue
            seen_ids.add(model_id)

        if not is_known_class(record['ai_model_class']) and record.get('enabled', True):
            record['enabled'] = False
            plan.warnings.append(
                f'id {model_id}: {label}: このバージョンでは使えないモデルクラスのため、無効にして取り込みます'
            )

        for problem in validate_options(record.get('options')):
            plan.warnings.append(f'id {model_id}: {label}: options: {problem}')

        key = _key(record['ai_model_class'], record['ai_model_name'])
        if model_id is None:
            candidates = by_key.get(key, [])
            if len(candidates) > 1:
                plan.conflicts.append(
                    f'{label}: idがなく、同じモデルが複数あるため決められません（id: {[m.id for m in candidates]}）'
                )
                continue
            target = candidates[0] if candidates else None
        else:
            target = existing.get(model_id)
            if target is not None and _key(target.ai_model_class, target.ai_model_name) != key:
                plan.conflicts.append(
                    f'id {model_id}: 取り込み先では別のモデルです'
                    f'（取り込み先: {target.ai_model_class}/{target.ai_model_name}、ファイル: {key[0]}/{key[1]}）'
                )
                continue
            if target is None:
                others = [m.id for m in by_key.get(key, [])]
                if others:
                    plan.warnings.append(
                        f'id {model_id}: {label}: 同じモデルが別のid {others} にもあります。idを保つため別の行として追加します'
                    )

        if target is None:
            plan.creates.append(Change(record=record))
            continue
        diff = {
            name: (getattr(target, name), record[name])
            for name in DATA_FIELDS
            if name in record and getattr(target, name) != record[name]
        }
        change = Change(record=record, target=target, diff=diff)
        if not diff:
            plan.unchanged.append(change)
        elif update:
            plan.updates.append(change)
        else:
            plan.differs.append(change)
    return plan


def apply_plan(plan: ImportPlan) -> None:
    """計画を適用する。衝突があれば何も変えない。"""
    if plan.conflicts:
        raise TransferError('衝突があるため取り込みません:\n' + '\n'.join(plan.conflicts))
    with transaction.atomic():
        for change in plan.creates:
            record = change.record
            values = {name: record[name] for name in DATA_FIELDS if name in record}
            model = AIModel(**values)
            if record.get('id') is not None:
                model.id = record['id']
            model.save(force_insert=True)
            # created_at/modified_at は自動で現在時刻になるため、ファイルの値があれば上書きする
            timestamps = {name: record[name] for name in TIMESTAMP_FIELDS if record.get(name)}
            if timestamps:
                AIModel.objects.filter(pk=model.pk).update(**timestamps)
        for change in plan.updates:
            values = {name: change.record[name] for name in change.diff}
            values['modified_at'] = change.record.get('modified_at') or timezone.now()
            AIModel.objects.filter(pk=change.target.pk).update(**values)
        reset_id_sequence()


def reset_id_sequence() -> None:
    """次に振るidを、既存の最大のidより後、かつ LOCAL_ID_START 以上にする。"""
    if connection.vendor != 'postgresql':
        return
    table = AIModel._meta.db_table
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT setval(pg_get_serial_sequence(%s, 'id'), "
            f"GREATEST(COALESCE(MAX(id), 0), %s), true) FROM {connection.ops.quote_name(table)}",
            [table, LOCAL_ID_START - 1],
        )


# ---------------------------------------------------------------------------
# エクスポート
# ---------------------------------------------------------------------------

def export_document(queryset=None) -> dict:
    if queryset is None:
        queryset = AIModel.objects.all()
    models = []
    for model in queryset.order_by('id'):
        item = {'id': model.id}
        for name in DATA_FIELDS:
            item[name] = getattr(model, name)
        for name in TIMESTAMP_FIELDS:
            value = getattr(model, name)
            item[name] = value.isoformat() if value else None
        models.append(item)
    return {
        'format': FORMAT,
        'version': VERSION,
        'exported_at': timezone.now().isoformat(),
        'models': models,
    }
