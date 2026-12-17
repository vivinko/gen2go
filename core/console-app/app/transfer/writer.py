"""グループのエクスポートファイル（ZIP）を書き出す。

使い方:

    with ExportWriter(path, source_kind='oss', options={...}) as writer:
        writer.write_group(group)
        writer.write_users(users)
        writer.write_prompts(prompts)
        with writer.store(store) as store_writer:
            store_writer.add_document(document, fileobj=f)    # FILE・CSV・IMAGE_DOC
            store_writer.add_document(document)               # URL・SITEMAP・TEXT
            with store_writer.vectors() as vectors:
                vectors.write(node_id, text, metadata, embedding)
        with writer.jsonl(format.GENERATION_LOGS_PATH) as logs:
            logs.write(record)
        writer.add_warning('...')

manifest.json は最後に書く（件数と警告が出そろってから）。with の中で例外が起きたときは
manifest.json を書かずに閉じる。読み込む側は manifest.json のないZIPを拒否するので、
途中までのファイルが取り込まれることはない。

ZIPの1つの項目を書いている間は、別の項目を書けない（zipfileの制約）。たとえば
vectors() の with の中では add_document() を呼べない。

内容はストリームで書き、全体をメモリに載せない。
"""

import contextlib
import datetime
import os
import shutil
import time
import zipfile
from typing import IO, Any, Iterator, Optional, Sequence, Union

from . import format as fmt

# 圧縮しても小さくならない形式は、圧縮せずに格納する（書き出しを速くするため）。
_STORED_EXTENSIONS = {
    '.pdf', '.png', '.jpg', '.jpeg', '.gif', '.webp', '.heic',
    '.docx', '.xlsx', '.pptx', '.zip', '.gz', '.mp3', '.mp4', '.m4a',
}

_COUNT_KEYS = {
    fmt.GENERATION_LOGS_PATH: 'generation_logs',
    fmt.MESSAGE_HISTORIES_PATH: 'message_histories',
    fmt.CHAT_ANALYTICS_DAILY_PATH: 'chat_analytics_daily',
}

_COPY_BUFFER_SIZE = 1024 * 1024


class _JsonlWriter:
    def __init__(self, stream: IO[bytes]) -> None:
        self._stream = stream
        self.count = 0

    def write(self, record: dict) -> None:
        self._stream.write((fmt.dumps(record) + '\n').encode('utf-8'))
        self.count += 1


class _VectorWriter:
    def __init__(self, jsonl: _JsonlWriter) -> None:
        self._jsonl = jsonl

    @property
    def count(self) -> int:
        return self._jsonl.count

    def write(self, node_id: str, text: str, metadata: dict, embedding: Sequence[float]) -> None:
        self._jsonl.write({
            'node_id': node_id,
            'text': text,
            'metadata': metadata,
            'embedding_b64': fmt.encode_embedding(embedding),
        })


class StoreWriter:
    """1つのナレッジストアのフォルダを書く。ExportWriter.store() から使う。"""

    def __init__(self, writer: 'ExportWriter', store: dict, folder: str) -> None:
        self._writer = writer
        self._store = dict(store)
        self.folder = folder
        self._documents: list = []
        self._urls: list = []
        self._file_names = fmt.NameAllocator()
        self._text_number = 0
        self._has_vectors = False

    def _path(self, *parts: str) -> str:
        return '/'.join((fmt.STORES_DIR, self.folder) + parts)

    def add_document(
        self,
        document: dict,
        *,
        fileobj: Optional[IO[bytes]] = None,
        filename: Optional[str] = None,
    ) -> None:
        """文書を1件加える。

        FILE・CSV・IMAGE_DOC は fileobj に元のファイルを渡す。ZIP内のファイル名は
        filename（省略時は text_source、つまりアップロード時の名前）から作る。
        元のファイルが見つからないときは fileobj を省略する。文書の一覧には残り、
        manifest.json に警告が出る。
        TEXT は text_source の内容を texts/ に書く。URL・SITEMAP は urls.txt に並べる。
        """
        record = fmt.to_json_value(document)
        source_type = record.get('source_type')
        record['file'] = None
        if source_type in fmt.FILE_SOURCE_TYPES:
            if fileobj is None:
                self._writer.add_warning(
                    f'ナレッジストア「{self._store.get("name")}」の文書 {record.get("identifier")} の'
                    'ファイルが見つからないため、ファイルなしで出力しました'
                )
            else:
                name = self._file_names.allocate(filename or record.get('text_source'), 'file')
                path = self._path(fmt.FILES_DIR, name)
                self._writer._copy_into(path, fileobj)
                record['file'] = path
                self._writer._counts['files'] += 1
        elif source_type in fmt.TEXT_SOURCE_TYPES:
            self._text_number += 1
            path = self._path(fmt.TEXTS_DIR, f'{self._text_number}.txt')
            self._writer._write_bytes(path, (record.get('text_source') or '').encode('utf-8'))
            record['file'] = path
        elif source_type in fmt.URL_SOURCE_TYPES:
            self._urls.append(f'{source_type}\t{record.get("source") or ""}')
        self._documents.append(record)
        self._writer._counts['knowledge_documents'] += 1

    @contextlib.contextmanager
    def vectors(self) -> Iterator[_VectorWriter]:
        """vectors.jsonl を書く。呼んだストアは has_vectors が true になる。"""
        self._has_vectors = True
        with self._writer._open_jsonl(self._path(fmt.VECTORS_FILE)) as jsonl:
            vector_writer = _VectorWriter(jsonl)
            try:
                yield vector_writer
            finally:
                self._writer._counts['vectors'] += vector_writer.count

    def _close(self) -> None:
        if self._urls:
            self._writer._write_bytes(self._path(fmt.URLS_FILE), ('\n'.join(self._urls) + '\n').encode('utf-8'))
        store = fmt.to_json_value(self._store)
        store['folder'] = self.folder
        store['has_vectors'] = self._has_vectors
        store['documents'] = self._documents
        fmt.validate_store(store, self._path(fmt.STORE_FILE))
        self._writer._write_json(self._path(fmt.STORE_FILE), store)
        self._writer._counts['knowledge_stores'] += 1


