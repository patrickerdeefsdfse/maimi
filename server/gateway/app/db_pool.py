"""Per-process pool for short gateway transactions."""
import os
import threading

from psycopg import Connection, pq
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


_mutex = threading.Lock()
_pool = None
_pool_dsn = None
_fence_pool = None
_fence_pool_dsn = None


def _settings(dsn):
    kwargs = dict(connect_timeout=5, row_factory=dict_row, prepare_threshold=None)
    params = conninfo_to_dict(dsn)
    peer_list = params.get("hostaddr") or params.get("host", "")
    if pq.version() >= 160000 and "," in peer_list and "load_balance_hosts" not in params:
        kwargs["load_balance_hosts"] = "random"
    return kwargs


def _dsn():
    value = os.getenv("DATABASE_URL", "").strip()
    if not value:
        raise RuntimeError("DATABASE_URL is not configured")
    return value


def dedicated():
    """Session-level locks and long-lived batch workers own and close a connection."""
    dsn = _dsn()
    return Connection.connect(dsn, **_settings(dsn))


def _configure(conn, *, reset=False):
    # In autocommit so the caller can still start a read-only / repeatable-read
    # transaction as its first statement. Keep existing operator limits intact.
    conn.autocommit = True
    try:
        if reset:
            conn.execute("DISCARD ALL")
        conn.execute("""
            SELECT CASE WHEN current_setting('statement_timeout')='0'
                        THEN set_config('statement_timeout','30s',false) END,
                   CASE WHEN current_setting('lock_timeout')='0'
                        THEN set_config('lock_timeout','5s',false) END
        """)
    finally:
        conn.autocommit = False


def _reset(conn):
    # Clear all previous session state, then restore the short-query defaults.
    _configure(conn, reset=True)


def transaction(*, timeout=None):
    global _pool, _pool_dsn
    dsn = _dsn()
    with _mutex:
        if _pool is None or dsn != _pool_dsn:
            previous = _pool
            _pool = ConnectionPool(
                dsn, kwargs=_settings(dsn), min_size=0, max_size=10, max_waiting=64,
                timeout=6, max_lifetime=900, max_idle=120, reconnect_timeout=12,
                name="maimi-gateway", configure=_configure, reset=_reset, check=ConnectionPool.check_connection,
                open=False,
            )
            _pool.open()
            _pool_dsn = dsn
            if previous is not None:
                previous.close()
        pool = _pool
    return pool.connection(timeout=timeout)


def fence_transaction(*, timeout=None):
    """Dedicated pool for Redis security-fence watermarks so nested grant_lock + SecureRedis never self-deadlocks."""
    global _fence_pool, _fence_pool_dsn
    dsn = _dsn()
    with _mutex:
        if _fence_pool is None or dsn != _fence_pool_dsn:
            previous = _fence_pool
            _fence_pool = ConnectionPool(
                dsn, kwargs=_settings(dsn), min_size=0, max_size=4, max_waiting=64,
                timeout=6, max_lifetime=900, max_idle=120, reconnect_timeout=12,
                name="maimi-redis-fence", configure=_configure, reset=_reset, check=ConnectionPool.check_connection,
                open=False,
            )
            _fence_pool.open()
            _fence_pool_dsn = dsn
            if previous is not None:
                previous.close()
        pool = _fence_pool
    return pool.connection(timeout=timeout)


def shutdown():
    global _pool, _pool_dsn, _fence_pool, _fence_pool_dsn
    with _mutex:
        pool, _pool, _pool_dsn = _pool, None, None
        fence, _fence_pool, _fence_pool_dsn = _fence_pool, None, None
    if pool is not None:
        pool.close()
    if fence is not None:
        fence.close()
