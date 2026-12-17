"""グループのエクスポートファイル（ZIP）の形式。

このモジュールと writer.py・reader.py はDjangoに依存しない。データの読み出し元が
違う環境（PostgreSQLだけの環境、DynamoDBを使う環境など）でも、同じ形式で
書き出せるようにするため。

ZIPの構成:

    manifest.json                     形式名・版・出力日時・選択項目・件数・警告
    group.json                        グループとグループ設定
    users.json                        ユーザー（ZIP内だけの番号 ref で参照する）
    prompts.json                      プロンプトと、サンプル・出力パラメータ・ツール
    logs/generation_logs.jsonl        生成ログ（1行1件）
    logs/message_histories.jsonl      会話履歴（1行1セッション）
    logs/chat_analytics_daily.jsonl   チャット分析の日次集計（1行1件）
    knowledge_stores/<フォルダ>/store.json       ナレッジストアの設定と文書の一覧
    knowledge_stores/<フォルダ>/vectors.jsonl    ベクトル（1行1チャンク）
    knowledge_stores/<フォルダ>/files/<元のファイル名>
    knowledge_stores/<フォルダ>/urls.txt         URL・サイトマップで登録した文書（人が見る用）
    knowledge_stores/<フォルダ>/texts/<番号>.txt  テキストで登録した文書

ZIP内では、データベースの連番IDを使わない。ユーザーは ref、プロンプト・
ナレッジストア・文書は識別子（UUID）、AIモデルはモデルクラスとモデル名で参照する。
日時はUTCのISO 8601で書く。

版（VERSION）は、互換性のない変更をするときだけ上げる。読み込む側は、知らない版を
拒否し、知らない項目は読み飛ばす。
"""

import base64
import datetime
import decimal
import json
import re
import sys
import unicodedata
import uuid
from array import array
from typing import Any, Iterable, Optional

FORMAT = 'gen2go.group_export'
VERSION = 1

MANIFEST_PATH = 'manifest.json'
GROUP_PATH = 'group.json'
USERS_PATH = 'users.json'
PROMPTS_PATH = 'prompts.json'
GENERATION_LOGS_PATH = 'logs/generation_logs.jsonl'
MESSAGE_HISTORIES_PATH = 'logs/message_histories.jsonl'
CHAT_ANALYTICS_DAILY_PATH = 'logs/chat_analytics_daily.jsonl'
STORES_DIR = 'knowledge_stores'
STORE_FILE = 'store.json'
VECTORS_FILE = 'vectors.jsonl'
FILES_DIR = 'files'
TEXTS_DIR = 'texts'
URLS_FILE = 'urls.txt'

SOURCE_KINDS = ('saas', 'oss')

# 文書の種類（KnowledgeDocument.source_type）ごとの、ZIP内での持ち方。
FILE_SOURCE_TYPES = ('FILE', 'CSV', 'IMAGE_DOC')
URL_SOURCE_TYPES = ('URL', 'SITEMAP')
TEXT_SOURCE_TYPES = ('TEXT',)

ROLES = ('CREATOR', 'CHAT_ONLY')

# ベクトルをそのまま移せる indexer_mode（LlamaIndexのPGVectorStoreのテーブル）。
# これ以外のストアは、移行先で元のファイルから作り直す。
VECTOR_INDEXER_MODE = 'llama-index'

# 移さないグループ設定（Config）。グループごとのAIのAPIキーなど、環境側で設定するもの。
EXCLUDED_GROUP_CONFIG_KEYS = frozenset({
    'openai_api_key',
    'azure_openai_api_key',
    'azure_openai_endpoint',
    'azure_openai_deployment_name',
    'google_api_key',
    'anthoropic_api_key',
})

# 移さないユーザー設定（UserConfig）。グループの連番IDを指すもの。
EXCLUDED_USER_CONFIG_KEYS = frozenset({'default_group'})

# ZIP内のフォルダ名・ファイル名の1要素の最大長（文字数）。多くのファイルシステムの
# 上限（255バイト）に、UTF-8の日本語（1文字3バイト）と重複時の番号が収まる長さにする。
MAX_NAME_LENGTH = 80


class FormatError(Exception):
    """エクスポートファイルが形式に合わないときの例外。"""


