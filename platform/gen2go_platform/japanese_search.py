"""ナレッジストアの日本語全文検索（bigram）。

ナレッジストアはLlamaIndexのPGVectorStoreをハイブリッド検索（hybrid_search=True）で使う。
全文検索側は`to_tsvector('<言語設定>', text)`と`plainto_tsquery('<言語設定>', 質問)`で、
PostgreSQL標準のパーサーは日本語を単語に分けないため、`Gen2Goの料金はいくらですか`が
まるごと1語になり、「料金」で検索しても一致しない。

そこで、日本語の文字が続く部分を2文字ずつ（bigram）に区切ってスペースでつなぐSQL関数
`gen2go_ja_bigram(text)`を用意し、言語設定が'japanese'のナレッジストアでは
- 全文検索用の列: to_tsvector('japanese', gen2go_ja_bigram(text))（生成列）
- 検索語:         plainto_tsquery('japanese', gen2go_ja_bigram(質問))
とする。LlamaIndexは検索語の各語をORでつなぎ、ts_rankで並べるため、一致した2文字の
数が多いほど上位になる（pg_bigmと同じ考え方を、標準の全文検索の仕組みの上で行う）。

このモジュールはDB-APIの接続（psycopg2等）だけに依存する。core/indexerがテーブルの
作成時・起動時に、core/apiが検索前に使う。
"""

from __future__ import annotations

from typing import Any

TEXT_SEARCH_CONFIG = 'japanese'
BIGRAM_FUNCTION = 'gen2go_ja_bigram'

# 日本語の文字（ひらがな・カタカナ・長音・漢字・々〆）が続く部分を2文字ずつに区切る。
# それ以外の文字（英数字・記号・空白）はそのまま残す（英単語や数字は1語のまま）。
# 1文字だけの日本語の部分は、その1文字を残す。NFKC正規化で全角英数字・半角カナを揃える。
# 生成列で使うため IMMUTABLE。文字の判定は、1文字ずつの正規表現より速い文字コードの比較で行う。
BIGRAM_FUNCTION_SQL = r"""
CREATE OR REPLACE FUNCTION gen2go_ja_bigram(input text) RETURNS text
LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $func$
DECLARE
    s text := normalize(input, NFKC);
    n int := char_length(s);
    result text := '';
    run text := '';
    run_len int := 0;
    ch text;
    cp int;
    i int;
    j int;
BEGIN
    FOR i IN 1..n + 1 LOOP
        IF i <= n THEN
            ch := substr(s, i, 1);
            cp := ascii(ch);
        ELSE
            ch := '';
            cp := 0;
        END IF;
        IF cp BETWEEN 12353 AND 12438        -- ぁ-ゖ
           OR cp BETWEEN 12449 AND 12538     -- ァ-ヺ
           OR cp = 12540                     -- ー
           OR cp BETWEEN 19968 AND 40959     -- CJK統合漢字
           OR cp BETWEEN 13312 AND 19903     -- CJK統合漢字拡張A
           OR cp IN (12293, 12294)           -- 々 〆
        THEN
            run := run || ch;
            run_len := run_len + 1;
        ELSE
            IF run_len = 1 THEN
                result := result || ' ' || run || ' ';
            ELSIF run_len > 1 THEN
                result := result || ' ';
                FOR j IN 1..run_len - 1 LOOP
                    result := result || substr(run, j, 2) || ' ';
                END LOOP;
            END IF;
            run := '';
            run_len := 0;
            result := result || ch;
        END IF;
    END LOOP;
    RETURN result;
END
$func$;
"""

ENSURE_TEXT_SEARCH_CONFIG_SQL = """
DO $do$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_ts_config WHERE cfgname = 'japanese') THEN
        CREATE TEXT SEARCH CONFIGURATION japanese (COPY = simple);
    END IF;
END
$do$;
"""

_TSV_COLUMN = 'text_search_tsv'


def _is_japanese_char(cp: int) -> bool:
    return (
        12353 <= cp <= 12438      # ぁ-ゖ
        or 12449 <= cp <= 12538   # ァ-ヺ
        or cp == 12540            # ー
        or 19968 <= cp <= 40959   # CJK統合漢字
        or 13312 <= cp <= 19903   # CJK統合漢字拡張A
        or cp in (12293, 12294)   # 々 〆
    )


