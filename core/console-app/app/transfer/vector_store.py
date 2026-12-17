"""ナレッジストアのベクトルを置くDB（gen2go_ks）の読み書き。

テーブルは、core/indexer が使う LlamaIndex の PGVectorStore（hybrid_search=True）が作るものと
同じ形にする。インポートしたテーブルにも、indexer がそのまま文書の追加・削除を行えるようにするため。
"""

import json
import re
from typing import Any, Iterable

from django.conf import settings

from gen2go_platform import japanese_search

VECTOR_DATABASE_NAME = 'gen2go_ks'
_TEXT_SEARCH_CONFIG_PATTERN = re.compile(r'^[a-z_]+$')
_INSERT_PAGE_SIZE = 200


def connect():
    import psycopg2

    db = settings.DATABASES['default']
    return psycopg2.connect(
        dbname=VECTOR_DATABASE_NAME,
        host=db.get('HOST') or None,
        port=db.get('PORT') or None,
        user=db.get('USER'),
        password=db.get('PASSWORD'),
    )


def _check_table_name(table_name: str) -> None:
    if not table_name.startswith('data_') or not table_name[5:].isalnum():
        raise ValueError(f'invalid vector table name: {table_name!r}')


def table_exists(conn: Any, table_name: str) -> bool:
    with conn.cursor() as cur:
        cur.execute('SELECT to_regclass(%s)', (f'public.{table_name}',))
        return cur.fetchone()[0] is not None


def drop_table(conn: Any, table_name: str) -> None:
    _check_table_name(table_name)
    with conn.cursor() as cur:
        cur.execute(f'DROP TABLE IF EXISTS public."{table_name}"')
    conn.commit()


def create_table(conn: Any, table_name: str, dimensions: int, text_search_config: str) -> None:
    """PGVectorStore と同じ列・インデックスのテーブルを作る。

    'japanese' のときは、全文検索用の列を indexer と同じ bigram の生成列にする。
    """
    _check_table_name(table_name)
    if not isinstance(dimensions, int) or dimensions <= 0:
        raise ValueError(f'invalid dimensions: {dimensions!r}')
    if not _TEXT_SEARCH_CONFIG_PATTERN.match(text_search_config or ''):
        raise ValueError(f'invalid text search config: {text_search_config!r}')
    if text_search_config == japanese_search.TEXT_SEARCH_CONFIG:
        japanese_search.ensure_functions(conn)
        tsv = (
            f"to_tsvector('{japanese_search.TEXT_SEARCH_CONFIG}'::regconfig, "
            f'{japanese_search.BIGRAM_FUNCTION}(text))'
        )
    else:
        tsv = f"to_tsvector('{text_search_config}'::regconfig, text)"
    suffix = table_name[5:]
    with conn.cursor() as cur:
        cur.execute('CREATE EXTENSION IF NOT EXISTS vector')
        cur.execute(
            f'CREATE TABLE public."{table_name}" ('
            ' id BIGSERIAL PRIMARY KEY,'
            ' text VARCHAR NOT NULL,'
            ' metadata_ JSON,'
            ' node_id VARCHAR,'
            f' embedding VECTOR({dimensions}),'
            f' text_search_tsv TSVECTOR GENERATED ALWAYS AS ({tsv}) STORED'
            ')'
        )
        cur.execute(f'CREATE INDEX "{suffix}_idx" ON public."{table_name}" USING gin (text_search_tsv)')
        cur.execute(f'CREATE INDEX "{suffix}_idx_1" ON public."{table_name}" ((metadata_ ->> \'ref_doc_id\'))')
    conn.commit()


def vector_literal(values: Iterable[float]) -> str:
    return '[' + ','.join(repr(float(v)) for v in values) + ']'


def insert_rows(conn: Any, table_name: str, rows: list) -> None:
    """rows: [(node_id, text, metadata(dict), embedding(list[float]))]。commit は呼び出し側で行う。"""
    from psycopg2.extras import execute_values

    _check_table_name(table_name)
    values = [
        (node_id, text, json.dumps(metadata, ensure_ascii=False), vector_literal(embedding))
        for node_id, text, metadata, embedding in rows
    ]
    with conn.cursor() as cur:
        execute_values(
            cur,
            f'INSERT INTO public."{table_name}" (node_id, text, metadata_, embedding) VALUES %s',
            values,
            template='(%s, %s, %s::json, %s::vector)',
            page_size=_INSERT_PAGE_SIZE,
        )
