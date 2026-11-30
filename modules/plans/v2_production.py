"""Opt-in activation of the production V2 builder in the existing main WSGI.

The legacy application and its blueprints remain intact. Only an explicitly
authorized PG17 target with fully verified V2 tables gains the V2 routes.
"""
import os

from sqlalchemy import inspect, text

from config import Config
from extensions import db

ENABLE_TOKEN = "ENABLE_V2_AFTER_VERIFIED_PG17_RESTORE_20261130"
EXPECTED_DATABASE = "agro_erp_db"


def activate_if_enabled(app):
    if os.environ.get("AGROERP_V2_POSTGRES_ENABLE") != ENABLE_TOKEN:
        return False
    if os.environ.get("AGROERP_TEST_INSTANCE") == "1":
        raise RuntimeError("Cannot activate production V2 in a test service.")
    if os.environ.get("AGROERP_V2_TARGET_DATABASE") != EXPECTED_DATABASE:
        raise RuntimeError("V2 production target must be set explicitly.")
    if not Config.SQLALCHEMY_DATABASE_URI.startswith("postgresql+psycopg://"):
        raise RuntimeError("Production V2 requires PostgreSQL.")

    with app.app_context():
        if db.engine.dialect.name != "postgresql":
            raise RuntimeError("V2 production database dialect mismatch.")

        # The optional one-time migration executes after the legacy app has
        # initialized, and before the V2 models are imported/registered.
        # A failed migration raises and never exposes V2 routes.
        from scripts.migrate_v2_operations import run_once
        result = run_once()
        if result["status"] != "not_requested":
            app.logger.warning("AgroERP V2 PostgreSQL migration: %s", result)

        with db.engine.connect() as connection:
            version = int(connection.execute(text("SHOW server_version_num")).scalar_one())
            database = connection.execute(text("SELECT current_database()")).scalar_one()
            if version < 170000 or database != EXPECTED_DATABASE:
                raise RuntimeError("V2 PG17 version/target verification failed.")
            inspector = inspect(connection)
            for table in (
                "plans", "treatment_types", "seeds", "products", "units",
                "plan_operations", "plan_operation_materials",
            ):
                if not inspector.has_table(table, schema="public"):
                    raise RuntimeError(f"Missing V2 production table: {table}.")
            checks = {
                constraint["name"]
                for table in ("plan_operations", "plan_operation_materials")
                for constraint in inspector.get_check_constraints(table, schema="public")
            }
            required_checks = {
                "ck_plan_operation_position_positive",
                "ck_plan_material_position_positive",
                "ck_plan_material_one_source",
                "ck_plan_material_rate_positive",
                "ck_plan_material_quantity_positive",
            }
            if not required_checks.issubset(checks):
                raise RuntimeError("V2 production check constraints are incomplete.")
            plan_uniques = {
                constraint["name"]
                for constraint in inspector.get_unique_constraints("plans", schema="public")
            }
            if "uq_plans_season_field" not in plan_uniques:
                raise RuntimeError("V2 production plan uniqueness is missing.")

    # Compatibility repair: only complete, unapproved V2 drafts from the
    # previous save workflow; never modify legacy or approved plans.
    with app.app_context():
        with db.engine.begin() as connection:
            repaired = connection.execute(text("""
                UPDATE public.plans p SET status = 'готовий_v2'
                WHERE p.status = 'чернетка_v2' AND p.is_approved IS FALSE
                  AND EXISTS (SELECT 1 FROM public.plan_operations o WHERE o.plan_id = p.id)
                  AND NOT EXISTS (SELECT 1 FROM public.treatments t WHERE t.plan_id = p.id)
            """)).rowcount
            if repaired:
                app.logger.warning("AgroERP V2 saved drafts moved to ready: %s", repaired)

    # Explicitly authorized test reset: only previously identified plan #17,
    # never an unbounded deletion at subsequent application starts.
    with app.app_context():
        with db.engine.begin() as connection:
            deleted = connection.execute(text("""
                DELETE FROM public.plans p
                WHERE p.id=17 AND p.field_id=316 AND p.season_id=2
                  AND p.status IN ('чернетка_v2', 'готовий_v2')
                  AND NOT EXISTS (SELECT 1 FROM public.treatments t WHERE t.plan_id=p.id)
                  AND NOT EXISTS (SELECT 1 FROM public.plan_treatments t WHERE t.plan_id=p.id)
            """)).rowcount
            if deleted:
                app.logger.warning("Authorized AgroERP test plan #17 deleted")

    # Keep V2 models out of create_app()/create_all(): physical schema has
    # already been audited above. Older planning modules are untouched.
    from modules.plans.operation_models import PlanOperation, PlanMaterial  # noqa: F401
    from modules.plans.v2_builder.routes import v2_bp

    app.config["AGROERP_V2_PRODUCTION_ENABLED"] = True
    app.register_blueprint(v2_bp)
    return True
