"""インポートしたグループの、ログ（生成ログ・会話履歴・日次集計）の取り込み。

GroupImporter.run() と KnowledgeImporter の後に行う。ログの中の参照を、取り込み先の値に書き換える。
- 誰のログか（user_key）: 移行元のユーザーキー（users.json の source_user_key）を、取り込み先の
  ユーザーのキーにする。対象外にしたメンバーや、チャットウィジェットから渡された値は、そのまま残す。
- プロンプト・ナレッジストア・文書の識別子: 振り直したものは新しい識別子にする。
- グループ: 取り込み先のグループにする。
- AIモデル・検索エンジン（生成ログは連番IDで持つ）: group.json の一覧で、クラスとモデル名・名前が
  同じものを探す。見つからなければ空にする。

同じキー（生成ログはプロンプトと日時、日次集計は日付・プロンプト・ユーザー）のものが既にあれば、
既にある方を残す。

生成ログの文字列に含まれるNUL文字（U+0000）は取り除く。PostgreSQLのjsonbには入れられないため。
DynamoDBに保存されていたログ（チャットに添付したPDFの中身など）には含まれることがある。
"""

import json
import logging
from typing import Any, Callable, Iterable, Optional

from django.db import connection
from django.utils import timezone

from accounts.utils import generate_user_hash
from console.models import AIModel, ChatAnalyticsDaily, SearchEngine

from . import format as fmt
from .importer import ImportResult
from .knowledge import rewrite_document_identifier
from .reader import ExportReader

logger = logging.getLogger(__name__)

_BATCH_SIZE = 500
_ANALYTICS_FIELDS = (
    'date', 'msg_count', 'turn_count', 'token_in_sum', 'token_out_sum', 'latency_avg_ms',
    'keywords', 'topics', 'sample_questions',
)


def _strip_nul(value: Any) -> tuple:
    """値の中の文字列（辞書のキーを含む）からNUL文字を取り除く。(新しい値, 取り除いたか) を返す。"""
    if isinstance(value, str):
        return (value.replace('\x00', ''), True) if '\x00' in value else (value, False)
    if isinstance(value, dict):
        changed = False
        cleaned = {}
        for key, item in value.items():
            key, key_changed = _strip_nul(key)
            item, item_changed = _strip_nul(item)
            cleaned[key] = item
            changed = changed or key_changed or item_changed
        return (cleaned, True) if changed else (value, False)
    if isinstance(value, list):
        items = [_strip_nul(item) for item in value]
        if any(changed for _, changed in items):
            return [item for item, _ in items], True
        return value, False
    return value, False


def _batches(items: Iterable, size: int = _BATCH_SIZE) -> Iterable[list]:
    batch = []
    for item in items:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


