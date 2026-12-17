"""グループのエクスポート（読み出し元 → ZIP）。

データの読み出しは「読み出し元」（sources/ のクラス）が受け持ち、このモジュールは
読み出した内容を ExportWriter に順に渡すだけにする。読み出し元を差し替えれば、
データの置き場所が違う環境でも同じ形式で書き出せる。このモジュールはDjangoに
依存しない。

読み出し元が持つメソッド:

    group() -> dict                                  group.json の内容
    users() -> list[dict]                            users.json の内容
    prompts() -> list[dict]                          prompts.json の内容
    knowledge_stores() -> Iterable[ExportedStore]
    documents(store) -> Iterable[ExportedDocument]
    open_file(document) -> 読めるファイル or None    元のファイル（見つからなければ None）
    vectors(store) -> Iterable[VectorRow] or None    ベクトル（移せないストアは None）
    generation_logs(since) -> Iterable[dict]
    message_histories() -> Iterable[dict]
    chat_analytics_daily(since) -> Iterable[dict]

ExportedStore.vectors_unavailable_reason に理由が入っているストアは、ベクトルを
書かずに警告を出す。
"""

import contextlib
import dataclasses
import datetime
import logging
from typing import Any, Callable, Iterable, Optional, Sequence

from . import format as fmt
from .writer import ExportWriter

logger = logging.getLogger(__name__)


@dataclasses.dataclass
class ExportOptions:
    include_members: bool = True
    include_password_hashes: bool = False
    include_vectors: bool = True
    include_logs: bool = True
    logs_since: Optional[datetime.datetime] = None

    def to_manifest(self) -> dict:
        return {
            'include_members': self.include_members,
            'include_password_hashes': self.include_password_hashes,
            'include_vectors': self.include_vectors,
            'include_logs': self.include_logs,
            'logs_since': fmt.to_iso(self.logs_since),
        }


@dataclasses.dataclass
class ExportedStore:
    record: dict
    handle: Any = None
    vectors_unavailable_reason: Optional[str] = None


@dataclasses.dataclass
class ExportedDocument:
    record: dict
    handle: Any = None
    # ZIP内のファイル名の元にする名前（省略時は record['text_source']）
    filename: Optional[str] = None


@dataclasses.dataclass
class VectorRow:
    node_id: str
    text: str
    metadata: dict
    embedding: Sequence[float]


# 進捗の報告先。(段階の名前, その段階で処理した件数) を受け取る。
ProgressCallback = Callable[[str, int], None]

_PROGRESS_EVERY = 1000


def export_group(
    source: Any,
    file: Any,
    options: ExportOptions,
    *,
    source_kind: str,
    app_version: Optional[str] = None,
    progress: Optional[ProgressCallback] = None,
) -> dict:
    """source の内容を file（パスまたは書き込めるファイル）にZIPで書く。

    manifest.json に書いた件数と警告を {'counts': ..., 'warnings': [...]} で返す。
    """
    report = progress or (lambda stage, count: None)
    with ExportWriter(file, source_kind=source_kind, options=options.to_manifest(), app_version=app_version) as writer:
        report('group', 0)
        writer.write_group(source.group())
        writer.write_users(source.users())
        writer.write_prompts(source.prompts())

        for store in source.knowledge_stores():
            report('knowledge_store', 0)
            _write_store(source, writer, store, options, report)

        if options.include_logs:
            _write_log(writer, fmt.GENERATION_LOGS_PATH, source.generation_logs(options.logs_since), 'generation_logs', report)
            _write_log(writer, fmt.MESSAGE_HISTORIES_PATH, source.message_histories(), 'message_histories', report)
            _write_log(writer, fmt.CHAT_ANALYTICS_DAILY_PATH, source.chat_analytics_daily(options.logs_since), 'chat_analytics_daily', report)
        summary = {'counts': writer.counts, 'warnings': writer.warnings}
    report('done', 0)
    return summary


def _write_store(source: Any, writer: ExportWriter, store: ExportedStore, options: ExportOptions, report: ProgressCallback) -> None:
    name = store.record.get('name')
    with writer.store(store.record) as store_writer:
        document_ids = set()
        for document in source.documents(store):
            document_ids.add(str(document.record.get('identifier')))
            if document.record.get('source_type') in fmt.FILE_SOURCE_TYPES:
                fileobj = source.open_file(document)
                with contextlib.closing(fileobj) if fileobj is not None else contextlib.nullcontext():
                    store_writer.add_document(document.record, fileobj=fileobj, filename=document.filename)
            else:
                store_writer.add_document(document.record)

        if not options.include_vectors:
            return
        if store.vectors_unavailable_reason:
            writer.add_warning(f'ナレッジストア「{name}」のベクトルは出力していません（{store.vectors_unavailable_reason}）。'
                               '移行先で元のファイルから作り直します')
            return
        rows = source.vectors(store)
        if rows is None:
            return
        skipped = 0
        with store_writer.vectors() as vectors:
            for row in rows:
                # 削除済みの文書のベクトルが残っていても、文書の一覧にないものは書かない
                document_id = row.metadata.get('knowledge_document_identifier')
                if document_id is not None and document_id not in document_ids:
                    skipped += 1
                    continue
                vectors.write(row.node_id, row.text, row.metadata, row.embedding)
                if vectors.count % _PROGRESS_EVERY == 0:
                    report('vectors', vectors.count)
        if skipped:
            logger.info('skipped %d vectors of deleted documents in store %s', skipped, store.record.get('identifier'))


def _write_log(writer: ExportWriter, path: str, records: Iterable[dict], stage: str, report: ProgressCallback) -> None:
    with writer.jsonl(path) as out:
        for record in records:
            out.write(record)
            if out.count % _PROGRESS_EVERY == 0:
                report(stage, out.count)
