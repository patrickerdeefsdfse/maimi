"""Readiness probe for the shared ledger and order originals on each replica."""
import os
import socket
from pathlib import Path

import psycopg


def main():
    with socket.create_connection(("127.0.0.1", 8765), timeout=2):
        pass
    with psycopg.connect(os.environ["ORDER_STATE_DATABASE_URL"], connect_timeout=3) as db:
        ok = db.execute("""SELECT version=1 AND NOT pg_is_in_recovery()
                           FROM maimi_orders.schema_version WHERE singleton""").fetchone()
        if ok != (True,):
            raise RuntimeError("Order ledger is not ready")
    originals = Path(os.environ["ORDER_DATA_DIR"]) / "documents"
    if not originals.is_mount():
        raise RuntimeError("Shared originals volume is not mounted")
    # Check read access without generating ever-changing artifacts for backup or migration.
    with os.scandir(originals) as items:
        next(items, None)
    if not os.access(originals, os.W_OK):
        raise RuntimeError("Shared originals volume is not writable")


if __name__ == "__main__":
    main()
