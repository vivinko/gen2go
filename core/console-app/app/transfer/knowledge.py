"""インポートしたナレッジストアの、元のファイルとベクトルの取り込み。

GroupImporter.run()（グループ・ユーザー・プロンプト・ナレッジストア・文書の登録）の後に行う。
- 元のファイル（FILE・CSV・IMAGE_DOC）を、文書を登録したときと同じ場所
  （<ナレッジストアの識別子>/<文書の識別子>/<source>）に置く。
- ベクトルがあり、同じ埋め込みモデルがあるナレッジストアは、ベクトルをそのまま入れる。
  文書の識別子を振り直したときは、ベクトルのメタデータ内の識別子も書き換える。
- それ以外のナレッジストアは、文書を学習待ちにしてインデックスのキューに入れ、
  元のファイルから作り直す。ベクトルを入れられなかったナレッジストアも作り直しに回す。

ここでの失敗は、登録済みのデータを取り消さない（ファイルやベクトルが一部だけ入った状態は、
作り直しで回復できる）。
"""

import json
import logging
import mimetypes
import posixpath
import uuid
from typing import Any, Callable, Optional

from console.models import KnowledgeDocument, KnowledgeStore
from gen2go_platform.japanese_search import vector_table_name

from . import format as fmt
from . import vector_store
from .importer import ImportResult
from .reader import ExportReader, StoreReader

logger = logging.getLogger(__name__)

_VECTOR_BATCH_SIZE = 500
# 学習が終わっていなかった文書（ベクトルを入れたナレッジストアでも学習し直す）
_UNFINISHED_STATUSES = ('NEW', 'PENDING', 'PROCESSING', 'UNKNOWN')
_DELETE_PENDING = 'DELETE_PENDING'
_NO_FILE_ERROR = 'インポートしたファイルに元のファイルが含まれていないため、学習できません。ファイルを登録し直してください。'


class _VectorImportFailed(Exception):
    pass


# ベクトルのメタデータのうち、文書の識別子（または「<文書の識別子>_<番号>」）が入る項目
_DOCUMENT_ID_KEYS = ('knowledge_document_identifier', 'ref_doc_id', 'doc_id', 'document_id')


def _rewrite_ids(metadata: dict, old: str, new: str) -> dict:
    result = dict(metadata)
    for key in _DOCUMENT_ID_KEYS:
        if isinstance(result.get(key), str):
            result[key] = result[key].replace(old, new)
    return result


def rewrite_document_identifier(metadata: dict, old: str, new: str) -> dict:
    """ベクトルのメタデータの文書の識別子を書き換える。

    LlamaIndexは、ノードの内容（_node_content、JSON文字列）にもメタデータと元の文書への参照
    （relationships の node_id）を持つので、そちらも書き換える。ファイル名などは変えない。
    """
    result = _rewrite_ids(metadata, old, new)
    content = result.get('_node_content')
    if isinstance(content, str):
        try:
            node = json.loads(content)
        except json.JSONDecodeError:
            node = None
        if isinstance(node, dict):
            if isinstance(node.get('metadata'), dict):
                node['metadata'] = _rewrite_ids(node['metadata'], old, new)
            for name, related in (node.get('relationships') or {}).items():
                items = related if isinstance(related, list) else [related]
                for item in items:
                    if isinstance(item, dict) and isinstance(item.get('node_id'), str):
                        item['node_id'] = item['node_id'].replace(old, new)
            result['_node_content'] = json.dumps(node, ensure_ascii=False)
    return result


def _default_enqueue(store_identifier: str, source_type: Optional[str], job_id: uuid.UUID) -> bool:
    from console.utils import add_queue
    return add_queue(store_identifier, source_type, job_id)


