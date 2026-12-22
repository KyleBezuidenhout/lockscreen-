"""Move a database into a private host once, without opening that database to the internet.

run.py calls this before starting. It does nothing unless LOAD_COPY_ID and LOAD_COPY_SQL (a gzipped,
base64 `pg_dump --inserts`) are set, and each LOAD_COPY_ID is applied only once.

Uploaded images travel the same way: LOAD_COPY_FILES_1, _2, ... joined together are a base64 tar.gz of
STORAGE_DIR/assets, split up because hosts limit the size of one variable.

It REPLACES everything in the target database, in one transaction. Delete every LOAD_COPY_ variable
afterwards. scripts/copy_to_railway.sh does all of this.
"""
import base64
import gzip
import io
import logging
import os
import tarfile

import psycopg

from .config import get_settings

log = logging.getLogger("wallet.load_copy")


def _files() -> int:
    parts, i = [], 1
    while part := os.getenv(f"LOAD_COPY_FILES_{i}"):
        parts.append(part)
        i += 1
    if not parts:
        return 0
    target = get_settings().storage_dir / "assets"
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode("".join(parts))), mode="r:gz") as tar:
        members = [m for m in tar.getmembers() if m.isfile()]
        tar.extractall(target, members=members, filter="data")
    return len(members)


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
            log.warning("Copy %s was already loaded. Delete the LOAD_COPY_ variables.", copy_id)
            return False
        files = _files()  # unpacked before the commit, so a bad archive leaves the database as it was
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
        conn.execute(sql)
        conn.execute("INSERT INTO load_copy.done (id) VALUES (%s)", (copy_id,))
    log.warning("Loaded copy %s and %s images", copy_id, files)
    return True
