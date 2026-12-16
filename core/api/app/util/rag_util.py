from fastapi import HTTPException, Depends
import os
import tempfile
import re
import json
from langchain_core.documents.base import Document
from langchain_community.document_loaders import WebBaseLoader
from langchain_core.messages import BaseMessage, HumanMessage
from langchain_openai import OpenAIEmbeddings as langchain_OpenAIEmbeddings
from langchain_openai import ChatOpenAI
from langchain_community.vectorstores import FAISS
from llama_index.core import Settings as llama_index_settings, VectorStoreIndex, get_response_synthesizer
from llama_index.core.retrievers import VectorIndexRetriever
from llama_index.core.query_engine import RetrieverQueryEngine
from llama_index.core.postprocessor import SimilarityPostprocessor, LLMRerank
from llama_index.core.vector_stores import MetadataFilters, ExactMatchFilter, FilterCondition
from llama_index.core.vector_stores.types import VectorStoreQueryMode
from llama_index.vector_stores.postgres import PGVectorStore
from util.vector_store import Gen2GoPGVectorStore
from llama_index.llms.openai import OpenAI as llama_index_OpenAI
from llama_index.embeddings.openai import OpenAIEmbedding as llama_index_OpenAIEmbedding
from llama_index.embeddings.cohere import CohereEmbedding as llama_index_CohereEmbedding
import openai
from typing import List, Tuple, Optional, Set
import numpy as np
from datetime import datetime as dt, timezone
from database import KnowledgeStore, KnowledgeDocument
from config import settings
from util.log_util import LogUtil
from gen2go_platform.object_storage import get_s3_client


def _helper_llm_kwargs() -> dict:
    """RAG検索の補助に使うLLMの引数（モデル・推論の強さ・temperature）。"""
    kwargs = {'model': settings.RAG_HELPER_MODEL.strip()}
    reasoning_effort = settings.RAG_HELPER_REASONING_EFFORT.strip()
    if reasoning_effort:
        kwargs['reasoning_effort'] = reasoning_effort
    temperature = settings.RAG_HELPER_TEMPERATURE.strip()
    if temperature:
        kwargs['temperature'] = float(temperature)
    return kwargs