class KnowledgeImporter:
    def __init__(
        self,
        reader: ExportReader,
        result: ImportResult,
        *,
        s3: Any,
        bucket: str,
        enqueue: Optional[Callable[[str, Optional[str], uuid.UUID], bool]] = None,
        progress: Optional[Callable[[str, int], None]] = None,
    ) -> None:
        self.reader = reader
        self.result = result
        self.s3 = s3
        self.bucket = bucket
        self.enqueue = enqueue or _default_enqueue
        self.progress = progress or (lambda stage, count: None)
        # 元のファイルがZIPにない、ファイルで登録した文書（取り込み先の識別子）
        self._missing_files: set = set()

    def run(self) -> None:
        self.upload_files()
        self.import_vectors()
        self.queue_documents()

    # --- 元のファイル -------------------------------------------------------------

    def upload_files(self) -> None:
        uploaded = 0
        for store_reader in self.reader.stores:
            store_identifier = self.result.store_ids[store_reader.identifier]
            for record in store_reader.documents:
                if record['source_type'] not in fmt.FILE_SOURCE_TYPES:
                    continue
                document_identifier = self.result.document_ids[record['identifier']]
                source = record.get('source') or ''
                if not record.get('file') or not source or posixpath.basename(source) != source:
                    self._missing_files.add(document_identifier)
                    continue
                key = f'{store_identifier}/{document_identifier}/{source}'
                content_type = mimetypes.guess_type(source)[0] or 'application/octet-stream'
                with store_reader.open_file(record) as f:
                    self.s3.upload_fileobj(f, self.bucket, key, ExtraArgs={'ContentType': content_type})
                uploaded += 1
                self.progress('files', uploaded)
        self.result.counts['knowledge_files'] = uploaded
        if self._missing_files:
            self.result.actions.append(
                f'元のファイルがない文書が {len(self._missing_files)} 件あります。'
                'ナレッジストアの文書一覧で、ファイルを登録し直してください。'
            )

    # --- ベクトル -----------------------------------------------------------------

    def import_vectors(self) -> None:
        total = 0
        for store_reader in self.reader.stores:
            store_identifier = self.result.store_ids[store_reader.identifier]
            if not store_reader.data['has_vectors'] or store_identifier in self.result.stores_to_rebuild:
                continue
            store = KnowledgeStore.objects.select_related('embedding_model').get(identifier=store_identifier)
            try:
                total += self._import_store_vectors(store_reader, store, total)
            except Exception as exc:
                if isinstance(exc, _VectorImportFailed):
                    logger.warning('vectors of knowledge store %s were not imported: %s', store_identifier, exc)
                else:
                    logger.exception('failed to import vectors of knowledge store %s', store_identifier)
                self.result.stores_to_rebuild.append(store_identifier)
                self.result.actions.append(
                    f'ナレッジストア「{store.name}」のベクトルを取り込めなかったため、元のファイルから作り直します。'
                )
        self.result.counts['vectors'] = total

    def _import_store_vectors(self, store_reader: StoreReader, store: KnowledgeStore, done: int) -> int:
        dimensions = store.embedding_model.dimensions if store.embedding_model else 0
        table_name = vector_table_name(store.identifier)
        known = {d['identifier'] for d in store_reader.documents}
        replacements = {
            old: new for old, new in self.result.document_ids.items() if old != new and old in known
        }
        conn = vector_store.connect()
        try:
            # 取り込み先のストアの識別子は、どのナレッジストアにも使われていないものにしてある。
            # 同じ名前のテーブルが残っていれば、前に失敗したインポートの残りなので作り直す。
            vector_store.drop_table(conn, table_name)
            vector_store.create_table(conn, table_name, dimensions, store.text_search_config)
            count = 0
            batch = []
            try:
                for row in store_reader.iter_vectors():
                    metadata = row['metadata']
                    document_identifier = str(metadata.get('knowledge_document_identifier') or '')
                    if document_identifier not in known:
                        continue
                    if len(row['embedding']) != dimensions:
                        raise _VectorImportFailed(
                            f'embedding has {len(row["embedding"])} dimensions, expected {dimensions}'
                        )
                    if document_identifier in replacements:
                        metadata = rewrite_document_identifier(metadata, document_identifier, replacements[document_identifier])
                    batch.append((row['node_id'], row['text'], metadata, row['embedding']))
                    if len(batch) >= _VECTOR_BATCH_SIZE:
                        vector_store.insert_rows(conn, table_name, batch)
                        count += len(batch)
                        batch = []
                        self.progress('vectors', done + count)
                if batch:
                    vector_store.insert_rows(conn, table_name, batch)
                    count += len(batch)
                conn.commit()
            except BaseException:
                conn.rollback()
                vector_store.drop_table(conn, table_name)
                raise
            self.progress('vectors', done + count)
            return count
        finally:
            conn.close()

    # --- 学習のキュー ------------------------------------------------------------

    def queue_documents(self) -> None:
        """作り直すナレッジストアの文書と、学習が終わっていなかった文書をキューに入れる。"""
        rebuild = set(self.result.stores_to_rebuild)
        queued = 0
        for store_identifier in self.result.store_ids.values():
            store = KnowledgeStore.objects.get(identifier=store_identifier)
            documents = KnowledgeDocument.objects.filter(knowledge_store=store)
            if store_identifier in rebuild:
                documents.filter(status=_DELETE_PENDING).update(status='DELETED', deleted=True)
                targets = documents.exclude(status=_DELETE_PENDING)
            else:
                targets = documents.filter(status__in=_UNFINISHED_STATUSES)
                queued += self._queue(store, documents.filter(status=_DELETE_PENDING), None)

            missing = targets.filter(identifier__in=self._missing_files)
            missing.update(status='ERROR', indexer_last_error=_NO_FILE_ERROR, indexer_options=None)
            targets = targets.exclude(identifier__in=self._missing_files)
            reset = store_identifier in rebuild
            for source_type in targets.values_list('source_type', flat=True).distinct().order_by('source_type'):
                queued += self._queue(store, targets.filter(source_type=source_type), source_type, reset=reset)
        self.result.counts['documents_queued'] = queued

    def _queue(self, store: KnowledgeStore, documents, source_type: Optional[str], *, reset: bool = False) -> int:
        ids = list(documents.values_list('pk', flat=True))
        if not ids:
            return 0
        job_id = uuid.uuid4()
        updates = {'job_id': job_id, 'indexer_last_error': None}
        if source_type is not None:
            updates['status'] = 'PENDING'
        if reset:
            # 作り直すナレッジストアにはまだベクトルがないので、前の学習の記録は使わない
            updates['indexer_options'] = None
        KnowledgeDocument.objects.filter(pk__in=ids).update(**updates)
        try:
            ok = self.enqueue(str(store.identifier), source_type, job_id)
        except Exception:
            logger.exception('failed to queue documents of knowledge store %s', store.identifier)
            ok = False
        if not ok:
            self.result.actions.append(
                f'ナレッジストア「{store.name}」の文書を学習のキューに入れられませんでした。文書一覧から学習し直してください。'
            )
            return 0
        return len(ids)
