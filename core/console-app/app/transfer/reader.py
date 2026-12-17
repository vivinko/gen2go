"""グループのエクスポートファイル（ZIP）を読み込む。

開いた時点で、次を確かめる（どれかに当てはまれば FormatError）:

- ZIPとして読めること
- すべての項目のパスが、展開先の外を指さない相対パスであること
- 項目の数と、展開後の合計サイズが上限以内であること
- manifest.json・group.json・users.json・prompts.json があり、形式に合うこと
- 各ナレッジストアの store.json が形式に合い、文書の file がZIP内のそのストアの
  フォルダにあること

ZIPの各項目の展開後のサイズはZIPのヘッダーに書かれた値で確かめる。zipfileは、
展開するときにヘッダーのサイズより多くは読まず、最後にCRCを確かめるので、
ヘッダーを偽ったZIPでも上限を超えて展開されることはない。

ログとベクトルのJSONLは、1行ずつ読む（全体をメモリに載せない）。
"""

import json
import os
import zipfile
from typing import IO, Iterator, Optional, Union

from . import format as fmt
from .format import FormatError

DEFAULT_MAX_UNCOMPRESSED_SIZE = 20 * 1024 ** 3   # 20GiB
DEFAULT_MAX_ENTRIES = 1_000_000
# JSONの1ファイル（manifest.json など、まとめて読むもの）の上限
MAX_JSON_SIZE = 512 * 1024 ** 2
# JSONLの1行の上限
MAX_JSONL_LINE = 64 * 1024 ** 2


class StoreReader:
    """1つのナレッジストアのフォルダを読む。"""

    def __init__(self, reader: 'ExportReader', folder: str, data: dict) -> None:
        self._reader = reader
        self.folder = folder
        self.data = data

    @property
    def identifier(self) -> str:
        return self.data['identifier']

    @property
    def documents(self) -> list:
        return self.data['documents']

    def open_file(self, document: dict) -> Optional[IO[bytes]]:
        """文書の元のファイル（TEXTは texts/ のファイル）を開く。ファイルがなければ None。"""
        path = document.get('file')
        if not path:
            return None
        return self._reader._zip.open(path, 'r')

    def iter_vectors(self) -> Iterator[dict]:
        """vectors.jsonl を1行ずつ返す。embedding にはデコードしたベクトルが入る。"""
        if not self.data['has_vectors']:
            return
        path = f'{fmt.STORES_DIR}/{self.folder}/{fmt.VECTORS_FILE}'
        for line_number, record in self._reader._iter_jsonl(path):
            where = f'{path} の {line_number} 行目'
            fmt.validate_vector(record, where)
            try:
                record['embedding'] = fmt.decode_embedding(record.pop('embedding_b64'))
            except FormatError as exc:
                raise FormatError(f'{where}: {exc}') from exc
            yield record


