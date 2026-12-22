"""Move a database into a private host once, without opening that database to the internet.

run.py calls this before starting. It does nothing unless LOAD_COPY_ID and LOAD_COPY_SQL (a gzipped,
base64 `pg_dump --inserts`) are set, and each LOAD_COPY_ID is applied only once.

It REPLACES everything in the target database, in one transaction. Delete both variables afterwards.
"""
import base64
import gzip
import logging
import os

import psycopg

from .config import get_settings

log = logging.getLogger("wallet.load_copy")


def run() -> bool:
    copy_id, packed = os.getenv("LOAD_COPY_ID", ""), os.getenv("LOAD_COPY_SQL", "")
    if not copy_id or not packed:
        return False
    sql = gzip.decompress(base64.b64decode(packed)).decode()
    sql = "\n".join(line for line in sql.splitlines() if not line.startswith("\\"))  # psql-only commands
    url = get_settings().database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(url) as conn:  # commits on success, rolls back on any error
        conn.execute("CREATE SCHEMA IF NOT EXISTS load_copy")
        conn.execute("CREATE TABLE IF NOT EXISTS load_copy.done (id text PRIMARY KEY, at timestamptz DEFAULT now())")
        if conn.execute("SELECT 1 FROM load_copy.done WHERE id = %s", (copy_id,)).fetchone():
            log.warning("Copy %s was already loaded. Delete LOAD_COPY_ID and LOAD_COPY_SQL.", copy_id)
            return False
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
        conn.execute(sql)
        conn.execute("INSERT INTO load_copy.done (id) VALUES (%s)", (copy_id,))
    log.warning("Loaded copy %s", copy_id)
    return True
