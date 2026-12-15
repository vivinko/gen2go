"""gen2go_platform.kvstore.chat_message_history.get_chat_message_history のテスト。"""

import pytest

from gen2go_platform.kvstore.chat_message_history import get_chat_message_history


def _sqlite_engine():
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    # インメモリSQLiteを複数コネクションで共有する（テスト用の標準パターン）。
    return create_engine(
        'sqlite:///:memory:',
        connect_args={'check_same_thread': False},
        poolclass=StaticPool,
    )


def test_requires_db_engine():
    with pytest.raises(ValueError):
        get_chat_message_history('prompt-1', 'session-1', db_engine=None)


def test_roundtrips_messages():
    from langchain_core.messages import AIMessage, HumanMessage

    engine = _sqlite_engine()

    history = get_chat_message_history(
        'prompt-1',
        'session-1',
        table_name='message_histories_test',
        db_engine=engine,
    )
    assert history.messages == []

    history.add_user_message('hello')
    history.add_ai_message('hi there')

    messages = history.messages
    assert [type(m) for m in messages] == [HumanMessage, AIMessage]
    assert messages[0].content == 'hello'
    assert messages[1].content == 'hi there'


def test_isolates_sessions_by_composite_key():
    engine = _sqlite_engine()

    history_a = get_chat_message_history('prompt-A', 'session-1', table_name='mh_isolate', db_engine=engine)
    history_b = get_chat_message_history('prompt-B', 'session-1', table_name='mh_isolate', db_engine=engine)

    history_a.add_user_message('from prompt A')
    history_b.add_user_message('from prompt B')

    assert [m.content for m in history_a.messages] == ['from prompt A']
    assert [m.content for m in history_b.messages] == ['from prompt B']


def test_history_size_slices_on_read_only():
    engine = _sqlite_engine()

    history = get_chat_message_history(
        'prompt-1', 'session-1', history_size=2, table_name='mh_slice', db_engine=engine
    )
    for i in range(5):
        history.add_user_message(f'message {i}')

    sliced = history.messages
    assert [m.content for m in sliced] == ['message 3', 'message 4']

    # history_sizeは読み取り側の絞り込みのみで、保存側は全件保持している
    # ことを確認する。
    unbounded = get_chat_message_history(
        'prompt-1', 'session-1', history_size=None, table_name='mh_slice', db_engine=engine
    )
    assert len(unbounded.messages) == 5


def test_clear_removes_messages():
    engine = _sqlite_engine()

    history = get_chat_message_history('prompt-1', 'session-1', table_name='mh_clear', db_engine=engine)
    history.add_user_message('hello')
    assert len(history.messages) == 1

    history.clear()
    assert history.messages == []
