"""Persist and periodically replace a complete, read-only Oracle customer directory."""
import asyncio
import hashlib
import json
import logging
import os
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path

from .rules import normalize_name


ACTIVE_CUSTOMERS = """
select s.account_number, h.party_name
from hz_cust_accounts s join hz_parties h on h.party_id=s.party_id
where h.status='A' and s.status='A'
"""
REFRESH_SECONDS = 6 * 60 * 60
RETRY_SECONDS = 300


class CustomerDirectory:
    def __init__(self, path, gateway):
        self.path = Path(path).resolve()
        self.gateway = gateway

    @classmethod
    def configured(cls, root, gateway):
        target = gateway.target_status()
        if not target["target_matches"] or target["missing_configuration"]:
            return None
        scope = [target["environment"], target["expected_target"], gateway.settings.db_user]
        key = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
        return cls(root / "customer-directory" / key / "names.sqlite3", gateway)

    def shortlist(self, query, account):
        """Return None while the snapshot is unavailable; an empty search is a valid result."""
        from .sales_reference import _stem

        try:
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
                if account:
                    rows = db.execute("select account,name from customers where account=? order by name", (account,))
                else:
                    stem = _stem(query)
                    grams = sorted({stem[i:i+2] for i in range(len(stem)-1)})
                    if not grams:
                        return []
                    params = ",".join("?" for _ in grams)
                    rows = db.execute(f"""
                        select c.account,c.name from customer_grams g join customers c on c.id=g.customer_id
                         where g.gram in ({params}) group by c.id
                         order by (c.full_name=?) desc, (instr(c.stem,?)>0) desc,
                                  count(*) desc, length(c.stem),c.name,c.account limit 96
                    """, (*grams, normalize_name(query).casefold(), stem))
                return [{"account_number":num,"name":name} for num,name in rows]
        except sqlite3.Error:
            return None

    def refresh(self):
        from .sales_reference import _stem

        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with closing(sqlite3.connect(self.path.with_suffix(".lock"), timeout=0)) as gate:
            # Release the interprocess writer lock even if a replica is killed.
            try:
                gate.execute("begin immediate")
            except sqlite3.OperationalError as error:
                if getattr(error,"sqlite_errorcode",None) in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
                    return RETRY_SECONDS
                raise
            if self.path.is_file():
                remaining = self.path.stat().st_mtime + REFRESH_SECONDS - time.time()
                if remaining > 0:
                    return min(remaining, REFRESH_SECONDS)

            # A killed writer can leave an unpublished temporary database.
            for old in self.path.parent.glob(".refresh-*.sqlite3*"):
                old.unlink(missing_ok=True)
            handle, filename = tempfile.mkstemp(prefix=".refresh-", suffix=".sqlite3", dir=self.path.parent)
            os.close(handle)
            staging = Path(filename)
            try:
                with closing(sqlite3.connect(staging)) as db, self.gateway.connect() as conn, conn.cursor() as cur:
                    db.executescript("""
                        create table customers(id integer primary key,account text not null,name text not null,
                                               full_name text not null,stem text not null);
                        create table customer_grams(gram text,customer_id integer,
                                                   primary key(gram,customer_id)) without rowid;
                    """)
                    conn.call_timeout = 15000
                    cur.arraysize = 1000
                    cur.execute("set transaction read only")
                    cur.execute(ACTIVE_CUSTOMERS)
                    count = 0
                    while batch := cur.fetchmany(1000):
                        customers, grams = [], []
                        for account, name in batch:
                            if account is None or not str(name or "").strip():
                                continue
                            count += 1
                            name = str(name)
                            stem = _stem(name)
                            customers.append((count, str(account), name, normalize_name(name).casefold(), stem))
                            grams.extend((gram, count) for gram in {stem[i:i+2] for i in range(len(stem)-1)})
                        db.executemany("insert into customers values(?,?,?,?,?)", customers)
                        db.executemany("insert into customer_grams values(?,?)", grams)
                    if not count:
                        raise ValueError("Oracle customer directory has no usable accounts")
                    db.execute("create index customer_account on customers(account)")
                    db.commit()
                os.replace(staging, self.path)
                logging.getLogger("uvicorn.error").info("sales_customer_directory refreshed rows=%d", count)
                return REFRESH_SECONDS
            finally:
                staging.unlink(missing_ok=True)

    async def run(self):
        while True:
            try:
                delay = await asyncio.to_thread(self.refresh)
            except Exception:
                logging.getLogger("uvicorn.error").warning("sales_customer_directory refresh_failed")
                delay = RETRY_SECONDS
            await asyncio.sleep(delay)