class ExportWriter:
    def __init__(
        self,
        file: Union[str, os.PathLike, IO[bytes]],
        *,
        source_kind: str,
        options: dict,
        app_version: Optional[str] = None,
        exported_at: Optional[datetime.datetime] = None,
    ) -> None:
        if source_kind not in fmt.SOURCE_KINDS:
            raise ValueError(f'source_kind が正しくありません: {source_kind!r}')
        self._zip = zipfile.ZipFile(file, mode='w', compression=zipfile.ZIP_DEFLATED, allowZip64=True)
        self._source = {'kind': source_kind, 'app_version': app_version}
        self._options = dict(options)
        self._exported_at = exported_at or datetime.datetime.now(datetime.timezone.utc)
        self._warnings: list = []
        self._store_folders = fmt.NameAllocator()
        self._written: set = set()
        self._counts = {
            'users': 0, 'prompts': 0, 'knowledge_stores': 0, 'knowledge_documents': 0,
            'files': 0, 'vectors': 0,
            'generation_logs': 0, 'message_histories': 0, 'chat_analytics_daily': 0,
        }
        self._closed = False

    def __enter__(self) -> 'ExportWriter':
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is None:
            self.close()
        else:
            self._abort()

    @property
    def counts(self) -> dict:
        return dict(self._counts)

    @property
    def warnings(self) -> list:
        return list(self._warnings)

    # --- 公開する書き込み ---------------------------------------------------

    def write_group(self, group: dict) -> None:
        group = fmt.to_json_value(group)
        fmt.validate_group(group)
        self._write_json(fmt.GROUP_PATH, group)

    def write_users(self, users: list) -> None:
        users = fmt.to_json_value(users)
        fmt.validate_users(users)
        self._write_json(fmt.USERS_PATH, users)
        self._counts['users'] = len(users)

    def write_prompts(self, prompts: list) -> None:
        prompts = fmt.to_json_value(prompts)
        fmt.validate_prompts(prompts)
        self._write_json(fmt.PROMPTS_PATH, prompts)
        self._counts['prompts'] = len(prompts)

    @contextlib.contextmanager
    def jsonl(self, path: str) -> Iterator[_JsonlWriter]:
        """ログのJSONLを書く。path は format の *_PATH のどれか。"""
        if path not in _COUNT_KEYS:
            raise ValueError(f'ログのパスではありません: {path!r}')
        with self._open_jsonl(path) as jsonl:
            try:
                yield jsonl
            finally:
                self._counts[_COUNT_KEYS[path]] += jsonl.count

    @contextlib.contextmanager
    def store(self, store: dict) -> Iterator[StoreWriter]:
        """ナレッジストアを1つ書く。store には documents・has_vectors・folder 以外の項目を渡す。"""
        folder = self._store_folders.allocate(store.get('name'), 'store')
        store_writer = StoreWriter(self, store, folder)
        yield store_writer
        store_writer._close()

    def add_warning(self, message: str) -> None:
        self._warnings.append(message)

    def close(self) -> None:
        if self._closed:
            return
        for required in (fmt.GROUP_PATH, fmt.USERS_PATH, fmt.PROMPTS_PATH):
            if required not in self._written:
                self._abort()
                raise ValueError(f'{required} を書いていません')
        manifest = {
            'format': fmt.FORMAT,
            'version': fmt.VERSION,
            'exported_at': fmt.to_iso(self._exported_at),
            'source': self._source,
            'options': self._options,
            'counts': dict(self._counts),
            'warnings': list(self._warnings),
        }
        fmt.validate_manifest(manifest)
        self._write_json(fmt.MANIFEST_PATH, manifest)
        self._zip.close()
        self._closed = True

    # --- 内部 ---------------------------------------------------------------

    def _abort(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                self._zip.close()
            except Exception:
                pass

    def _info(self, path: str, *, stored: bool = False) -> zipfile.ZipInfo:
        if not fmt.is_safe_member_path(path):
            raise ValueError(f'ZIP内のパスとして使えません: {path!r}')
        if path in self._written:
            raise ValueError(f'同じパスを2回書こうとしました: {path!r}')
        self._written.add(path)
        info = zipfile.ZipInfo(path, date_time=time.localtime(time.time())[:6])
        info.compress_type = zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        return info

    def _write_bytes(self, path: str, data: bytes) -> None:
        self._zip.writestr(self._info(path), data)

    def _write_json(self, path: str, value: Any) -> None:
        self._write_bytes(path, (fmt.dumps(value, indent=2) + '\n').encode('utf-8'))

    def _copy_into(self, path: str, fileobj: IO[bytes]) -> None:
        stored = os.path.splitext(path)[1].lower() in _STORED_EXTENSIONS
        with self._zip.open(self._info(path, stored=stored), mode='w', force_zip64=True) as out:
            shutil.copyfileobj(fileobj, out, _COPY_BUFFER_SIZE)

    @contextlib.contextmanager
    def _open_jsonl(self, path: str) -> Iterator[_JsonlWriter]:
        with self._zip.open(self._info(path), mode='w', force_zip64=True) as out:
            yield _JsonlWriter(out)