class LogImporter:
    def __init__(
        self,
        reader: ExportReader,
        result: ImportResult,
        group: Any,
        *,
        progress: Optional[Callable[[str, int], None]] = None,
    ) -> None:
        self.reader = reader
        self.result = result
        self.group = group
        self.progress = progress or (lambda stage, count: None)
        self.user_keys = {
            source_key: generate_user_hash(user) for source_key, user in result.users_by_source_key.items()
        }
        self.prompt_ids = dict(result.prompt_ids)
        self.store_ids = dict(result.store_ids)
        self.document_ids = {old: new for old, new in result.document_ids.items() if old != new}
        self.model_ids = self._map_models(reader.group.get('ai_models') or [])
        self.engine_ids = self._map_engines(reader.group.get('search_engines') or [])

    def run(self) -> None:
        self.result.counts['generation_logs'] = self.import_generation_logs()
        self.result.counts['message_histories'] = self.import_message_histories()
        self.result.counts['chat_analytics_daily'] = self.import_chat_analytics_daily()

    # --- 対応づけ -----------------------------------------------------------------

    @staticmethod
    def _map_models(entries: list) -> dict:
        mapping = {}
        for entry in entries:
            queryset = AIModel.objects.filter(
                ai_model_class=entry.get('ai_model_class'), ai_model_name=entry.get('ai_model_name'),
            )
            if entry.get('ai_model_type'):
                queryset = queryset.filter(ai_model_type=entry['ai_model_type'])
            model = queryset.order_by('-enabled', 'sort_order', 'id').first()
            mapping[entry['id']] = model.pk if model else None
        return mapping

    @staticmethod
    def _map_engines(entries: list) -> dict:
        mapping = {}
        for entry in entries:
            engine = SearchEngine.objects.filter(name=entry.get('name')).order_by('-enabled', 'sort_order', 'id').first()
            mapping[entry['id']] = engine.pk if engine else None
        return mapping

    def _prompt_id(self, value: Any) -> Any:
        if value is None:
            return None
        return self.prompt_ids.get(str(value), str(value))

    def _user_key(self, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        return self.user_keys.get(value, value)

    def _map_id(self, mapping: dict, value: Any) -> Any:
        """連番IDを取り込み先のIDにする。一覧がないZIP（古い形式）では、そのまま残す。"""
        if value is None or not mapping:
            return value
        try:
            return mapping.get(int(value))
        except (TypeError, ValueError):
            return None

    # --- 生成ログ -----------------------------------------------------------------

    def rewrite_generation_log(self, payload: dict) -> Optional[dict]:
        log = dict(payload)
        if not log.get('prompt_identifier') or not log.get('generated_at'):
            return None
        prompt_identifier = self._prompt_id(log['prompt_identifier'])
        log['prompt_identifier'] = prompt_identifier
        log['group_id'] = self.group.pk
        if 'user_key' in log:
            log['user_key'] = self._user_key(log['user_key'])
        if log.get('user_key'):
            log['prompt_user_identifier'] = f'{prompt_identifier}_{log["user_key"]}'
        elif isinstance(log.get('prompt_user_identifier'), str):
            _, _, user_key = log['prompt_user_identifier'].partition('_')
            log['prompt_user_identifier'] = f'{prompt_identifier}_{self._user_key(user_key)}'
        store_identifier = log.get('knowledge_store_identifier')
        if store_identifier:
            log['knowledge_store_identifier'] = self.store_ids.get(str(store_identifier), store_identifier)
        if 'use_model_id' in log:
            log['use_model_id'] = self._map_id(self.model_ids, log['use_model_id'])
        if 'search_engine_id' in log:
            log['search_engine_id'] = self._map_id(self.engine_ids, log['search_engine_id'])
        if isinstance(log.get('context'), list):
            log['context'] = [self._rewrite_context(item) for item in log['context']]
        return log

    def _rewrite_context(self, item: Any) -> Any:
        if not isinstance(item, dict):
            return item
        item = dict(item)
        store_identifier = item.get('knowledge_store_identifier')
        if store_identifier:
            item['knowledge_store_identifier'] = self.store_ids.get(str(store_identifier), store_identifier)
        document_identifier = str(item.get('knowledge_document_identifier') or '')
        if document_identifier in self.document_ids:
            item = rewrite_document_identifier(item, document_identifier, self.document_ids[document_identifier])
        return item

    def import_generation_logs(self) -> int:
        from psycopg2.extras import execute_values

        inserted = 0
        skipped = 0
        cleaned = 0

        def logs():
            nonlocal cleaned
            for payload in self.reader.iter_generation_logs():
                log = self.rewrite_generation_log(payload)
                if log is None:
                    continue
                log, changed = _strip_nul(log)
                cleaned += changed
                yield log

        for batch in _batches(logs()):
            rows = [
                (
                    log['prompt_identifier'], log['generated_at'], log.get('lookup_key'), log['group_id'],
                    log.get('prompt_user_identifier'), json.dumps(log, ensure_ascii=False),
                )
                for log in batch
            ]
            with connection.cursor() as cursor:
                execute_values(
                    cursor.cursor,
                    'INSERT INTO generation_logs '
                    '(prompt_identifier, generated_at, lookup_key, group_id, prompt_user_identifier, payload) VALUES %s '
                    'ON CONFLICT (prompt_identifier, generated_at) DO NOTHING',
                    rows,
                    template='(%s::uuid, %s::timestamptz, %s, %s, %s, %s::jsonb)',
                    page_size=_BATCH_SIZE,
                )
                count = cursor.cursor.rowcount
            inserted += count
            skipped += len(rows) - count
            self.progress('generation_logs', inserted)
        if skipped:
            self.result.actions.append(f'同じプロンプト・日時の生成ログが既にあったため、{skipped} 件は取り込みませんでした。')
        if cleaned:
            self.result.actions.append(
                f'生成ログ {cleaned} 件に、保存できない文字（NUL文字）が含まれていたため、その文字を取り除いて取り込みました。'
            )
        return inserted

    # --- 会話履歴 -----------------------------------------------------------------

    def import_message_histories(self) -> int:
        from psycopg2.extras import execute_values

        sessions = 0
        existing = 0
        for batch in _batches(self.reader.iter_message_histories(), 100):
            records = []
            for record in batch:
                prompt_identifier = self._prompt_id(record.get('prompt_identifier'))
                session_id = record.get('session_id')
                messages = record.get('messages')
                if not prompt_identifier or not isinstance(session_id, str) or not isinstance(messages, list):
                    continue
                records.append((f'{prompt_identifier}::{session_id}', prompt_identifier, session_id, messages, record.get('created_at')))
            with connection.cursor() as cursor:
                cursor.execute(
                    'SELECT DISTINCT composite_key FROM message_histories WHERE composite_key = ANY(%s)',
                    [[r[0] for r in records]],
                )
                found = {row[0] for row in cursor.fetchall()}
                rows = []
                for composite_key, prompt_identifier, session_id, messages, created_at in records:
                    if composite_key in found:
                        existing += 1
                        continue
                    found.add(composite_key)
                    created = fmt.parse_iso(created_at) if isinstance(created_at, str) else None
                    created = created or timezone.now()
                    # 会話履歴の保存側（gen2go_platform.kvstore.chat_message_history）と同じ書き方にする
                    rows += [(composite_key, prompt_identifier, session_id, json.dumps(m), created) for m in messages]
                    sessions += 1
                if rows:
                    execute_values(
                        cursor.cursor,
                        'INSERT INTO message_histories (composite_key, prompt_identifier, session_id, message, created_at) VALUES %s',
                        rows,
                        page_size=_BATCH_SIZE,
                    )
            self.progress('message_histories', sessions)
        if existing:
            self.result.actions.append(f'同じプロンプト・セッションの会話履歴が既にあったため、{existing} 件は取り込みませんでした。')
        return sessions

    # --- 日次集計 -----------------------------------------------------------------

    def import_chat_analytics_daily(self) -> int:
        count = 0

        def rows():
            nonlocal count
            for record in self.reader.iter_chat_analytics_daily():
                if not record.get('date') or not record.get('prompt_identifier'):
                    continue
                row = ChatAnalyticsDaily(
                    group=self.group,
                    prompt_identifier=self._prompt_id(record['prompt_identifier']),
                    user_key=self._user_key(record.get('user_key')),
                )
                for name in _ANALYTICS_FIELDS:
                    if name in record:
                        field = ChatAnalyticsDaily._meta.get_field(name)
                        setattr(row, name, None if record[name] is None else field.to_python(record[name]))
                count += 1
                yield row

        for batch in _batches(rows()):
            ChatAnalyticsDaily.objects.bulk_create(batch, ignore_conflicts=True)
        return count
