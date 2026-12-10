"""Copy a quiesced SQLite ledger once and verify every row in the same PG transaction.

Originals and exports remain in their separate volume at the same absolute paths.
The target schema must be created first. A failed verification aborts the entire copy.
"""
import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import psycopg
from psycopg import sql


TABLES = {
    "records": ("id revision data", "id"),
    "scopes": ("id employee conversation next_check", "id"),
    "audit": ("id record_id at event data", "id"),
    "submissions": ("business_key record_id state data", "business_key"),
    "sales_po_reservations": ("account day seq rid", "account day seq"),
    "order_batch_inputs": ("employee conversation batch idx total source_key fragments", "employee conversation batch idx"),
    "order_batch_receipts": ("employee conversation batch receipt", "employee conversation batch"),
}
BASE_TABLES = {"records", "scopes", "audit", "submissions"}


def migrate(source, dsn, *, verify_only=False):
    counts = {}
    source = Path(source).resolve(strict=True)
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as old:
        old.execute("BEGIN")
        tables = {name for name, in old.execute("SELECT name FROM sqlite_master WHERE type='table'") if not name.startswith("sqlite_")}
        if not BASE_TABLES <= tables or tables - TABLES.keys():
            raise ValueError("Unexpected source order schema")
        with psycopg.connect(dsn, connect_timeout=5, options="-c search_path=pg_catalog,maimi_orders") as new:
            new.execute("SELECT pg_advisory_xact_lock(hashtext('maimi-orders-state-migration'))")
            for name, (fields, primary) in TABLES.items():
                keys, columns = primary.split(), fields.split()
                table = sql.Identifier("maimi_orders", name)
                names = sql.SQL(",").join(map(sql.Identifier, columns))
                before = new.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()[0]
                if not verify_only and before:
                    raise ValueError("Destination must be empty")
                if name not in tables:
                    if before: raise ValueError("Unexpected destination rows")
                    counts[name] = 0
                    continue
                source_cols = {row[1] for row in old.execute("PRAGMA table_info(" + name + ")")}
                if source_cols != set(columns):
                    raise ValueError("Source column layout changed")
                selection = "SELECT " + ",".join(columns) + " FROM " + name
                if not verify_only:
                    with new.cursor() as cursor, cursor.copy(sql.SQL("COPY {} ({}) FROM STDIN").format(table,names)) as target:
                        for row in old.execute(selection): target.write_row(row)
                n = 0
                predicate = sql.SQL(" AND ").join(sql.SQL("{}=%s").format(sql.Identifier(k)) for k in keys)
                statement = sql.SQL("SELECT {} FROM {} WHERE {}").format(names,table,predicate)
                for row in old.execute(selection):
                    values = tuple(row[columns.index(k)] for k in keys)
                    if new.execute(statement, values).fetchone() != row:
                        raise ValueError("Order content verification failed")
                    n += 1
                if new.execute(sql.SQL("SELECT count(*) FROM {}").format(table)).fetchone()[0] != n:
                    raise ValueError("Order count verification failed")
                counts[name] = n
            if not verify_only:
                new.execute("SELECT setval(pg_get_serial_sequence('maimi_orders.audit','id'), COALESCE(max(id),1), max(id) IS NOT NULL) FROM maimi_orders.audit")
    return counts


if __name__ == "__main__":
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite", type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    print(json.dumps(migrate(args.sqlite, os.environ["ORDER_STATE_DATABASE_URL"], verify_only=args.verify_only)))