class RagUtil(object):
    def __init__(self, log_util: LogUtil = Depends(LogUtil)):
        self.log_util = log_util
        self.logger = self.log_util.get_logger()

    def get_vector(self, store: KnowledgeStore):
        with tempfile.TemporaryDirectory() as tempdir:
            store_path = os.path.join(tempdir, str(store.identifier))
            os.makedirs(store_path, exist_ok=True)

            s3 = get_s3_client(settings)
            faiss_object_name = os.path.join(str(store.identifier), 'index.faiss')
            faiss_filepath = os.path.join(store_path, 'index.faiss')
            self.logger.debug('faiss_object_name: %s %s' % (faiss_object_name, faiss_filepath))
            pkl_object_name = os.path.join(str(store.identifier), 'index.pkl')
            pkl_filepath = os.path.join(store_path, 'index.pkl')
            self.logger.debug('pkl_object_name: %s %s' % (pkl_object_name, pkl_filepath))
            self.logger.debug('s3_bucket_name: %s' % settings.S3_BUCKET_NAME)
            s3.download_file(settings.S3_BUCKET_NAME, faiss_object_name, faiss_filepath)
            s3.download_file(settings.S3_BUCKET_NAME, pkl_object_name, pkl_filepath)

            embedding_model = store.ai_models
            if embedding_model.ai_model_class == 'OPENAI':
                embeddings = langchain_OpenAIEmbeddings(openai_api_key=settings.OPENAI_API_KEY, model=embedding_model.ai_model_name)
            else:
                raise HTTPException(status_code=400, detail='Embeddings not support')

            vector = FAISS.load_local(store_path, embeddings)

            return vector

    def get_query_engine(
        self,
        store: KnowledgeStore,
        use_hybrid_search: bool = True,
        top_k: int = 5,
        reranker_top_n: int = 0,
        alpha: Optional[float] = None,
        sparse_top_k: Optional[int] = None,
        similarity_cutoff: Optional[float] = 0.5,
        metadata_filter_mode: str = 'none',
        raw_query: Optional[str] = None,
        use_rag_tool: bool = False,
    ) -> RetrieverQueryEngine:
        # 'japanese'のナレッジストアは日本語bigramの全文検索（util/vector_store.py）
        vector_store = Gen2GoPGVectorStore.from_params(
            database='gen2go_ks',
            host=settings.PG_HOST,
            port=settings.PG_PORT,
            user=settings.PG_USER,
            password=settings.PG_PASSWORD,
            table_name=str(store.identifier).replace('-', ''),
            embed_dim=store.ai_models.dimensions,
            hybrid_search=True,
            text_search_config=store.text_search_config,
            cache_ok=True,
            debug=True,
        )

        embedding_model = store.ai_models
        if embedding_model.ai_model_class == 'OPENAI':
            openai.api_key = settings.OPENAI_API_KEY
            embeddings = llama_index_OpenAIEmbedding(api_key=settings.OPENAI_API_KEY, model=embedding_model.ai_model_name)
            llama_index_settings.embed_model = embeddings
        elif embedding_model.ai_model_class == 'COHERE':
            embeddings = llama_index_CohereEmbedding(api_key=settings.COHERE_API_KEY, model=embedding_model.ai_model_name)
            llama_index_settings.embed_model = embeddings
        else:
            raise HTTPException(status_code=400, detail='Embeddings not support')
        
        # llama_index_settings.llm = None
        llama_index_settings.llm = llama_index_OpenAI(api_key=settings.OPENAI_API_KEY, **_helper_llm_kwargs())

        index = VectorStoreIndex.from_vector_store(vector_store)
        if index is None:
            raise HTTPException(status_code=400, detail='Vector store not found')

        '''
        query_engine = index.as_query_engine(
            vector_store_query_mode='hybrid',
            sparse_top_k=2,
        )
        '''

        node_postprocessors = []

        vector_store_query_mode = VectorStoreQueryMode.DEFAULT
        vector_store_query_kwargs = {}
        response_synthesizer = get_response_synthesizer()
        if use_hybrid_search:
            vector_store_query_mode = VectorStoreQueryMode.HYBRID
            if similarity_cutoff is not None:
                node_postprocessors.append(SimilarityPostprocessor(similarity_cutoff=similarity_cutoff))
            # HYBRID parameters (alpha: dense/sparse mix, sparse_top_k: BM25 candidates)
            if alpha is not None:
                vector_store_query_kwargs['alpha'] = alpha
            if sparse_top_k is not None:
                vector_store_query_kwargs['sparse_top_k'] = sparse_top_k
        if reranker_top_n > 0:
            node_postprocessors.append(LLMRerank(top_n=reranker_top_n))

        metadata_filters: Optional[MetadataFilters] = None
        if metadata_filter_mode is not None and metadata_filter_mode.lower() != 'none':
            csv_header = None
            if metadata_filter_mode.lower() == 'all':
                # csv_header は store 内の CSV ドキュメントから自動収集
                csv_header = self._collect_csv_header(store)
            metadata_filters = self._build_metadata_filters(
                raw_query or '',
                use_rag_tool=use_rag_tool,
                csv_header=csv_header,
            )
        self.logger.debug('metadata_filters: %s, metadata_filter_mode: %s' % (metadata_filters, metadata_filter_mode))
        retriever = VectorIndexRetriever(
            index=index,
            vector_store_query_mode=vector_store_query_mode,
            similarity_top_k=top_k,
            vector_store_query_kwargs=vector_store_query_kwargs if len(vector_store_query_kwargs) > 0 else None,
            filters=metadata_filters,
        )
        query_engine = RetrieverQueryEngine(
            retriever=retriever,
            response_synthesizer=response_synthesizer,
            node_postprocessors=node_postprocessors,
        )

        return query_engine

    def build_context_template(self, template, params, query_prompt, history_messages: List[BaseMessage] = None, retriever=None, search=None, query_engine=None, context_docs: list = [], rag_params: Optional[dict] = None):
        context = []

        # history_messagesを使用する場合はヒューマンメッセージのみを使用し、最後に今回のquery_promptを追加する
        # TODO: Anthropicはsystem_messageの扱いが特殊なので、それが入ってしまう（o1でもそうかも）
        retrieve_phrase = query_prompt
        if history_messages:
            # history window (limit to latest N human messages)
            history_window = None
            if rag_params and isinstance(rag_params.get('history_window'), int):
                history_window = max(1, rag_params.get('history_window'))

            retrive_phrases = []
            for msg in history_messages:
                try:
                    self.logger.debug('msg.content: %s (%s)' % (msg.content, type(msg)))
                except Exception:
                    pass
                if type(msg) is HumanMessage:
                    retrive_phrases.append(msg.content)
            if history_window is not None and len(retrive_phrases) > history_window:
                retrive_phrases = retrive_phrases[-history_window:]
            retrive_phrases.append(query_prompt)

            if rag_params and rag_params.get('condense_query'):
                try:
                    retrieve_phrase = self._condense_query(retrive_phrases)
                except Exception as e:
                    self.logger.warning(f'Query condensation failed, fallback to join: {e}')
                    retrieve_phrase = ' '.join(retrive_phrases)
            else:
                retrieve_phrase = ' '.join(retrive_phrases)
        self.logger.debug('retrieve_phrase: %s' % retrieve_phrase)

        query_start_time = dt.now(timezone.utc)
        (key, message, current_context_docs) = self.invoke(retrieve_phrase, retriever=retriever, search=search, query_engine=query_engine)
        self.logger.debug('query start to query end time (%f)' % (dt.now(timezone.utc) - query_start_time).total_seconds())

        for i in range(0, len(current_context_docs)):
            context.append(current_context_docs[i].page_content)
            current_context_docs[i].metadata['type'] = key

        self.logger.debug('context: %s' % context)

        if len(context) > 0:
            params[key] = '\n\n'.join(context)
            template.append(('system', '%s\n\n"""\n{%s}\n"""' % (message, key,)))

        context_docs.extend(current_context_docs)
        self.logger.debug('return template %s' % template)
        return (template, params, context_docs)

    def invoke(self, retrive_phrase, retriever=None, search=None, query_engine=None) -> Tuple[str, str, list]:
        message = '回答には下記の情報を使用してください。'
        current_context_docs = []

        if retriever:
            key = 'context'
            current_context_docs = retriever.invoke(retrive_phrase)
        elif search:
            key = 'search'
            # Multi-query expansion to improve recall
            queries = [retrive_phrase]
            try:
                queries = self._expand_queries(retrive_phrase, n=3)
            except Exception as e:
                self.logger.warning(f'Query expansion failed, fallback to single query: {e}')
                queries = [retrive_phrase]

            # Fetch results across expanded queries
            results = []
            for q in queries:
                try:
                    res = search.results(q, 6)
                    if res:
                        results.extend(res)
                except Exception as e:
                    self.logger.warning(f'Google CSE query failed: {e}')
            '''
            if results:
                try:
                    urls = []
                    for result in results:
                        urls.append(result['link'])
                    current_context_docs = WebBaseLoader(urls).load()
                except Exception as e:
                    logger.debug(e)
            '''
            if results:
                message = '回答する際は下記の情報を参考にしてください。Webページのメニューやフッターなどの共通部分の内容と思われる情報と思われる情報は使用しないでください。'
                # 1) normalize + dedup by URL host+path
                seen = set()
                urls = []
                meta_map = {}
                for r in results:
                    url = r.get('link')
                    title = r.get('title')
                    if not url:
                        continue
                    key_url = url.split('#')[0]
                    if key_url in seen:
                        continue
                    seen.add(key_url)
                    urls.append(key_url)
                    meta_map[key_url] = {'title': title}

                # 2) try to fetch full page content for top few results
                fetched_docs = []
                try:
                    top_urls = urls[:3]
                    if len(top_urls) > 0:
                        loader = WebBaseLoader(top_urls)
                        fetched_docs = loader.load()
                        # enrich metadata with title
                        for d in fetched_docs:
                            src = d.metadata.get('source') or d.metadata.get('url')
                            if src in meta_map:
                                d.metadata['title'] = meta_map[src].get('title')
                except Exception as e:
                    self.logger.warning(f'Web fetch failed, fallback to snippets: {e}')

                if fetched_docs:
                    current_context_docs.extend(fetched_docs)
                else:
                    # 3) fallback to snippets if fetching fails
                    for r in results:
                        snippet = r.get('snippet')
                        url = r.get('link')
                        title = r.get('title')
                        if snippet and url:
                            doc = Document(snippet)
                            doc.metadata['source'] = url
                            if title:
                                doc.metadata['title'] = title
                            current_context_docs.append(doc)

                # 4) Embedding-based rerank to pick most relevant passages
                try:
                    current_context_docs = self._rerank_docs_by_embedding(current_context_docs, retrive_phrase, top_n=3)
                except Exception as e:
                    self.logger.warning(f'Embedding rerank failed, continue without rerank: {e}')

                # 5) Optional LLM rerank (refine top-k further)
                try:
                    current_context_docs = self._llm_rerank_docs(current_context_docs, retrive_phrase, top_n=3)
                except Exception as e:
                    self.logger.warning(f'LLM rerank failed, continue without it: {e}')
        elif query_engine:
            key = 'query_result'
            result = query_engine.query(retrive_phrase)
            for node in result.source_nodes:
                doc = Document(node.text)
                # floatのまま入れる（応答のjson.dumpsと生成ログのJSONBの両方で扱えるように）
                doc.metadata['score'] = float(node.score) if node.score is not None else None
                for meta_key in node.metadata.keys():
                    doc.metadata[meta_key] = node.metadata.get(meta_key)
                current_context_docs.append(doc)

        return (key, message, current_context_docs)

    def _condense_query(self, history_and_query: List[str]) -> str:
        """
        Generate a concise retrieval query from conversation history + current query.
        Returns a single short Japanese query string.
        """
        llm = ChatOpenAI(api_key=settings.OPENAI_API_KEY, **_helper_llm_kwargs())
        joined = "\n".join([f"- {x}" for x in history_and_query if x])
        prompt = (
            "以下はこれまでのユーザーの発話と現在の質問です。検索に最適な形に要約し、"
            "具体的な名詞や重要語を残しつつ、冗長な表現を取り除いた短い1文の日本語クエリを出力してください。"
            "前置きや説明は不要で、クエリのみを返してください。\n\n" + joined
        )
        res = llm.invoke([
            {"role": "system", "content": "あなたは検索クエリ圧縮アシスタントです。出力は1文のクエリのみ。"},
            {"role": "user", "content": prompt},
        ])
        text = res.content if hasattr(res, 'content') else str(res)
        return text.strip()

    def _rerank_docs_by_embedding(self, docs: List[Document], query: str, top_n: int = 3) -> List[Document]:
        if not docs:
            return docs
        # Limit text length to avoid token bloat
        texts = []
        for d in docs:
            try:
                content = d.page_content if hasattr(d, 'page_content') else d.page_content
            except Exception:
                content = ''
            texts.append((content[:2000] if content else ''))
        # Compute embeddings
        emb = langchain_OpenAIEmbeddings(openai_api_key=settings.OPENAI_API_KEY, model='text-embedding-3-small')
        qv = np.array(emb.embed_query(query), dtype=float)
        dvs = np.array(emb.embed_documents(texts), dtype=float)
        # Cosine similarity
        qn = np.linalg.norm(qv) + 1e-8
        dns = np.linalg.norm(dvs, axis=1) + 1e-8
        sims = np.dot(dvs, qv) / (dns * qn)
        order = np.argsort(-sims)
        top_idx = order[:max(1, top_n)]
        reranked = [docs[i] for i in top_idx]
        # Preserve original relative order for ties by stable sort on index
        return reranked

    def _expand_queries(self, query: str, n: int = 3) -> List[str]:
        """Use a small LLM to propose alternative search queries.
        Returns a list including the original query first.
        """
        llm = ChatOpenAI(api_key=settings.OPENAI_API_KEY, **_helper_llm_kwargs())
        prompt = (
            "あなたは検索クエリの拡張器です。与えられた日本語の質問に対して、異なる表現や同義語、地名の表記ゆれ、具体化/一般化を用いた検索クエリを"
            f"{n}件、箇条書きで短く出力してください。前置きや説明は不要です。\n\n質問: {query}"
        )
        msgs = [
            ("system", "あなたは有能な検索クエリ生成アシスタントです。余計な説明は書かないでください。"),
            ("user", prompt),
        ]
        res = llm.invoke([{"role": r, "content": c} for (r, c) in msgs])
        text = res.content if hasattr(res, 'content') else str(res)
        lines = [l.strip('- ').strip() for l in text.splitlines() if l.strip()]
        alts = [l for l in lines if len(l) > 0][:n]
        uniq = []
        seen = set()
        for q in [query] + alts:
            if q not in seen:
                uniq.append(q)
                seen.add(q)
        return uniq

    def _llm_rerank_docs(self, docs: List[Document], query: str, top_n: int = 3) -> List[Document]:
        if not docs:
            return docs
        llm = ChatOpenAI(api_key=settings.OPENAI_API_KEY, **_helper_llm_kwargs())
        # Prepare compact list
        items = []
        for i, d in enumerate(docs):
            content = d.page_content if hasattr(d, 'page_content') else ''
            content = (content or '')[:800]
            title = d.metadata.get('title') if hasattr(d, 'metadata') else None
            src = d.metadata.get('source') if hasattr(d, 'metadata') else None
            items.append(f"[{i}] {title or ''}\n{content}\nURL: {src or ''}")
        prompt = (
            "以下の候補テキストのうち、質問に最も関連するものを上位から厳選してインデックス番号で返してください。"
            "フォーマットは'idx1,idx2,idx3'のみ。説明文は不要。"
            f"\n質問: {query}\n候補:\n" + "\n\n".join(items)
        )
        res = llm.invoke([
            {"role": "system", "content": "あなたは検索結果の再ランキング器です。出力は番号のみ。"},
            {"role": "user", "content": prompt},
        ])
        text = res.content if hasattr(res, 'content') else str(res)
        # Parse indices like: 3,1,0
        picks = []
        for tok in text.replace('\n', ',').split(','):
            tok = tok.strip()
            if tok.isdigit():
                i = int(tok)
                if 0 <= i < len(docs):
                    picks.append(i)
        if not picks:
            return docs[:top_n]
        # keep unique order and cut to top_n
        keep = []
        seen = set()
        for i in picks:
            if i not in seen:
                keep.append(i)
                seen.add(i)
            if len(keep) >= max(1, top_n):
                break
        return [docs[i] for i in keep]

    def _build_metadata_filters(
        self,
        query: str,
        use_rag_tool: bool = False,
        csv_header: Optional[List[str]] = None,
    ) -> Optional[MetadataFilters]:
        """
        ユーザークエリからメタデータフィルタを推定する。
        csv_header を渡せばヘッダ名から row_data.<header> を組み立てる。
        """
        filters: List[ExactMatchFilter] = []
        header_keys: List[str] = []
        if csv_header:
            for h in csv_header:
                header_keys.append(f'row_data.{h}')
                header_keys.append(f'row_data__{h}')

        # LLMでフィルタを組み立てるオプション
        self.logger.debug(f'use_rag_tool: {use_rag_tool}, query: {query}, header_keys: {header_keys}')
        if use_rag_tool and query:
            try:
                llm_filters = self._build_filters_with_llm(query, header_keys)
                if llm_filters:
                    filters.extend(llm_filters)
            except Exception as e:
                self.logger.warning(f'LLM metadata filter build failed, fallback to regex: {e}')

        m = re.search(r'ID[：:はが\s]*([0-9]{3,})', query)
        if m:
            id_val = m.group(1)
            # PGVectorではmetadata JSONをそのまま検索するので、想定されるキーのバリエーションをOR条件で登録
            filters.extend([
                ExactMatchFilter(key='id_value', value=id_val),
                ExactMatchFilter(key='row_data.ID', value=id_val),
                ExactMatchFilter(key='row_data__ID', value=id_val),
            ])

        # ファイル名（ナレッジ名）
        m = re.search(r'(?:ファイル名|ナレッジ名)[：:はが\s]*([\w-]+\.csv)', query, flags=re.IGNORECASE)
        if m:
            fname = m.group(1)
            filters.extend([
                ExactMatchFilter(key='display_file_name', value=fname),
                ExactMatchFilter(key='file_name', value=fname),
            ])

        if csv_header:
            for h in csv_header:
                pattern = rf'{re.escape(h)}[：:はが\s]*([^\s、。,，]+)'
                m = re.search(pattern, query)
                if m:
                    val = m.group(1)
                    filters.extend([
                        ExactMatchFilter(key=f'row_data.{h}', value=val),
                        ExactMatchFilter(key=f'row_data__{h}', value=val),
                    ])

        if len(filters) == 0:
            self.logger.debug('No metadata filters found')
            return None

        # OR条件でどれかにマッチすれば取得
        metadata_filters = MetadataFilters(filters=filters, condition=FilterCondition.OR)
        self.logger.debug('metadata_filters: %s' % metadata_filters)
        return metadata_filters

    def _build_filters_with_llm(self, query: str, header_keys: Optional[List[str]] = None) -> List[ExactMatchFilter]:
        """
        ChatOpenAIにJSONのみを返させ、柔軟なキー抽出を行う。
        期待するJSON: {"filters":[{"key":"id_value","value":"1001"}]}
        """
        llm = ChatOpenAI(api_key=settings.OPENAI_API_KEY, **_helper_llm_kwargs())
        allowed_keys = [
            'id_value',
            'row_data.ID',
            'row_data__ID',
            'display_file_name',
            'file_name',
        ]
        if header_keys:
            allowed_keys.extend(header_keys)

        prompt = (
            "次のユーザー質問から、検索に使うメタデータフィルタを抽出してください。\n"
            "以下のkeyのみ使用可能です。該当が無ければ filters は空配列にしてください。\n"
            f"keys: {', '.join(allowed_keys)}\n"
            "返答はJSONのみ。例: {\"filters\":[{\"key\":\"id_value\",\"value\":\"1001\"}]}\n"
            f"質問: {query}"
        )
        self.logger.debug('LLM metadata filter prompt: %s' % prompt)
        res = llm.invoke([{"role": "user", "content": prompt}])
        text = res.content if hasattr(res, 'content') else str(res)
        try:
            data = json.loads(text)
            filter_items = data.get('filters', [])
        except Exception:
            filter_items = []

        valid_keys = set(allowed_keys)
        exact_filters: List[ExactMatchFilter] = []
        for item in filter_items:
            key = item.get('key')
            val = item.get('value')
            if key in valid_keys and val is not None:
                exact_filters.append(ExactMatchFilter(key=key, value=str(val)))
        self.logger.debug('exact_filters: %s' % exact_filters)
        return exact_filters

    def _collect_csv_header(self, store: KnowledgeStore) -> List[str]:
        """
        store に紐づく knowledge_document から CSV のヘッダ一覧を収集する。
        indexer_options JSON に csv_header がある前提。重複を排除して返す。
        """
        header: Set[str] = set()

        for doc in store.knowledge_documents_collection:
            self.logger.debug(f'collect_csv_header doc: {doc}')
            try:
                if getattr(doc, 'source_type', '').upper() != 'CSV':
                    continue
                opts_raw = getattr(doc, 'indexer_options', None)
                if not opts_raw:
                    continue
                opts = opts_raw if isinstance(opts_raw, dict) else json.loads(opts_raw)
                self.logger.debug(f'collect_csv_header opts: {opts}')
                csv_header = opts.get('csv_header') or opts.get('header')
                if isinstance(csv_header, list):
                    for h in csv_header:
                        if isinstance(h, str) and h.strip():
                            header.add(h.strip())
            except Exception as e:
                self.logger.warning(f'collect_csv_header skip: {e}')

        self.logger.debug('collected csv_header: %s' % header)
        return list(header)