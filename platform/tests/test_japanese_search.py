"""gen2go_platform.japanese_search のテスト。

SQL関数gen2go_ja_bigram()とPython版to_bigram_text()の結果が一致することは、実際の
PostgreSQLで確認している（期待値はそのときのSQLの出力）。
"""

from collections import namedtuple
from unittest.mock import MagicMock

import pytest

from gen2go_platform import japanese_search as js


@pytest.mark.parametrize('text, expected', [
    ('Gen2Goの料金はいくらですか？', 'Gen2Go の料 料金 金は はい いく くら らで です すか ?'),
    ('ナレッジストアに登録します。ＧＰＴ－４ｏとｶﾀｶﾅ', ' ナレ レッ ッジ ジス スト トア アに に登 登録 録し しま ます 。GPT-4o とカ カタ タカ カナ '),
    ('金', ' 金 '),
    ('English only text 123', 'English only text 123'),
    ('', ''),
    ('東京都 世田谷区', ' 東京 京都   世田 田谷 谷区 '),
])
def test_to_bigram_text_matches_sql_function(text, expected):
    assert js.to_bigram_text(text) == expected


def test_vector_table_name():
    assert js.vector_table_name('d96fd546-c467-4560-a1aa-0f65c85661f1') == 'data_d96fd546c4674560a1aa0f65c85661f1'


Row = namedtuple('Row', 'node_id text metadata similarity')


def test_rescale_sparse_similarities_maps_top_rank_to_one():
    rows = [Row('a', '', {}, 0.06), Row('b', '', {}, 0.03), Row('c', '', {}, 0.0)]
    scaled = js.rescale_sparse_similarities(rows)
    assert [round(r.similarity, 3) for r in scaled] == [1.0, 0.75, 0.5]
    assert [r.node_id for r in scaled] == ['a', 'b', 'c']


def test_rescale_sparse_similarities_keeps_empty_or_zero():
    assert js.rescale_sparse_similarities([]) == []
    rows = [Row('a', '', {}, 0.0)]
    assert js.rescale_sparse_similarities(rows) == rows


def _conn_with_expr(expr):
    conn = MagicMock()
    cur = conn.cursor.return_value.__enter__.return_value
    cur.fetchone.return_value = None if expr is None else (expr,)
    return conn, cur


def test_migrate_table_missing_and_unchanged():
    conn, cur = _conn_with_expr(None)
    assert js.migrate_table(conn, 'data_abc123') == js.MISSING
    conn, cur = _conn_with_expr("to_tsvector('japanese'::regconfig, gen2go_ja_bigram(text))")
    assert js.migrate_table(conn, 'data_abc123') == js.UNCHANGED
    assert cur.execute.call_count == 1  # 確認のSELECTだけ


def test_migrate_table_recreates_generated_column():
    conn, cur = _conn_with_expr("to_tsvector('japanese'::regconfig, (text)::text)")
    assert js.migrate_table(conn, 'data_abc123') == js.MIGRATED
    sqls = [call.args[0] for call in cur.execute.call_args_list[1:]]
    assert 'DROP COLUMN text_search_tsv' in sqls[0]
    assert "gen2go_ja_bigram(text)" in sqls[1] and 'GENERATED ALWAYS' in sqls[1]
    assert '"abc123_idx"' in sqls[2] and 'USING gin' in sqls[2]
    conn.commit.assert_called_once()


def test_migrate_table_rejects_unexpected_names():
    with pytest.raises(ValueError):
        js.migrate_table(MagicMock(), 'users; DROP TABLE x')
