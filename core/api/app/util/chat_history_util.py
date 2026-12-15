"""gen2go_platform.kvstore.chat_message_history.get_chat_message_history の
薄いラッパー。

実体は gen2go_platform にある。このファイルは、core/apiの
`database.engine`を渡す役割だけを持つ。
"""

from __future__ import annotations

from typing import Any

from gen2go_platform.kvstore.chat_message_history import (
    get_chat_message_history as _get_chat_message_history,
)

from database import engine

__all__ = ['get_chat_message_history']


def get_chat_message_history(prompt_identifier: Any, session_id: str, history_size: int = 20) -> Any:
    return _get_chat_message_history(
        str(prompt_identifier),
        session_id,
        history_size,
        db_engine=engine,
    )
