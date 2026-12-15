from indexer.indexer import Indexer, IndexerException
from typing import List, Set
from llama_index.core import Settings as llama_index_settings, StorageContext, VectorStoreIndex, SimpleDirectoryReader
from llama_index.core.schema import Document, ImageDocument
from llama_index.embeddings.openai import OpenAIEmbedding
from llama_index.embeddings.cohere import CohereEmbedding
from llama_index.vector_stores.postgres import PGVectorStore
from llama_index.core.ingestion import IngestionPipeline
from llama_index.core.node_parser import LangchainNodeParser
from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain.text_splitter import SpacyTextSplitter
from langchain.text_splitter import TokenTextSplitter
from llama_index.readers.file import (
    DocxReader,
)
from llama_index.readers.web import SitemapReader
from pptx import Presentation
from PIL import Image
from reader.custom_pdf_reader import PDFReader
import fitz
import base64
import requests
from bs4 import BeautifulSoup
from main_content_extractor import MainContentExtractor
from pathlib import Path
import os
import re
import csv
import io
from environment.config import settings
from gen2go_platform import japanese_search

from environment.database import KnowledgeStore, KnowledgeDocument, Config, Prompt, SessionLocal


# ベクトルストア用DB(gen2go_ks)の全文検索まわりの準備。
# 'japanese'の全文検索設定とgen2go_ja_bigram()を用意し、言語設定が'japanese'のナレッジストアの
# テーブルでは、全文検索用の列を日本語を2文字ずつに区切る生成列にする（gen2go_platform.japanese_search）。
_VECTOR_DB_READY = False
_MIGRATED_TABLES = set()


def _connect_vector_db():
    import psycopg2

    return psycopg2.connect(
        host=settings.PG_HOST,
        port=settings.PG_PORT,
        user=settings.PG_USER,
        password=settings.PG_PASSWORD,
        dbname='gen2go_ks',
        sslmode=settings.PG_SSLMODE,
    )


def _ensure_vector_db_ready():
    """'japanese'の全文検索設定とgen2go_ja_bigram()を用意する（プロセスごとに1回）。"""
    global _VECTOR_DB_READY
    if _VECTOR_DB_READY:
        return
    conn = _connect_vector_db()
    try:
        japanese_search.ensure_functions(conn)
    finally:
        conn.close()
    _VECTOR_DB_READY = True


def _migrate_japanese_table(store):
    """言語設定が'japanese'のナレッジストアのテーブルを、bigramの全文検索に作り直す（冪等）。"""
    if getattr(store, 'text_search_config', None) != japanese_search.TEXT_SEARCH_CONFIG:
        return
    table_name = japanese_search.vector_table_name(store.identifier)
    if table_name in _MIGRATED_TABLES:
        return
    _ensure_vector_db_ready()
    conn = _connect_vector_db()
    try:
        result = japanese_search.migrate_table(conn, table_name)
    finally:
        conn.close()
    if result == japanese_search.MIGRATED:
        print(f'migrated full-text search of {table_name} to japanese bigram')
    if result != japanese_search.MISSING:
        _MIGRATED_TABLES.add(table_name)


def migrate_all_japanese_stores():
    """既存の'japanese'のナレッジストアのテーブルをすべて作り直す（indexerの起動時に呼ぶ）。"""
    _ensure_vector_db_ready()
    db = SessionLocal()
    try:
        stores = db.query(KnowledgeStore).filter(
            KnowledgeStore.text_search_config == japanese_search.TEXT_SEARCH_CONFIG
        ).all()
    finally:
        db.close()
    for store in stores:
        try:
            _migrate_japanese_table(store)
        except Exception as e:
            print(f'failed to migrate full-text search of knowledge store {store.identifier}: {e}')


