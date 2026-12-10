"""Company-wide PostgreSQL order ledger, scoped by the same authenticated conversation keys."""
from contextlib import contextmanager
import os

from .cloud_store import CloudStore
from .store import digest


class QuerySession:
    """The order domain uses positional ? parameters in its static SQL statements."""
    def __init__(self, conn):
        self.conn = conn

    def execute(self, query, args=()):
        return self.conn.execute(query.replace("?", "%s"), args)

    def executemany(self, query, rows):
        with self.conn.cursor() as cursor:
            cursor.executemany(query.replace("?", "%s"), rows)


class PostgresCloudStore(CloudStore):
    @classmethod
    def from_env(cls):
        dsn = os.environ.get("ORDER_STATE_DATABASE_URL")
        if not dsn:
            raise ValueError("订单 PostgreSQL 连接尚未配置。")
        return cls(dsn)

    def __init__(self, dsn):
        from psycopg_pool import ConnectionPool

        self.scope = ("", "")
        # One pool per application process. Conversation views are shallow copies;
        # only the owning application closes the shared pool.
        self.pool = ConnectionPool(
            dsn, min_size=1, max_size=4, max_waiting=32, timeout=10,
            max_idle=60, max_lifetime=900, reconnect_timeout=10,
            kwargs={"connect_timeout":5, "application_name":"maimi-sales-orders",
                    "options":"-c search_path=pg_catalog,maimi_orders -c lock_timeout=15000 -c idle_in_transaction_session_timeout=60000"},
            check=ConnectionPool.check_connection, open=False,
        )
        self.pool.open()
        try:
            with self.connect() as db:
                version = db.execute("SELECT version FROM schema_version WHERE singleton").fetchone()
                if version != (1,):
                    raise RuntimeError("订单状态库版本不匹配。")
        except BaseException:
            self.pool.close()
            raise

    def close(self):
        self.pool.close()

    @contextmanager
    def connect(self):
        # Checkout commits or rolls back before the connection is reused.
        with self.pool.connection() as conn:
            yield QuerySession(conn)

    @staticmethod
    def lock(db, *scope):
        # The lock is cluster-wide and released by commit or rollback, including on pod exit.
        # Different batches and different customer/day sequences can proceed concurrently.
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(?,0))", (digest(["maimi-orders", *scope]),))

    @staticmethod
    def needs_schema(db):
        return False