# ---------------------------------------------------------------------------
# 値の変換
# ---------------------------------------------------------------------------

def to_iso(value: Optional[datetime.datetime]) -> Optional[str]:
    """日時をUTCのISO 8601にする。タイムゾーンのない日時はUTCとみなす。"""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value.astimezone(datetime.timezone.utc).isoformat()


def parse_iso(value: Optional[str]) -> Optional[datetime.datetime]:
    """to_iso() で書いた日時を読む。タイムゾーンのない値はUTCとみなす。"""
    if value is None or value == '':
        return None
    if not isinstance(value, str):
        raise FormatError(f'日時が文字列ではありません: {value!r}')
    try:
        parsed = datetime.datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise FormatError(f'日時の形式が正しくありません: {value!r}') from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return parsed


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime.datetime):
        return to_iso(value)
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, decimal.Decimal):
        # DynamoDBから読んだ数値はDecimalになる。整数なら整数、それ以外は浮動小数点数にする。
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=str)
    if isinstance(value, (bytes, bytearray)):
        return base64.b64encode(bytes(value)).decode('ascii')
    raise TypeError(f'JSONにできない値です: {type(value).__name__}')


def dumps(value: Any, *, indent: Optional[int] = None) -> str:
    """ZIP内のJSONの書き方（UTF-8のまま、日時・UUID・Decimalを変換する）。"""
    return json.dumps(value, ensure_ascii=False, default=_json_default, indent=indent)


def to_json_value(value: Any) -> Any:
    """日時・UUID・Decimalなどを、JSONに書いたときと同じ値（文字列・数値）にそろえる。"""
    return json.loads(dumps(value))


def encode_embedding(values: Iterable[float]) -> str:
    """ベクトルを float32（リトルエンディアン）のバイト列にし、base64で文字列にする。"""
    data = array('f', (float(v) for v in values))
    if sys.byteorder != 'little':
        data.byteswap()
    return base64.b64encode(data.tobytes()).decode('ascii')


def decode_embedding(text: str) -> list:
    """encode_embedding() の逆。"""
    try:
        raw = base64.b64decode(text, validate=True)
    except (ValueError, TypeError) as exc:
        raise FormatError('ベクトルのbase64が正しくありません') from exc
    if len(raw) % 4 != 0:
        raise FormatError('ベクトルのバイト数がfloat32の倍数ではありません')
    data = array('f')
    data.frombytes(raw)
    if sys.byteorder != 'little':
        data.byteswap()
    return data.tolist()


# ---------------------------------------------------------------------------
# ZIP内の名前
# ---------------------------------------------------------------------------

_UNSAFE_CHARS = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]')
_WINDOWS_RESERVED = {
    'CON', 'PRN', 'AUX', 'NUL',
    *(f'COM{i}' for i in range(1, 10)),
    *(f'LPT{i}' for i in range(1, 10)),
}


def safe_name(name: Optional[str], fallback: str = 'untitled') -> str:
    """フォルダ名・ファイル名の1要素として使える名前にする。

    パスの区切りや、WindowsやmacOSで使えない文字は「_」に置き換える。
    先頭・末尾の空白とピリオドは取り除く（「.」「..」にならないようにするため）。
    長すぎる名前は、拡張子を残して切り詰める。
    """
    text = unicodedata.normalize('NFC', name or '')
    text = _UNSAFE_CHARS.sub('_', text).strip(' .')
    if not text:
        text = fallback
    stem, ext = _split_ext(text)
    if stem.upper() in _WINDOWS_RESERVED:
        stem = f'_{stem}'
    if len(stem) + len(ext) > MAX_NAME_LENGTH:
        if len(ext) > 16:
            ext = ''
        stem = stem[:MAX_NAME_LENGTH - len(ext)].rstrip(' .') or fallback
    return stem + ext


def _split_ext(name: str) -> tuple:
    dot = name.rfind('.')
    if dot <= 0:
        return name, ''
    return name[:dot], name[dot:]