class LlamaIndexIndexer(Indexer):
    CSV_ROW_TOKEN_CHUNK_SIZE = 2000
    CSV_ROW_TOKEN_CHUNK_OVERLAP = 100

    def __init__(self, store: KnowledgeStore, job_id: str, store_path: str, job_path: str, db) -> None:
        super().__init__(store, job_id, store_path, job_path, db)
        self.embeddings = None
        print('ai_model_class:', store.ai_models.ai_model_class)
        if store.ai_models.ai_model_class == 'OPENAI':
            self.embeddings = OpenAIEmbedding(
                api_key=settings.OPENAI_API_KEY,
                model=store.ai_models.ai_model_name,
                embed_batch_size=100,
            )
        elif store.ai_models.ai_model_class == 'COHERE':
            self.embeddings = CohereEmbedding(
                api_key=settings.COHERE_API_KEY,
                model=store.ai_models.ai_model_name,
                embed_batch_size=100,
            )
        if self.embeddings is None:
            print('embeddings', self.embeddings, store.ai_models.ai_model_class, store.ai_models.ai_model_name)
            raise IndexerException(
                result='error',
                reason='embeddings is None'
            )
        llama_index_settings.embed_model = self.embeddings
        llama_index_settings.llm = None

    def __get_vector_store(self):
        _ensure_vector_db_ready()
        vector_store = PGVectorStore.from_params(
            database='gen2go_ks',
            host=settings.PG_HOST,
            port=settings.PG_PORT,
            user=settings.PG_USER,
            password=settings.PG_PASSWORD,
            table_name=str(self.store.identifier).replace('-', ''),
            embed_dim=self.store.ai_models.dimensions,
            hybrid_search=True,
            text_search_config=self.store.text_search_config,
        )
        if self.store.text_search_config == japanese_search.TEXT_SEARCH_CONFIG:
            # テーブルをここで作らせてから、全文検索用の列をbigramの生成列に作り直す
            vector_store._initialize()
            _migrate_japanese_table(self.store)
        return vector_store

    def __get_storage_context(self):
        vector_store = self.__get_vector_store()
        storage_context = StorageContext.from_defaults(vector_store=vector_store)
        return storage_context

    def __build_text_splitters(self):
        default_splitter = SpacyTextSplitter(
            chunk_size=settings.DEFAULT_SPLITTER['splitter_options']['chunk_size'],
            pipeline=settings.DEFAULT_SPLITTER['splitter_options']['pipeline']
        )
        long_splitter = RecursiveCharacterTextSplitter(
            chunk_size=settings.LONG_SPRITTER['splitter_options']['chunk_size'],
            chunk_overlap=settings.LONG_SPRITTER['splitter_options']['chunk_overlap'],
            length_function=len if settings.LONG_SPRITTER['splitter_options']['length_function'] else None,
            separators=settings.LONG_SPRITTER['splitter_options']['separators'],
            is_separator_regex=settings.LONG_SPRITTER['splitter_options']['is_separator_regex'],
        )
        return default_splitter, long_splitter

    def __split_documents(self, documents: List[Document]):
        default_splitter, long_splitter = self.__build_text_splitters()
        try:
            splitted = LangchainNodeParser(default_splitter).get_nodes_from_documents(documents)
            self.indexer_options['splitter'] = settings.DEFAULT_SPLITTER
        except Exception as e:
            print(e, 'use long splitter!')
            splitted = LangchainNodeParser(long_splitter).get_nodes_from_documents(documents)
            self.indexer_options['splitter'] = settings.LONG_SPRITTER
        return splitted

    def __split_csv_row_text(self, text: str):
        try:
            token_splitter = TokenTextSplitter(
                model_name=self.store.ai_models.ai_model_name,
                chunk_size=self.CSV_ROW_TOKEN_CHUNK_SIZE,
                chunk_overlap=self.CSV_ROW_TOKEN_CHUNK_OVERLAP,
            )
            chunks = token_splitter.split_text(text)
            self.indexer_options['splitter'] = {
                'splitter': 'TokenTextSplitter',
                'splitter_options': {
                    'model_name': self.store.ai_models.ai_model_name,
                    'chunk_size': self.CSV_ROW_TOKEN_CHUNK_SIZE,
                    'chunk_overlap': self.CSV_ROW_TOKEN_CHUNK_OVERLAP,
                },
            }
        except Exception as e:
            print(e, 'use long splitter!')
            _, long_splitter = self.__build_text_splitters()
            chunks = long_splitter.split_text(text)
            self.indexer_options['splitter'] = settings.LONG_SPRITTER
        return [chunk.strip() for chunk in chunks if isinstance(chunk, str) and chunk.strip()]

    def __vectorize_and_save_storage(self, doc, documents: List[Document]):
        # インデックスが既存の場合は削除する
        index = VectorStoreIndex.from_vector_store(self.__get_vector_store())
        if doc.indexer_options:
            node_count = doc.indexer_options.get('node_count', None)
            if node_count:
                for i in range(1, node_count+1):
                    index.delete_ref_doc('%s_%s' % (str(doc.identifier), i), delete_from_docstore=True)

        # インデックスに追加する
        cnt = 1
        for document in documents:
            document.doc_id = '%s_%s' % (str(doc.identifier), cnt,)
            cnt += 1
        self.indexer_options['node_count'] = cnt

        splitted = self.__split_documents(documents=documents)

        embedding_pipeline = IngestionPipeline(
            transformations=[
                self.embeddings,
            ]
        )
        embedded = embedding_pipeline.run(show_progress=True, nodes=splitted)

        index = VectorStoreIndex(
            nodes=embedded,
            storage_context=self.__get_storage_context(),
            insert_batch_size=50,
        )

    def __remove_markdown_links(self, text: str):
        # インライン形式のリンクを除去
        inline_link_pattern = re.compile(r'\[([^\]]+)\]\([^\)]+\)')
        text = re.sub(inline_link_pattern, r'\1', text)

        # 参照形式のリンクを除去 (参照IDの定義行はそのまま残ります)
        reference_link_pattern = re.compile(r'\[([^\]]+)\]\[[^\]]*\]')
        text = re.sub(reference_link_pattern, r'\1', text)

        # 参照形式のリンク定義自体を除去
        reference_definition_pattern = re.compile(r'^\[.+\]:.+$', re.MULTILINE)
        text = re.sub(reference_definition_pattern, '', text)

        # 画像リンクを除去
        image_link_pattern = re.compile(r'!\[[^\]]*\]\([^\)]+\)')
        text = re.sub(image_link_pattern, '', text)

        return text

    def __resolve_display_file_name(self, doc: KnowledgeDocument, fallback: str = None) -> str:
        value = getattr(doc, 'text_source', None)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if fallback and fallback.strip():
            return fallback.strip()
        source_name = getattr(doc, 'source', None)
        if isinstance(source_name, str) and source_name.strip():
            return source_name.strip()
        return None

    def __attach_common_metadata(self, document: Document, doc: KnowledgeDocument, *, file_name: str = None, page_label: int = None, row_index: int = None, id_value: str = None, display_file_name: str = None):
        # metadata.file_name は内部のファイル名（オブジェクトストレージの保存名やURL末尾など）
        resolved_file_name = file_name if file_name is not None else getattr(doc, 'source', None)
        if isinstance(resolved_file_name, str) and resolved_file_name.strip():
            document.metadata['file_name'] = resolved_file_name.strip()
        # 人間が識別しやすい名前は display_file_name に格納
        resolved_display_name = display_file_name if display_file_name is not None else self.__resolve_display_file_name(doc, fallback=resolved_file_name)
        if isinstance(resolved_display_name, str) and resolved_display_name.strip():
            document.metadata['display_file_name'] = resolved_display_name.strip()
        # ページや行番号（監査・根拠表示用）
        if page_label is not None:
            document.metadata['page_label'] = page_label
        if row_index is not None:
            document.metadata['row_index'] = row_index
        # 行IDなどの厳密検索用
        if id_value is not None:
            document.metadata['id_value'] = id_value
        # 参照優先度（再ランク用）。ドキュメント優先度 → ストア優先度 → 0
        priority = 0
        try:
            if hasattr(doc, 'priority') and doc.priority is not None:
                priority = int(doc.priority)
            elif hasattr(doc, 'knowledge_stores') and hasattr(doc.knowledge_stores, 'priority') and doc.knowledge_stores.priority is not None:
                priority = int(doc.knowledge_stores.priority)
        except Exception:
            priority = 0
        document.metadata['priority'] = priority
        # 既存の識別子を必ず付与
        document.metadata['knowledge_document_identifier'] = str(doc.identifier)

    def save_vector_text(self, doc: KnowledgeDocument):
        document = Document(text=doc.text_source)
        # テキストソースは file_name に識別しやすい名前を入れておく（拡張子なしでもOK）
        storage_name = doc.source or f"{doc.identifier}.txt"
        display_name = self.__resolve_display_file_name(doc, fallback=storage_name)
        self.__attach_common_metadata(document, doc, file_name=storage_name, display_file_name=display_name)
        self.__vectorize_and_save_storage(doc, [document])

    def save_vector_url(self, doc: KnowledgeDocument):
        try:
            response = requests.get(doc.source)
            soup = BeautifulSoup(response.text, 'lxml')
            title_text = None
            title = soup.find('title')
            if title:
                title_text = title.text
            extracted = MainContentExtractor.extract(response.text, output_format='markdown')
            text = self.__remove_markdown_links(extracted)
            document = Document(text=text)
            document.metadata['title'] = title_text
            document.metadata['url'] = doc.source
            # URL由来はファイル名での除外対象にしないケースが多いが、念のため末尾パスを file_name として格納
            from urllib.parse import urlparse
            parsed = urlparse(doc.source)
            filename_like = (parsed.path.rsplit('/', 1)[-1] or parsed.netloc)
            self.__attach_common_metadata(document, doc, file_name=filename_like, display_file_name=filename_like)
            self.__vectorize_and_save_storage(doc, [document])
            doc.text_source = '%s\n\n%s' % (title_text, extracted)
        except Exception as e:
            print(e)
            raise IndexerException(
                result='error',
                reason='url not found or fetch error!'
            )

    def save_vector_sitemap(self, doc: KnowledgeDocument):
        results = []
        success_documents: List[Document] = []
        try:
            # サブサイトマップも含めて再帰的に URL を収集する
            urls: List[str] = []
            self.__collect_sitemap_urls(doc.source, urls, visited=set(), depth=0, max_depth=3)

            from urllib.parse import urlparse
            import tempfile

            for url in urls:
                try:
                    parsed = urlparse(url)
                    path = parsed.path or ""
                    lower_path = path.lower()

                    # 拡張子で PDF かどうかを判定
                    if lower_path.endswith(".pdf"):
                        # --- PDF: 既存の PDFReader ロジックを流用 ---
                        pdf_resp = requests.get(url, timeout=30)
                        pdf_resp.raise_for_status()
                        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
                            f.write(pdf_resp.content)
                            tmp_path = Path(f.name)

                        pdf_docs = PDFReader().load_data(file=tmp_path)
                        filename_like = path.rsplit("/", 1)[-1] or parsed.netloc

                        for d in pdf_docs:
                            # PDFReader が付けたメタデータは極力活かしつつ URL などを補完
                            d.metadata["url"] = url
                            # サイトマップ由来の PDF も file_name/display_file_name の扱いは他経路と揃える
                            self.__attach_common_metadata(
                                d,
                                doc,
                                file_name=filename_like,
                                display_file_name=filename_like,
                            )
                            success_documents.append(d)

                        results.append(("SUCCESS", url, filename_like, ""))

                    else:
                        # --- HTML: save_vector_url と同じ世界観で処理 ---
                        page_resp = requests.get(url, timeout=30)
                        page_resp.raise_for_status()

                        ctype = page_resp.headers.get("content-type", "").lower()
                        if "html" not in ctype:
                            results.append(("SKIP", url, "", f"content-type {ctype}"))
                            continue

                        soup = BeautifulSoup(page_resp.text, "lxml")
                        title_text = None
                        title = soup.find("title")
                        if title:
                            title_text = title.text

                        extracted = MainContentExtractor.extract(
                            page_resp.text, output_format="markdown"
                        )
                        if not extracted:
                            results.append(("SKIP", url, title_text or "", "extraction returned empty"))
                            continue
                        text = self.__remove_markdown_links(extracted)

                        filename_like = path.rsplit("/", 1)[-1] or parsed.netloc

                        new_document = Document(text=text)
                        new_document.metadata["title"] = title_text
                        new_document.metadata["url"] = url
                        # サイトマップ由来の HTML も URL 末尾を file_name に格納
                        self.__attach_common_metadata(
                            new_document,
                            doc,
                            file_name=filename_like,
                            display_file_name=filename_like,
                        )

                        success_documents.append(new_document)
                        results.append(("SUCCESS", url, title_text or "", ""))

                except Exception as e:
                    print(e)
                    results.append(("ERROR", url, "", str(e)))
                    continue

            if not success_documents:
                # 1件も成功しなかった場合はエラー扱いにする
                raise IndexerException(
                    result="error",
                    reason="sitemap indexer no successful documents",
                )

            self.__vectorize_and_save_storage(doc, success_documents)

        except Exception as e:
            print(e)
            results.append(("ERROR", "", "", str(e)))
            raise IndexerException(
                result="error",
                reason="sitemap indexer error!",
            )
        finally:
            output = io.StringIO()
            writer = csv.writer(output, quoting=csv.QUOTE_ALL)
            writer.writerows(results)
            doc.text_source = output.getvalue()
        
    def __collect_sitemap_urls(self, sitemap_url: str, urls: List[str], visited: Set[str], depth: int, max_depth: int = 3):
        """再帰的にサイトマップから URL を集める。サイクルや深すぎるネストを防ぐためのガード付き。"""
        if depth > max_depth:
            return
        if sitemap_url in visited:
            return
        visited.add(sitemap_url)

        try:
            resp = requests.get(sitemap_url, timeout=30)
            resp.raise_for_status()
        except Exception as e:
            print(f"sitemap fetch error: {sitemap_url} {e}")
            return

        # 明示的に XML パーサーを使う
        sitemap_soup = BeautifulSoup(resp.text, "xml")
        loc_tags = sitemap_soup.find_all("loc")

        for loc in loc_tags:
            loc_text = loc.text.strip() if loc and loc.text else ""
            if not loc_text:
                continue
            lower = loc_text.lower()
            if lower.endswith(".xml"):
                # サブサイトマップ。再帰で展開する
                self.__collect_sitemap_urls(loc_text, urls, visited, depth + 1, max_depth)
            else:
                urls.append(loc_text)

    def save_vector_csv(self, doc: KnowledgeDocument, file_path: str):
        storage_file_name = doc.source or f"{doc.identifier}.csv"
        display_file_name = self.__resolve_display_file_name(doc, fallback=storage_file_name)
        documents: List[Document] = []
        try:
            with open(file_path, newline='', encoding='utf-8') as csvfile:
                reader = csv.DictReader(csvfile)
                header = reader.fieldnames
                if not header:
                    raise IndexerException(
                        result='error',
                        reason='csv header row not detected'
                    )
                self.indexer_options['csv_header'] = list(header)
                for row_idx, row in enumerate(reader, start=1):
                    # DictReader が None を返すケースに備え、必ず文字列に変換
                    normalized_row = {}
                    for column in header:
                        if column is None or column == '':
                            continue
                        value = row.get(column, '')
                        if value is None:
                            value = ''
                        normalized_row[column] = str(value)
                    row_chunks = [
                        f"{column}: {normalized_row[column]}"
                        for column in header
                        if column and column in normalized_row and normalized_row[column] != ''
                    ]
                    row_text = "\n".join(row_chunks).strip()
                    if row_text == '':
                        # 完全空行はスキップ
                        continue
                    id_value = None
                    for key in ('id', 'ID'):
                        candidate = normalized_row.get(key, '')
                        if candidate:
                            id_value = candidate
                            break
                    row_text_chunks = self.__split_csv_row_text(row_text)
                    if not row_text_chunks:
                        continue
                    for chunk_idx, row_text_chunk in enumerate(row_text_chunks, start=1):
                        document = Document(text=row_text_chunk)
                        # 後段フィルタ用に行データとヘッダーを埋め込む
                        document.metadata['row_data'] = dict(normalized_row)
                        # メタデータ検索用に row_data.<column> / row_data__<column> でも複製しておく
                        for column_name, column_value in normalized_row.items():
                            if not column_name:
                                continue
                            document.metadata[f'row_data.{column_name}'] = column_value
                            document.metadata[f'row_data__{column_name}'] = column_value
                        document.metadata['csv_header'] = list(header)
                        document.metadata['row_chunk_index'] = chunk_idx
                        document.metadata['row_chunk_count'] = len(row_text_chunks)
                        document.excluded_embed_metadata_keys = [k for k in document.metadata.keys() if k.startswith('row_data')]
                        self.__attach_common_metadata(
                            document,
                            doc,
                            file_name=storage_file_name,
                            row_index=row_idx,
                            id_value=id_value,
                            display_file_name=display_file_name
                        )
                        documents.append(document)
        except UnicodeDecodeError:
            raise IndexerException(
                result='error',
                reason='csv decode error'
            )
        if not documents:
            raise IndexerException(
                result='error',
                reason='csv has no data rows'
            )
        self.__vectorize_and_save_storage(doc, documents)

    def save_vector_file(self, doc: KnowledgeDocument, file_path: str):
        (basename, ext) = os.path.splitext(doc.source)
        ext = ext.lower()
        path = Path(file_path)
        storage_file_name = doc.source or f"{doc.identifier}{ext}"
        display_file_name = self.__resolve_display_file_name(doc, fallback=storage_file_name)
        if ext == '.pdf':
            if self.store.ai_models.support_image:
                print('image pdf mode:', path)
                pdf_document = fitz.open(path)
                image_files = []
                for page_num in range(len(pdf_document)):
                    page = pdf_document.load_page(page_num)
                    pix = page.get_pixmap()
                    output_path = os.path.join(self.job_path, '%s_%s.png' % (doc.identifier, page_num))
                    pix.save(output_path)
                    image_files.append(output_path)
                documents = SimpleDirectoryReader(input_files=image_files).load_data()
                for page_num in range(len(documents)):
                    self.__attach_common_metadata(documents[page_num], doc, file_name=storage_file_name, page_label=page_num + 1, display_file_name=display_file_name)
                print(documents)
            else:
                documents = PDFReader().load_data(file=path)
                for document in documents:
                    self.__attach_common_metadata(document, doc, file_name=storage_file_name, display_file_name=display_file_name)
        elif ext == '.pptx':
            documents = []
            pptx = Presentation(file_path)
            page_label = 1
            for slide in pptx.slides:
                slide_text = ''
                for shape in slide.shapes:
                    if hasattr(shape, 'text'):
                        slide_text += shape.text + '\n\n'
                document = Document(text=slide_text)
                self.__attach_common_metadata(document, doc, file_name=storage_file_name, page_label=page_label, display_file_name=display_file_name)
                documents.append(document)
                page_label += 1
        elif ext == '.docx':
            documents = DocxReader().load_data(file=path)
            for document in documents:
                self.__attach_common_metadata(document, doc, file_name=storage_file_name, display_file_name=display_file_name)
        else:
            raise IndexerException(
                result='error',
                reason='%s file source ext not supported: %s' % (doc.source, ext,)
            )
        self.__vectorize_and_save_storage(doc, documents)

    def __recognize_image(self, output_path: str, prompt: Prompt):
        payload = {
            'prompt': '抽出が必要な情報以外は出力しないでください。',
            'base64_image': 'data:image/png;base64,%s' % base64.b64encode(open(output_path, 'rb').read()).decode('utf-8')
        }
        headers = {
            'content-type': 'application/json',
            'x-api-key': prompt.api_key,
        }
        try:
            api_root = settings.API_ROOT.rstrip('/')
            response = requests.post('%s/%s/generate' % (api_root, prompt.identifier), json=payload, headers=headers)
            result = response.json()
            print('image recognize result:', result)
            document = Document(text=result['ai_message'])
            document.metadata['image_recognize_log'] = '%s/%s' % (prompt.identifier, result['generated_at'])
            return document
        except Exception as e:
            print(e)
            raise IndexerException(
                result='error',
                reason='image recognize error'
            )

    def save_vector_image_doc(self, doc: KnowledgeDocument, file_path: str):
        db = SessionLocal()
        (basename, ext) = os.path.splitext(doc.source)
        ext = ext.lower()
        documents = []
        storage_file_name = doc.source or f"{doc.identifier}{ext}"
        display_file_name = self.__resolve_display_file_name(doc, fallback=storage_file_name)
        prompt = None
        if doc.knowledge_stores.prompts:
            prompt = doc.knowledge_stores.prompts
            if not prompt:
                config = db.query(Config).filter(Config.config_key == 'ks_image_recognize_prompt', Config.group_id == doc.group_id).first()
                if config and config.config_value != '':
                    prompt = db.query(Prompt).filter(Prompt.identifier == config.config_value).first()
        if not prompt:
            raise IndexerException(
                result='error',
                reason='image recognize prompt not found'
            )
        print('image recognize prompt:', prompt.identifier, prompt.system_message)
        path = Path(file_path)
        if ext == '.pdf':
            pdf_document = fitz.open(path)
            for page_num in range(len(pdf_document)):
                page = pdf_document.load_page(page_num)
                pix = page.get_pixmap()
                output_path = os.path.join(self.job_path, '%s_%s.png' % (doc.identifier, page_num))
                pix.save(output_path)
                document = self.__recognize_image(output_path, prompt)
                print(document)
                self.__attach_common_metadata(document, doc, file_name=storage_file_name, page_label=page_num + 1, display_file_name=display_file_name)
                documents.append(document)
        elif ext == '.pptx':
            pass
        elif ext == '.docx':
            pass
        self.__vectorize_and_save_storage(doc, documents)

    def delete_vector(self, doc: KnowledgeStore):
        try:
            index = VectorStoreIndex.from_vector_store(self.__get_vector_store())
            # node_count は indexer_options に保存済みだが、未設定時は安全にスキップする
            if doc.indexer_options:
                node_count = doc.indexer_options.get('node_count', None)
                if node_count:
                    for i in range(1, node_count+1):
                        index.delete_ref_doc('%s_%s' % (str(doc.identifier), i), delete_from_docstore=True)
        except Exception as e:
            print(e)
            raise IndexerException(
                result='error',
                reason='delete vector error'
            )
        return super().delete_vector(doc)
    
