"""One-time operator-authorized seed-unit normalization, no plan edits."""
import json
import os
from collections import Counter

from flask import current_app
from sqlalchemy import text

from extensions import db

FLAG = "AGROERP_SEED_UNITS_ONCE"
TOKEN = "APPLY_SEED_CATEGORY_UNITS_20261202"
KEY = "seed_category_units_20261202_v1"
CATEGORY_UNITS = {
    "Насіння кукурудзи": "п.од.",
    "Насіння соняшнику": "п.од.",
    "Насіння ріпаку озимого": "п.од.",
    "Насіння ріпаку": "п.од.",
    "Насіння пшениці": "т",
    "Насіння пшениці озимої": "т",
    "Насіння ячменю": "т",
    "Насіння гороху": "т",
}


def build_updates(rows, units):
    if set(units) != {"п.од.", "т"} or len(set(units.values())) != 2:
        raise ValueError("Both existing canonical seed units must be unique.")
    changes = []
    counts = Counter()
    for row in rows:
        unit = CATEGORY_UNITS.get(row["category"])
        if unit is None:
            continue
        counts[unit] += 1
        if row["packaging_unit_id"] != units[unit]:
            changes.append({"id": row["id"], "old_unit": row["packaging_unit_id"],
                            "new_unit": units[unit]})
    return changes, dict(counts)


def run_once():
    if os.environ.get(FLAG) != TOKEN:
        return {"status": "not_requested"}
    if not current_app.config.get("AGROERP_V2_PRODUCTION_ENABLED") or db.engine.dialect.name != "postgresql":
        return {"status": "wrong_environment"}
    try:
        with db.engine.begin() as conn:
            if conn.execute(text("SELECT current_database()")).scalar_one() != "agro_erp_db":
                raise RuntimeError("Unexpected database.")
            conn.execute(text("SET LOCAL lock_timeout = '15s'"))
            conn.execute(text("SELECT pg_advisory_xact_lock(381554, 20261202)"))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS public.agroerp_seed_unit_audit (
                    operation_key text PRIMARY KEY,
                    executed_at timestamptz NOT NULL DEFAULT current_timestamp,
                    updated_count integer NOT NULL,
                    before_snapshot jsonb NOT NULL
                )
            """))
            if conn.execute(text("SELECT EXISTS (SELECT 1 FROM public.agroerp_seed_unit_audit WHERE operation_key=:key)"),
                            {"key": KEY}).scalar_one():
                return {"status": "already_applied"}
            unit_rows = conn.execute(text("SELECT id, name FROM public.units WHERE name IN ('п.од.', 'т')")).mappings().all()
            if len(unit_rows) != 2:
                raise ValueError("Canonical units are absent or duplicated.")
            units = {row["name"]: row["id"] for row in unit_rows}
            rows = conn.execute(text("""
                SELECT s.id, s.packaging_unit_id, c.name AS category
                FROM public.seeds s LEFT JOIN public.categories c ON c.id=s.category_id
                ORDER BY s.id FOR UPDATE OF s
            """)).mappings().all()
            changes, counts = build_updates(rows, units)
            # Exact production baseline reviewed with operator; never infer
            # a new category, or silently rewrite units in an altered catalog.
            if len(rows) != 126 or counts != {"п.од.": 99, "т": 27}:
                raise ValueError(f"Seed catalog baseline changed: {len(rows)}, {counts}")
            if conn.execute(text("SELECT count(*) FROM public.plan_operation_materials WHERE seed_id IS NOT NULL")).scalar_one():
                raise ValueError("Seed plan lines exist; review historical units before migration.")
            for change in changes:
                if conn.execute(text("""
                    UPDATE public.seeds SET packaging_unit_id=:new_unit
                    WHERE id=:id AND packaging_unit_id IS NOT DISTINCT FROM :old_unit
                """), change).rowcount != 1:
                    raise RuntimeError("Concurrent seed unit modification.")
            verified = conn.execute(text("""
                SELECT s.id, s.packaging_unit_id, c.name AS category
                FROM public.seeds s LEFT JOIN public.categories c ON c.id=s.category_id
            """)).mappings().all()
            remaining, final_counts = build_updates(verified, units)
            if remaining or final_counts != counts or len(verified) != len(rows):
                raise RuntimeError("Final seed unit verification failed.")
            conn.execute(text("""
                INSERT INTO public.agroerp_seed_unit_audit(operation_key, updated_count, before_snapshot)
                VALUES (:key, :count, CAST(:snapshot AS jsonb))
            """), {"key": KEY, "count": len(changes),
                    "snapshot": json.dumps(changes, ensure_ascii=False)})
            return {"status": "updated", "updated": len(changes), "counts": counts}
    except Exception:
        current_app.logger.exception("Seed unit migration rolled back")
        return {"status": "failed_rolled_back"}