class NameAllocator:
    """同じフォルダの中で名前が重ならないように、「 (2)」「 (3)」…を付ける。

    大文字・小文字だけが違う名前も重なりとみなす（WindowsやmacOSで展開したときに
    上書きされないようにするため）。
    """

    def __init__(self) -> None:
        self._used: set = set()

    def allocate(self, name: Optional[str], fallback: str = 'untitled') -> str:
        base = safe_name(name, fallback)
        stem, ext = _split_ext(base)
        candidate = base
        number = 2
        while candidate.casefold() in self._used:
            candidate = f'{stem} ({number}){ext}'
            number += 1
        self._used.add(candidate.casefold())
        return candidate


def is_safe_member_path(path: str) -> bool:
    """ZIP内のパスが、展開先の外を指さない相対パスかどうか。"""
    if not path or '\\' in path or '\x00' in path:
        return False
    if path.startswith('/') or re.match(r'^[A-Za-z]:', path):
        return False
    parts = path.split('/')
    if path.endswith('/'):
        parts = parts[:-1]
    return all(part not in ('', '.', '..') for part in parts)


# ---------------------------------------------------------------------------
# 検証
# ---------------------------------------------------------------------------

def _require(record: Any, key: str, types: tuple, where: str, *, nullable: bool = False) -> Any:
    if not isinstance(record, dict):
        raise FormatError(f'{where} がオブジェクトではありません')
    if key not in record:
        raise FormatError(f'{where} に {key} がありません')
    value = record[key]
    if value is None and nullable:
        return value
    # boolはintの一種なので、bool を求めていないときは別に弾く
    if not isinstance(value, types) or (isinstance(value, bool) and bool not in types):
        raise FormatError(f'{where} の {key} の型が正しくありません')
    return value


def _require_uuid(record: Any, key: str, where: str, *, nullable: bool = False) -> Optional[str]:
    value = _require(record, key, (str,), where, nullable=nullable)
    if value is None:
        return None
    try:
        uuid.UUID(value)
    except ValueError as exc:
        raise FormatError(f'{where} の {key} がUUIDではありません: {value!r}') from exc
    return value


def validate_model_ref(value: Any, where: str) -> None:
    """AIモデルの参照（{"ai_model_class": ..., "ai_model_name": ...} またはnull）。"""
    if value is None:
        return
    _require(value, 'ai_model_class', (str,), where)
    _require(value, 'ai_model_name', (str,), where)


def validate_manifest(manifest: Any) -> None:
    where = MANIFEST_PATH
    fmt = _require(manifest, 'format', (str,), where)
    if fmt != FORMAT:
        raise FormatError(f'Gen2Goのグループのエクスポートファイルではありません（format: {fmt!r}）')
    version = _require(manifest, 'version', (int,), where)
    if version < 1 or version > VERSION:
        raise FormatError(f'対応していない版です（version: {version}、対応: 1〜{VERSION}）')
    parse_iso(_require(manifest, 'exported_at', (str,), where))
    source = _require(manifest, 'source', (dict,), where)
    kind = _require(source, 'kind', (str,), f'{where} の source')
    if kind not in SOURCE_KINDS:
        raise FormatError(f'{where} の source.kind が正しくありません: {kind!r}')
    _require(manifest, 'options', (dict,), where)
    counts = _require(manifest, 'counts', (dict,), where)
    for key, value in counts.items():
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise FormatError(f'{where} の counts.{key} が0以上の整数ではありません')
    warnings = manifest.get('warnings', [])
    if not isinstance(warnings, list) or not all(isinstance(w, str) for w in warnings):
        raise FormatError(f'{where} の warnings が文字列の配列ではありません')


def validate_group(group: Any) -> None:
    where = GROUP_PATH
    _require(group, 'name', (str,), where)
    configs = _require(group, 'configs', (dict,), where)
    for key, value in configs.items():
        if not isinstance(value, str):
            raise FormatError(f'{where} の configs.{key} が文字列ではありません')
    # 生成ログの連番IDを対応づけるための一覧（省略可）
    for key, fields in (('ai_models', ('ai_model_class', 'ai_model_name')), ('search_engines', ('name',))):
        entries = group.get(key)
        if entries is None:
            continue
        if not isinstance(entries, list):
            raise FormatError(f'{where} の {key} が配列ではありません')
        for index, entry in enumerate(entries):
            item = f'{where} の {key} の {index + 1} 件目'
            _require(entry, 'id', (int,), item)
            for field in fields:
                _require(entry, field, (str,), item, nullable=True)


