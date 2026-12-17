"""このアプリ（PostgreSQL・S3互換ストレージ）からのグループの読み出し。

exporter.export_group() に渡す読み出し元。共通部分は django_base.py にあり、ここでは
このアプリでの置き場所（ストレージ・ベクトル用DB・ログのテーブル）を受け持つ。
ログは、サーバー側カーソルで少しずつ読む（全体をメモリに載せない）。
"""

from typing import Any, Iterator

from django.db import connection

from core.storage_config import get_indexer_s3_bucket_name, get_s3_client

from .. import vector_store
from .django_base import DjangoModelSource, _as_dict

_FETCH_SIZE = 500


class OssSource(DjangoModelSource):
    def storage(self) -> tuple:
        return get_s3_client(), get_indexer_s3_bucket_name()

    def vector_connection(self) -> Any:
        return vector_store.connect()

    # --- ログ -----------------------------------------------------------------

    def generation_logs(self, since: Any) -> Iterator[dict]:
        sql = (
            'SELECT payload FROM generation_logs '
            'WHERE (group_id = %s OR prompt_identifier = ANY(%s::uuid[]))'
        )
        params: list = [self.group_obj.pk, self.prompt_identifiers()]
        if since is not None:
            sql += ' AND generated_at >= %s'
            params.append(since)
        sql += ' ORDER BY generated_at, prompt_identifier'
        for (payload,) in _stream(sql, params):
            yield _as_dict(payload)

    def message_histories(self) -> Iterator[dict]:
        sql = (
            'SELECT prompt_identifier, session_id, message, created_at FROM message_histories '
            'WHERE prompt_identifier = ANY(%s) ORDER BY prompt_identifier, session_id, id'
        )
        current = None
        for prompt_identifier, session_id, message, created_at in _stream(sql, [self.prompt_identifiers()]):
            if current is None or (current['prompt_identifier'], current['session_id']) != (prompt_identifier, session_id):
                if current is not None:
                    yield current
                current = {
                    'prompt_identifier': prompt_identifier,
                    'session_id': session_id,
                    'created_at': created_at,
                    'messages': [],
                }
            current['messages'].append(_as_dict(message))
        if current is not None:
            yield current


def _stream(sql: str, params: list) -> Iterator[tuple]:
    """サーバー側カーソルで、結果を少しずつ読む。"""
    with connection.chunked_cursor() as cursor:
        cursor.execute(sql, params)
        while True:
            rows = cursor.fetchmany(_FETCH_SIZE)
            if not rows:
                break
            yield from rows
