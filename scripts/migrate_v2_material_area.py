"""Add per-material applied hectares to existing V2 plans without altering plans.

Idempotent, transactional PostgreSQL migration. Existing lines inherit the
seasonal field's complete area. New single-field plans can override it.
"""
from sqlalchemy import text
from extensions import db


def ensure_material_application_area():
    if db.engine.dialect.name != "postgresql":
        return {"status": "sqlite_create_all"}

    with db.engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(20261215, 1)"))
        exists = connection.execute(text("""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'plan_operation_materials'
                  AND column_name = 'application_area'
            )
        """)).scalar_one()
        if exists:
            # Do not rewrite any previously saved experimental areas.
            remaining = connection.execute(text("""
                SELECT count(*) FROM public.plan_operation_materials
                WHERE application_area IS NULL
            """)).scalar_one()
            if remaining:
                raise RuntimeError("V2 application_area column has NULL values.")
            return {"status": "already_applied"}

        connection.execute(text("""
            ALTER TABLE public.plan_operation_materials
            ADD COLUMN application_area NUMERIC(14, 2)
        """))
        connection.execute(text("""
            UPDATE public.plan_operation_materials AS m
               SET application_area = fs.area
              FROM public.plan_operations AS o,
                   public.plans AS p,
                   public.field_seasons AS fs
             WHERE m.operation_id = o.id
               AND o.plan_id = p.id
               AND fs.field_id = p.field_id
               AND fs.season_id = p.season_id
        """))
        missing = connection.execute(text("""
            SELECT count(*) FROM public.plan_operation_materials
            WHERE application_area IS NULL OR application_area <= 0
        """)).scalar_one()
        if missing:
            raise RuntimeError(
                f"Cannot safely backfill application_area for {missing} material rows."
            )
        connection.execute(text("""
            ALTER TABLE public.plan_operation_materials
            ALTER COLUMN application_area SET NOT NULL
        """))
        connection.execute(text("""
            ALTER TABLE public.plan_operation_materials
            ADD CONSTRAINT ck_plan_material_application_area_positive
            CHECK (application_area > 0)
        """))
        return {"status": "applied"}