def validate_users(users: Any) -> None:
    where = USERS_PATH
    if not isinstance(users, list):
        raise FormatError(f'{where} が配列ではありません')
    refs = set()
    owners = 0
    for index, user in enumerate(users):
        item = f'{where} の {index + 1} 件目'
        ref = _require(user, 'ref', (str,), item)
        if not ref or ref in refs:
            raise FormatError(f'{item} の ref が空か重複しています: {ref!r}')
        refs.add(ref)
        if _require(user, 'is_owner', (bool,), item):
            owners += 1
        _require(user, 'username', (str,), item)
        _require(user, 'email', (str,), item)
        _require(user, 'password', (str,), item, nullable=True)
        role = _require(user, 'role', (str,), item)
        if role not in ROLES:
            raise FormatError(f'{item} の role が正しくありません: {role!r}')
        configs = user.get('user_configs', {})
        if not isinstance(configs, dict) or not all(isinstance(v, str) for v in configs.values()):
            raise FormatError(f'{item} の user_configs が正しくありません')
        emails = user.get('emails', [])
        if not isinstance(emails, list):
            raise FormatError(f'{item} の emails が配列ではありません')
        for email in emails:
            _require(email, 'email', (str,), f'{item} の emails')
    if owners != 1:
        raise FormatError(f'{where} のオーナーが1人ではありません（{owners}人）')


def validate_prompts(prompts: Any) -> None:
    where = PROMPTS_PATH
    if not isinstance(prompts, list):
        raise FormatError(f'{where} が配列ではありません')
    identifiers = set()
    for index, prompt in enumerate(prompts):
        item = f'{where} の {index + 1} 件目'
        identifier = _require_uuid(prompt, 'identifier', item)
        if identifier in identifiers:
            raise FormatError(f'{item} の identifier が重複しています: {identifier}')
        identifiers.add(identifier)
        _require(prompt, 'name', (str,), item)
        validate_model_ref(prompt.get('use_model'), f'{item} の use_model')
        validate_model_ref(prompt.get('use_image_model'), f'{item} の use_image_model')
        if prompt.get('knowledge_store') is not None:
            _require_uuid(prompt, 'knowledge_store', item)
        for key in ('examples', 'output_params', 'tools'):
            if not isinstance(prompt.get(key, []), list):
                raise FormatError(f'{item} の {key} が配列ではありません')
        for tool_index, tool in enumerate(prompt.get('tools', [])):
            tool_item = f'{item} のツール {tool_index + 1} 件目'
            _require(tool, 'name', (str,), tool_item)
            if tool.get('invoke_prompt') is not None:
                _require_uuid(tool, 'invoke_prompt', tool_item)
            if not isinstance(tool.get('params', []), list):
                raise FormatError(f'{tool_item} の params が配列ではありません')


def validate_store(store: Any, where: str) -> None:
    """store.json の中身。files のパスがZIPにあるかは reader.py が確かめる。"""
    _require_uuid(store, 'identifier', where)
    _require(store, 'name', (str,), where)
    embedding = store.get('embedding_model')
    validate_model_ref(embedding, f'{where} の embedding_model')
    if embedding is not None:
        _require(embedding, 'dimensions', (int,), f'{where} の embedding_model')
    _require(store, 'has_vectors', (bool,), where)
    documents = _require(store, 'documents', (list,), where)
    identifiers = set()
    for index, document in enumerate(documents):
        item = f'{where} の文書 {index + 1} 件目'
        identifier = _require_uuid(document, 'identifier', item)
        if identifier in identifiers:
            raise FormatError(f'{item} の identifier が重複しています: {identifier}')
        identifiers.add(identifier)
        source_type = _require(document, 'source_type', (str,), item)
        file_path = document.get('file')
        if source_type in FILE_SOURCE_TYPES or source_type in TEXT_SOURCE_TYPES:
            if file_path is not None and not isinstance(file_path, str):
                raise FormatError(f'{item} の file が文字列ではありません')
        elif file_path is not None:
            raise FormatError(f'{item} は {source_type} なので file を持てません')


def validate_vector(record: Any, where: str) -> None:
    _require(record, 'node_id', (str,), where)
    _require(record, 'text', (str,), where)
    _require(record, 'metadata', (dict,), where)
    _require(record, 'embedding_b64', (str,), where)