class ExportReader:
    def __init__(
        self,
        file: Union[str, os.PathLike, IO[bytes]],
        *,
        max_uncompressed_size: int = DEFAULT_MAX_UNCOMPRESSED_SIZE,
        max_entries: int = DEFAULT_MAX_ENTRIES,
    ) -> None:
        try:
            self._zip = zipfile.ZipFile(file, mode='r')
        except (zipfile.BadZipFile, OSError) as exc:
            raise FormatError('ZIPファイルとして読めません') from exc
        try:
            self._check_entries(max_uncompressed_size, max_entries)
            self.manifest = self._read_json(fmt.MANIFEST_PATH)
            fmt.validate_manifest(self.manifest)
            self.group = self._read_json(fmt.GROUP_PATH)
            fmt.validate_group(self.group)
            self.users = self._read_json(fmt.USERS_PATH)
            fmt.validate_users(self.users)
            self.prompts = self._read_json(fmt.PROMPTS_PATH)
            fmt.validate_prompts(self.prompts)
            self.stores = self._read_stores()
        except Exception:
            self._zip.close()
            raise

    def __enter__(self) -> 'ExportReader':
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        self._zip.close()

    @property
    def version(self) -> int:
        return self.manifest['version']

    def iter_generation_logs(self) -> Iterator[dict]:
        return self._iter_log(fmt.GENERATION_LOGS_PATH)

    def iter_message_histories(self) -> Iterator[dict]:
        return self._iter_log(fmt.MESSAGE_HISTORIES_PATH)

    def iter_chat_analytics_daily(self) -> Iterator[dict]:
        return self._iter_log(fmt.CHAT_ANALYTICS_DAILY_PATH)

    # --- 内部 ---------------------------------------------------------------

    def _check_entries(self, max_uncompressed_size: int, max_entries: int) -> None:
        infos = self._zip.infolist()
        if len(infos) > max_entries:
            raise FormatError(f'ZIP内の項目が多すぎます（{len(infos)}件、上限 {max_entries}件）')
        total = 0
        names = set()
        for info in infos:
            if not fmt.is_safe_member_path(info.filename):
                raise FormatError(f'ZIP内に使えないパスがあります: {info.filename!r}')
            if info.filename in names:
                raise FormatError(f'ZIP内に同じパスが2つあります: {info.filename!r}')
            names.add(info.filename)
            total += info.file_size
            if total > max_uncompressed_size:
                raise FormatError(f'展開後のサイズが上限（{max_uncompressed_size}バイト）を超えます')
        self._names = names

    def _read_json(self, path: str):
        if path not in self._names:
            raise FormatError(f'{path} がありません')
        if self._zip.getinfo(path).file_size > MAX_JSON_SIZE:
            raise FormatError(f'{path} が大きすぎます')
        try:
            with self._zip.open(path, 'r') as f:
                return json.loads(f.read().decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FormatError(f'{path} をJSONとして読めません') from exc
        except zipfile.BadZipFile as exc:
            raise FormatError(f'{path} が壊れています') from exc

    def _iter_jsonl(self, path: str) -> Iterator[tuple]:
        if path not in self._names:
            return
        try:
            with self._zip.open(path, 'r') as stream:
                line_number = 0
                while True:
                    line = stream.readline(MAX_JSONL_LINE + 1)
                    if not line:
                        break
                    line_number += 1
                    if len(line) > MAX_JSONL_LINE:
                        raise FormatError(f'{path} の {line_number} 行目が長すぎます')
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line.decode('utf-8'))
                    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                        raise FormatError(f'{path} の {line_number} 行目をJSONとして読めません') from exc
                    if not isinstance(record, dict):
                        raise FormatError(f'{path} の {line_number} 行目がオブジェクトではありません')
                    yield line_number, record
        except zipfile.BadZipFile as exc:
            raise FormatError(f'{path} が壊れています') from exc

    def _iter_log(self, path: str) -> Iterator[dict]:
        for _, record in self._iter_jsonl(path):
            yield record

    def _read_stores(self) -> list:
        prefix = f'{fmt.STORES_DIR}/'
        suffix = f'/{fmt.STORE_FILE}'
        folders = sorted(
            name[len(prefix):-len(suffix)]
            for name in self._names
            if name.startswith(prefix) and name.endswith(suffix) and name.count('/') == 2
        )
        stores = []
        identifiers = set()
        for folder in folders:
            path = f'{prefix}{folder}{suffix}'
            data = self._read_json(path)
            fmt.validate_store(data, path)
            if data['identifier'] in identifiers:
                raise FormatError(f'{path} の identifier が他のストアと重複しています')
            identifiers.add(data['identifier'])
            folder_prefix = f'{prefix}{folder}/'
            for document in data['documents']:
                file_path = document.get('file')
                if file_path is None:
                    continue
                if not file_path.startswith(folder_prefix) or file_path not in self._names:
                    raise FormatError(f'{path} の文書 {document["identifier"]} のファイルがありません: {file_path!r}')
            if data['has_vectors'] and f'{folder_prefix}{fmt.VECTORS_FILE}' not in self._names:
                raise FormatError(f'{path} は has_vectors が true ですが {fmt.VECTORS_FILE} がありません')
            stores.append(StoreReader(self, folder, data))
        return stores
