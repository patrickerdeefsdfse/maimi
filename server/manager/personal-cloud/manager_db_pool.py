"""Bounded pool for an individual manager's short queries. Ownership-lock operations
retain a separate physical connection throughout the owner's operation."""
import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool


def postgres_settings(dsn):
    kwargs = dict(autocommit=True, row_factory=dict_row, connect_timeout=5,
                  prepare_threshold=None, options="-c statement_timeout=15000 -c lock_timeout=8000")
    params = conninfo_to_dict(dsn)
    peer_list = params.get("hostaddr") or params.get("host", "")
    if psycopg.pq.version() >= 160000 and "," in peer_list and "load_balance_hosts" not in params:
        kwargs["load_balance_hosts"] = "random"
    return kwargs


async def _reset(conn):
    await conn.execute("DISCARD ALL")


def new_query_pool(dsn):
    return AsyncConnectionPool(
        dsn, kwargs=postgres_settings(dsn), open=False, min_size=0, max_size=6,
        max_waiting=32, timeout=6, max_lifetime=900, max_idle=120,
        reconnect_timeout=12, check=AsyncConnectionPool.check_connection,
        reset=_reset, name="maimi-manager-read",
    )
