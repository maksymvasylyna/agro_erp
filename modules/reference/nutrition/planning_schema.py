"""Safe PostgreSQL V2 planning extension: 2 -> 4 independent TMC sources.

Preserves every existing plan/material line and its typed FK. The old check
constraint is replaced transactionally; no plan rows are deleted or reassigned.
"""
from sqlalchemy import inspect, text
from extensions import db

OPERATION = "anna_plan_four_material_sources_v1_20261214"


def ensure_plan_sources():
    if db.engine.dialect.name != "postgresql":
        return {"status": "sqlite_create_all"}
    with db.engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(381529, 20261229)"))
        inspector = inspect(conn)
        if not inspector.has_table("plan_operation_materials", schema="public"):
            # The V2 one-time migration remains responsible for creating V2.
            return {"status": "no_v2_table"}
        for name in ("fertilizers", "biostimulants"):
            if not inspector.has_table(name, schema="public"):
                raise RuntimeError(f"Nutrition directory table missing: {name}")
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS public.anna_nutrition_plan_schema_audit (
                operation_key text PRIMARY KEY,
                applied_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
                material_rows_before bigint NOT NULL
            )
        """))
        old_rows = conn.execute(text(
            "SELECT count(*) FROM public.plan_operation_materials"
        )).scalar_one()
        conn.execute(text("""
            ALTER TABLE public.plan_operation_materials
            ADD COLUMN IF NOT EXISTS fertilizer_id bigint
                REFERENCES public.fertilizers(id) ON DELETE RESTRICT
        """))
        conn.execute(text("""
            ALTER TABLE public.plan_operation_materials
            ADD COLUMN IF NOT EXISTS biostimulant_id bigint
                REFERENCES public.biostimulants(id) ON DELETE RESTRICT
        """))
        # Foreign keys are added at column creation, not inferred from ORM.
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_plan_operation_materials_fertilizer_id
            ON public.plan_operation_materials(fertilizer_id)
        """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_plan_operation_materials_biostimulant_id
            ON public.plan_operation_materials(biostimulant_id)
        """))
        bad = conn.execute(text("""
            SELECT count(*) FROM public.plan_operation_materials
            WHERE num_nonnulls(seed_id,product_id,fertilizer_id,biostimulant_id) <> 1
        """)).scalar_one()
        if bad:
            raise RuntimeError(f"Found {bad} invalid material source rows; aborting")
        # Do not drop/recreate the constraint on every gunicorn worker boot.
        current_check = conn.execute(text("""
            SELECT pg_get_constraintdef(oid) FROM pg_constraint
            WHERE conname='ck_plan_material_one_source'
              AND conrelid='public.plan_operation_materials'::regclass
        """)).scalar()
        check_expression = (
            "num_nonnulls(seed_id, product_id, fertilizer_id, biostimulant_id)"
        )
        if (not current_check or
                check_expression not in " ".join(current_check.split())):
            if current_check:
                conn.execute(text("""
                    ALTER TABLE public.plan_operation_materials
                    DROP CONSTRAINT ck_plan_material_one_source
                """))
            conn.execute(text("""
                ALTER TABLE public.plan_operation_materials
                ADD CONSTRAINT ck_plan_material_one_source
                CHECK (num_nonnulls(seed_id,product_id,fertilizer_id,biostimulant_id)=1)
            """))
        new_rows = conn.execute(text(
            "SELECT count(*) FROM public.plan_operation_materials"
        )).scalar_one()
        if new_rows != old_rows:
            raise RuntimeError("Existing plan material rows changed")
        conn.execute(text("""
            INSERT INTO public.anna_nutrition_plan_schema_audit
                (operation_key,material_rows_before)
            VALUES (:key,:count)
            ON CONFLICT (operation_key) DO NOTHING
        """), {"key": OPERATION, "count": old_rows})
        return {"status": "verified", "material_rows": old_rows}