def to_bigram_text(text: str) -> str:
    """gen2go_ja_bigram()（SQL）と同じ区切り方をPythonで行う。検索語の変換に使う。

    SQLの関数と結果を揃えること（tests/test_japanese_search.pyで同じ入力を確認している）。
    """
    import unicodedata

    s = unicodedata.normalize('NFKC', text or '')
    out = []
    run = []

    def flush():
        if len(run) == 1:
            out.append(' ' + run[0] + ' ')
        elif len(run) > 1:
            out.append(' ' + ''.join(run[i] + run[i + 1] + ' ' for i in range(len(run) - 1)))
        run.clear()

    for ch in s:
        if _is_japanese_char(ord(ch)):
            run.append(ch)
        else:
            flush()
            out.append(ch)
    flush()
    return ''.join(out)


def rescale_sparse_similarities(rows: list, floor: float = 0.5) -> list:
    """全文検索の結果（ts_rankの値）を、floor〜1.0の範囲に換算する。

    LlamaIndexのPGVectorStoreはハイブリッド検索で「ベクトル検索の結果＋全文検索の結果」を
    単純につなげ、全文検索の点数にはts_rank（0.0x程度）をそのまま使う。core/apiのRAG検索は
    SimilarityPostprocessor（既定0.5）で類似度の低い結果を除外するため、そのままでは全文検索
    だけで見つかった文書がすべて捨てられる。最高のrankを1.0として floor + (1-floor)×比率 に
    換算する。`rows`はsimilarity属性を持つNamedTuple（DBEmbeddingRow）のリスト。
    """
    if not rows:
        return rows
    max_rank = max((row.similarity or 0.0) for row in rows)
    if max_rank <= 0:
        return rows
    return [row._replace(similarity=floor + (1.0 - floor) * ((row.similarity or 0.0) / max_rank)) for row in rows]


def ensure_functions(conn: Any) -> None:
    """ベクトルストア用DBに'japanese'の全文検索設定とgen2go_ja_bigram()を用意する（冪等）。

    `conn`はDB-APIの接続（autocommitでなくてもよい。最後にcommitする）。
    """
    with conn.cursor() as cur:
        cur.execute(ENSURE_TEXT_SEARCH_CONFIG_SQL)
        cur.execute(BIGRAM_FUNCTION_SQL)
    conn.commit()


def vector_table_name(store_identifier: Any) -> str:
    """ナレッジストアの識別子から、PGVectorStoreが作るテーブル名（data_<32桁>）を返す。"""
    return 'data_' + str(store_identifier).replace('-', '')


MIGRATED = 'migrated'
UNCHANGED = 'unchanged'  # すでにbigramの生成列になっている
MISSING = 'missing'      # テーブル（または全文検索用の列）がまだない


def migrate_table(conn: Any, table_name: str) -> str:
    """ベクトルストアのテーブルの全文検索用の列を、bigramを通す生成列に作り直す。

    戻り値は MIGRATED / UNCHANGED / MISSING。PostgreSQLが既存の行の値を計算し直すため、
    文書の取り込み直しは不要。
    """
    if not table_name.startswith('data_') or not table_name[5:].isalnum():
        raise ValueError(f'invalid vector table name: {table_name!r}')
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT pg_get_expr(d.adbin, d.adrelid)
              FROM pg_attrdef d
              JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum
             WHERE d.adrelid = to_regclass(%s) AND a.attname = %s
            """,
            (f'public.{table_name}', _TSV_COLUMN),
        )
        row = cur.fetchone()
        if row is None:
            conn.rollback()
            return MISSING
        if BIGRAM_FUNCTION in (row[0] or ''):
            conn.rollback()
            return UNCHANGED
        index_name = f'{table_name[5:]}_idx'  # PGVectorStoreが作るGINインデックスと同じ名前
        cur.execute(f'ALTER TABLE public."{table_name}" DROP COLUMN {_TSV_COLUMN} CASCADE')
        cur.execute(
            f'ALTER TABLE public."{table_name}" ADD COLUMN {_TSV_COLUMN} tsvector '
            f"GENERATED ALWAYS AS (to_tsvector('{TEXT_SEARCH_CONFIG}'::regconfig, {BIGRAM_FUNCTION}(text))) STORED"
        )
        cur.execute(f'CREATE INDEX IF NOT EXISTS "{index_name}" ON public."{table_name}" USING gin ({_TSV_COLUMN})')
    conn.commit()
    return MIGRATED
