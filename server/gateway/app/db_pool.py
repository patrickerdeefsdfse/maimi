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


def _reset(conn):
    # Reset committed session settings, prepared statements, temp objects and locks
    # before making the physical connection available to another employee.
    conn.autocommit = True
    try:
        conn.execute("DISCARD ALL")
    finally:
        conn.autocommit = False


def transaction():
    global _pool, _pool_dsn
    dsn = _dsn()
    with _mutex:
        if _pool is None or dsn != _pool_dsn:
            previous = _pool
            _pool = ConnectionPool(
                dsn, kwargs=_settings(dsn), min_size=0, max_size=12, max_waiting=64,
                timeout=6, max_lifetime=900, max_idle=120, reconnect_timeout=12,
                name="maimi-gateway", reset=_reset, check=ConnectionPool.check_connection,
                open=False,
            )
            _pool.open()
            _pool_dsn = dsn
            if previous is not None:
                previous.close()
        pool = _pool
    return pool.connection()


def shutdown():
    global _pool, _pool_dsn
    with _mutex:
        pool, _pool, _pool_dsn = _pool, None, None
    if pool is not None:
        pool.close()
