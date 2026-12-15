"""message_histories テーブルの会話履歴アクセス（PostgreSQL）。

実装方針: langchain_community.chat_message_histories.SQLChatMessageHistory
+ カスタム BaseMessageConverter（新規依存不要、複合キー対応）。

次の2点はSQLChatMessageHistoryが標準で持たないため、この関数側で補う:

- history_size: `SQLChatMessageHistory.messages`は全件取得のため、
  `_BoundedChatMessageHistory`で直近history_size件にスライスする
  （1セッションのメッセージ数は90日の保持期限で有界なので、全件取得後の
  スライスでも性能上の懸念は小さい）。
- 90日の保持期限: core/batch-dispatcherの削除ジョブ
  （message_history_cleanup_worker.py）が
  `DELETE ... WHERE created_at < now() - interval '90 days'`を実行する。

複合キー対応: SQLChatMessageHistoryの`session_id_field_name`は単一カラム
だけを絞り込みに使う設計のため、`prompt_identifier`と`session_id`を
`::`で連結した複合キー文字列を実際の`session_id`引数として渡し、
専用カラム（composite_key）で絞り込む。可読性・将来のクエリのために
`prompt_identifier`/`session_id`も別カラムとして保持するが、絞り込みには
使わない（`_PostgresMessageConverter`参照）。
"""

from __future__ import annotations

import json
from typing import Any, List, Optional, Sequence


DEFAULT_TABLE_NAME = 'message_histories'
DEFAULT_HISTORY_SIZE = 20


def _compound_session_key(prompt_identifier: str, session_id: str) -> str:
    return f'{prompt_identifier}::{session_id}'


class _PostgresMessageConverter:
    """message_historiesテーブル用のBaseMessageConverter実装（1メッセージ1行）。

    SQLAlchemyモデルはgen2go/app/console/migrations/
    0076_message_histories_table.py が作るテーブル定義と一致させている。
    テーブルが未作成の場合はSQLChatMessageHistory側が
    `CREATE TABLE IF NOT EXISTS`相当（`metadata.create_all`）で自動作成する
    ため、マイグレーション未適用のローカル開発でも動作する。
    """

    def __init__(self, table_name: str):
        from sqlalchemy import Column, DateTime, Integer, Text, func
        from sqlalchemy.orm import declarative_base

        Base = declarative_base()

        class Message(Base):
            __tablename__ = table_name
            # langchain_communityのDefaultMessageConverter（create_message_model）
            # と同じくIntegerを使う。SQLite（テスト時）ではINTEGER PRIMARY KEYの
            # みがrowidエイリアスとして自動採番される制約があり、BigIntegerだと
            # 採番されない。PostgreSQLではマイグレーションがBIGSERIALで先にテーブルを
            # 作成済みのため実害はない（create_all()はcheckfirst=Trueでテーブル
            # 存在時は何もしない）。
            id = Column(Integer, primary_key=True)
            composite_key = Column(Text, nullable=False, index=True)
            prompt_identifier = Column(Text, nullable=False)
            session_id = Column(Text, nullable=False)
            message = Column(Text, nullable=False)
            created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

        self.model_class = Message

    def from_sql_model(self, sql_message: Any) -> Any:
        from langchain_core.messages import messages_from_dict

        return messages_from_dict([json.loads(sql_message.message)])[0]

    def to_sql_model(self, message: Any, session_id: str) -> Any:
        from langchain_core.messages import message_to_dict

        # ここでの `session_id` は SQLChatMessageHistory の契約上の引数名だが、
        # 実際には get_chat_message_history() が渡した複合キー文字列が入る。
        prompt_identifier, _, real_session_id = session_id.partition('::')
        return self.model_class(
            composite_key=session_id,
            prompt_identifier=prompt_identifier,
            session_id=real_session_id,
            message=json.dumps(message_to_dict(message)),
        )

    def get_sql_model_class(self) -> Any:
        return self.model_class


class _BoundedChatMessageHistory:
    """SQLChatMessageHistoryをラップし、`.messages`を直近history_size件に
    スライスする。呼び出し側5箇所が実際に使うサブセット
    （messages / add_message / add_user_message / add_ai_message / clear）
    のみを委譲する薄いプロキシ。
    """

    def __init__(self, inner: Any, history_size: Optional[int]):
        self._inner = inner
        self._history_size = history_size

    @property
    def messages(self) -> List[Any]:
        msgs = self._inner.messages
        if self._history_size and len(msgs) > self._history_size:
            return msgs[-self._history_size:]
        return msgs

    def add_message(self, message: Any) -> None:
        self._inner.add_message(message)

    def add_messages(self, messages: Sequence[Any]) -> None:
        self._inner.add_messages(messages)

    def add_user_message(self, message: Any) -> None:
        self._inner.add_user_message(message)

    def add_ai_message(self, message: Any) -> None:
        self._inner.add_ai_message(message)

    def clear(self) -> None:
        self._inner.clear()


def get_chat_message_history(
    prompt_identifier: str,
    session_id: str,
    history_size: int = DEFAULT_HISTORY_SIZE,
    *,
    db_engine: Any,
    table_name: str = DEFAULT_TABLE_NAME,
) -> Any:
    """PostgreSQL版の会話履歴オブジェクトを返す。

    戻り値は langchain_core.chat_history.BaseChatMessageHistory 互換の
    `.messages`/`.add_message()`/`.add_user_message()`/`.add_ai_message()`/
    `.clear()` を持つオブジェクト。

    Args:
        prompt_identifier: Gen2Goのプロンプト識別子。
        session_id: セッションID。
        history_size: 取得する直近メッセージ数（全件取得後にスライスする）。
        db_engine: SQLAlchemy Engine（またはSQLChatMessageHistoryが受け付ける
            接続文字列/AsyncEngine）。
        table_name: テーブル名（既定 'message_histories'）。

    Raises:
        ValueError: db_engineが未指定。
    """
    if db_engine is None:
        raise ValueError('db_engine の指定が必須です。')

    from langchain_community.chat_message_histories import SQLChatMessageHistory

    converter = _PostgresMessageConverter(table_name)
    inner = SQLChatMessageHistory(
        session_id=_compound_session_key(str(prompt_identifier), session_id),
        table_name=table_name,
        session_id_field_name='composite_key',
        custom_message_converter=converter,
        connection=db_engine,
    )
    return _BoundedChatMessageHistory(inner, history_size=history_size)
