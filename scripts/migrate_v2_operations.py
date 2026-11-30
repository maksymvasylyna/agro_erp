"""One-time additive PostgreSQL V2 schema migration for the production entrypoint.

Requires an operator-set one-time flag AND the V2 activation/target guards.
Operates only on the expected production database, with a transaction-wide
advisory lock. No dump, credential, destructive DML or implicit data import.
"""
import os
from pathlib import Path

import psycopg

from scripts.v2_migration_preflight import preflight

MIGRATION_FLAG = "AGROERP_V2_MIGRATION_ONCE"
MIGRATION_TOKEN = "APPLY_V2_PG17_OPERATIONS_20261130_VERIFIED_BACKUP"
EXPECTED_DATABASE = "agro_erp_db"
SQL_FILE = Path(__file__).resolve().parents[1] / "migrations" / "20261130_v2_operations_postgres.sql"


def run_once():
    if os.environ.get(MIGRATION_FLAG) != MIGRATION_TOKEN:
        return {"status": "not_requested"}

    # Render connection values may include a trailing newline; never log DSNs.
    url = (os.environ.get("RENDER_DATABASE_URL") or os.environ.get("DATABASE_URL") or "").strip()
    if not url or not url.startswith(("postgresql://", "postgres://", "postgresql+psycopg://")):
        raise RuntimeError("V2 migration needs the already configured PostgreSQL URL.")
    if url.startswith("postgresql+psycopg://"):
        url = url.replace("postgresql+psycopg://", "postgresql://", 1)

    sql = SQL_FILE.read_text(encoding="utf-8")
    with psycopg.connect(url, connect_timeout=12) as conn:
        # psycopg's context manager commits on success or rolls back on error.
        # An advisory transaction lock serializes concurrent startup workers.
        with conn.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '20s'")
            cur.execute("SET LOCAL statement_timeout = '120s'")
            cur.execute("SELECT pg_advisory_xact_lock(381525, 20261130)")
            cur.execute("SELECT current_database()")
            if cur.fetchone()[0] != EXPECTED_DATABASE:
                raise RuntimeError("Refusing V2 migration on any other database.")
            before = preflight(conn)
            if before["v2_schema"] == "present":
                return {
                    "status": "already_applied",
                    "plans": before["plans"],
                    "legacy_treatments": before["legacy_treatment_lines"],
                }
            if not before["ready_for_reviewed_migration"]:
                raise RuntimeError("V2 migration preflight failed, schema not modified.")

            # No bound parameters: simple-query protocol permits the reviewed
            # SQL file (including DO block) as one transactional operation.
            cur.execute(sql, prepare=False)
            after = preflight(conn)
            if (after["v2_schema"] != "present"
                    or not after["plans_unique_constraint"]
                    or after["plans"] != before["plans"]
                    or after["legacy_treatment_lines"] != before["legacy_treatment_lines"]
                    or after["fields"] != before["fields"]
                    or after["seeds"] != before["seeds"]
                    or after["products"] != before["products"]):
                raise RuntimeError("Post-migration verification failed; rolling back.")
    return {
        "status": "applied",
        "plans": after["plans"],
        "legacy_treatments": after["legacy_treatment_lines"],
        "fields": after["fields"],
    }


if __name__ == "__main__":
    import json
    print(json.dumps(run_once(), sort_keys=True))
