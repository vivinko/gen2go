"""ナレッジストアのベクトルストア（LlamaIndexのPGVectorStoreの拡張）。

言語設定が'japanese'のナレッジストアでは、全文検索を日本語bigramで行う
（gen2go_platform.japanese_search）。core/indexerが全文検索用の列を
to_tsvector('japanese', gen2go_ja_bigram(text))の生成列にしているので、検索語も同じ
区切り方にしてから渡し、全文検索の点数をSimilarityPostprocessorを通る範囲に換算する。
'english'等のナレッジストアは、LlamaIndexの既定の動作のまま。
"""

from __future__ import annotations

from typing import Any, List, Optional

from llama_index.vector_stores.postgres import PGVectorStore

from gen2go_platform import japanese_search


class Gen2GoPGVectorStore(PGVectorStore):
    def _is_japanese(self) -> bool:
        return self.text_search_config == japanese_search.TEXT_SEARCH_CONFIG

    def _sparse_query_with_rank(
        self,
        query_str: Optional[str] = None,
        limit: int = 10,
        metadata_filters: Any = None,
    ) -> List[Any]:
        if not self._is_japanese() or query_str is None:
            return super()._sparse_query_with_rank(query_str, limit, metadata_filters)
        rows = super()._sparse_query_with_rank(japanese_search.to_bigram_text(query_str), limit, metadata_filters)
        return japanese_search.rescale_sparse_similarities(rows)

    async def _async_sparse_query_with_rank(
        self,
        query_str: Optional[str] = None,
        limit: int = 10,
        metadata_filters: Any = None,
    ) -> List[Any]:
        if not self._is_japanese() or query_str is None:
            return await super()._async_sparse_query_with_rank(query_str, limit, metadata_filters)
        rows = await super()._async_sparse_query_with_rank(japanese_search.to_bigram_text(query_str), limit, metadata_filters)
        return japanese_search.rescale_sparse_similarities(rows)
