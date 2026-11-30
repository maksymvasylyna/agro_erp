"""Read-only PostgreSQL preflight before ANY AgroERP V2 production migration.

Usage:
    DATABASE_URL=<url> python scripts/v2_migration_preflight.py

This tool DOES NOT create a backup, restore data, run DDL, enable V2, or
prove the existence of PITR snapshots. A successful result is necessary,
but NOT sufficient, to deploy the migration. Secrets never appear in logs.
"""
import json
import os
import sys

import psycopg


REQUIRED_TYPES = {
    ("plans", "id"): "bigint",
    ("plans", "field_id"): "bigint",
    ("plans", "season_id"): "integer",
    ("treatment_types", "id"): "bigint",
    ("products", "id"): "bigint",
    ("seeds", "id"): "integer",
    ("units", "id"): "bigint",
}
EXPECTED_NEW = ("plan_operations", "plan_operation_materials")


def preflight(conn):
    """Return safe metadata + counts, raise on invalid source schema/data."""
    report = {}
    with conn.cursor() as cur:
        cur.execute("SHOW server_version_num")
        report["postgres_version"] = cur.fetchone()[0]
        if int(report["postgres_version"]) < 170000:
            raise RuntimeError("AgroERP V2 migration is validated on PostgreSQL 17+.")

        cur.execute("""
            SELECT table_name, column_name, data_type FROM information_schema.columns
            WHERE table_schema = 'public'
        """)
        types = {(t, c): typ for (t, c, typ) in cur.fetchall()}
        mismatches = [
            f"{table}.{col}: expected {target}, found {types.get((table, col))}"
            for (table, col), target in REQUIRED_TYPES.items()
            if types.get((table, col)) != target
        ]
        if mismatches:
            raise RuntimeError("Production schema mismatch: " + "; ".join(mismatches))

        cur.execute("""
            SELECT (SELECT count(*) FROM public.plans),
                   (SELECT count(*) FROM public.treatments),
                   (SELECT count(*) FROM public.treatment_types),
                   (SELECT count(*) FROM public.fields),
                   (SELECT count(*) FROM public.seeds),
                   (SELECT count(*) FROM public.products)
        """)
        (report["plans"], report["legacy_treatment_lines"],
         report["treatment_types"], report["fields"],
         report["seeds"], report["products"]) = cur.fetchone()
        cur.execute("""
            SELECT count(*) FROM (
                SELECT season_id, field_id FROM public.plans
                GROUP BY season_id, field_id HAVING count(*) > 1
            ) duplicate_plans
        """)
        report["duplicate_season_field_pairs"] = cur.fetchone()[0]
        if report["duplicate_season_field_pairs"]:
            raise RuntimeError("Duplicate existing plans; do not add uniqueness constraint.")

        cur.execute("""
            SELECT count(*) FROM public.plans WHERE season_id IS NULL OR field_id IS NULL
        """)
        report["invalid_plan_keys"] = cur.fetchone()[0]
        if report["invalid_plan_keys"]:
            raise RuntimeError("Plans with NULL season or field; manual review required.")

        cur.execute("""
            SELECT to_regclass('public.plan_operations') IS NOT NULL,
                   to_regclass('public.plan_operation_materials') IS NOT NULL
        """)
        has_operations, has_materials = cur.fetchone()
        if has_operations != has_materials:
            raise RuntimeError("Partial V2 schema. Stop and inspect before retrying.")
        report["v2_schema"] = "present" if has_operations else "absent"

        cur.execute("""
            SELECT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conrelid = 'public.plans'::regclass
                AND conname = 'uq_plans_season_field'
            )
        """)
        report["plans_unique_constraint"] = cur.fetchone()[0]
        if has_operations:
            required_constraints = (
                "uq_plan_operation_position", "ck_plan_operation_position_positive",
                "uq_plan_material_position", "ck_plan_material_position_positive",
                "ck_plan_material_rate_positive",
                "ck_plan_material_quantity_positive", "ck_plan_material_one_source",
            )
            cur.execute("""
                SELECT conname FROM pg_constraint WHERE
                conrelid IN ('public.plan_operations'::regclass,
                              'public.plan_operation_materials'::regclass)
            """)
            present = {row[0] for row in cur.fetchall()}
            missing = set(required_constraints) - present
            if missing or not report["plans_unique_constraint"]:
                raise RuntimeError("Incomplete existing V2 constraints: " +
                                   ", ".join(sorted(missing)))
        report["ready_for_reviewed_migration"] = (
            report["duplicate_season_field_pairs"] == 0
            and report["invalid_plan_keys"] == 0
        )
    return report


def main():
    url = os.environ.get("RENDER_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url or not url.startswith(("postgresql://", "postgres://", "postgresql+psycopg://")):
        print("Requires an existing PostgreSQL connection URL in the environment.",
              file=sys.stderr)
        return 2
    if url.startswith("postgresql+psycopg://"):
        url = url.replace("postgresql+psycopg://", "postgresql://", 1)
    try:
        with psycopg.connect(url, connect_timeout=12,
                             options="-c default_transaction_read_only=on") as conn:
            report = preflight(conn)
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return 0
    except (psycopg.Error, RuntimeError) as exc:
        # Avoid printing connection DSNs containing passwords.
        print("V2 preflight failed: " + str(exc).split("\n")[0][:250],
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
