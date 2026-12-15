"""generation_logsへのアクセスをこのモジュールに集約する。

読み書きの実体は gen2go_platform.kvstore.generation_log_store.GenerationLogStore
にあり、このモジュールはDjango固有の配線（SQLAlchemy Engineの構築）だけを担う。

SQLAlchemy Engineは、Django自身が管理する既存のpsycopg2コネクション
（`django.db.connection`）をラップして作る（`creator=`）。新たなコネクションプールを
別途持たず、Djangoのトランザクション境界（`transaction.atomic()`等）がそのまま
有効な状態を保つための選択。
"""

from django.db import connection

from gen2go_platform.kvstore.generation_log_store import GenerationLogStore


def _build_postgres_engine():
    from sqlalchemy import create_engine

    # Django自身が開いている接続をそのまま使い回す（新規プールを作らない）。
    # `connection.connection`はDjangoが遅延接続する仕組みのため、初回アクセス時に
    # 接続を強制するには一度 `connection.ensure_connection()` を呼ぶ必要がある。
    connection.ensure_connection()
    return create_engine('postgresql://', creator=lambda: connection.connection)


def get_generation_log_store() -> GenerationLogStore:
    engine = _build_postgres_engine()
    return GenerationLogStore(db_session_factory=lambda: _EngineSession(engine))


class _EngineSession:
    """GenerationLogStoreが要求する
    `execute()`/`commit()`/`rollback()`/`close()` を持つSession風オブジェクトを、
    SQLAlchemy Engineの単発コネクションでエミュレートする薄いラッパー。

    gen2go-api/gen2go-batchは`sessionmaker`が返す本物のSQLAlchemy Sessionを
    そのまま`db_session_factory`として渡せるが、gen2go(Django)はORMとして
    SQLAlchemyを使っておらずSessionを持たないため、Engineから都度
    コネクションを取得するだけの最小限の代替を用意する。
    """

    def __init__(self, engine):
        self._engine = engine
        self._conn = engine.connect()

    def execute(self, *args, **kwargs):
        return self._conn.execute(*args, **kwargs)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()
