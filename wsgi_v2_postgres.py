"""Opt-in AgroERP V2 entrypoint for PostgreSQL AFTER an audited migration.

This file is NOT used by production's current command (gunicorn wsgi:app).
To enable it requires an explicit operator deployment change, a verified
restore of a production backup, and the matching production schema.
It never imports V2 models before create_app's automatic db.create_all().
It never runs migration DDL itself.
"""
import os

from sqlalchemy import inspect, text

from config import Config

ENABLE_TOKEN = "ENABLE_V2_AFTER_VERIFIED_PG17_RESTORE_20261130"
if os.environ.get("AGROERP_V2_POSTGRES_ENABLE") != ENABLE_TOKEN:
    raise RuntimeError("V2 PG entrypoint is disabled until the verified restore gate.")
if os.environ.get("AGROERP_TEST_INSTANCE") == "1":
    raise RuntimeError("Cannot enable V2 production in the demo/test instance.")
if not Config.SQLALCHEMY_DATABASE_URI.startswith("postgresql+psycopg://"):
    raise RuntimeError("The V2 PG entrypoint requires PostgreSQL.")
if os.environ.get("AGROERP_V2_TARGET_DATABASE") != "agro_erp_db":
    raise RuntimeError("V2 target database must be explicitly identified.")

# Legacy application runs first: no staged operation models are imported, so
# its create_all() cannot create or alter V2 tables automatically.
from app import create_app
from extensions import db

app = create_app()

with app.app_context():
    if db.engine.dialect.name != "postgresql":
        raise RuntimeError("V2 production activation expects PostgreSQL.")
    with db.engine.connect() as connection:
        version = int(connection.execute(text("SHOW server_version_num")).scalar_one())
        target = connection.execute(text("SELECT current_database()")).scalar_one()
        if version < 170000 or target != os.environ["AGROERP_V2_TARGET_DATABASE"]:
            raise RuntimeError("PostgreSQL version or target database mismatch.")
        inspector = inspect(connection)
        for table in ("plans", "treatment_types", "seeds", "products", "units",
                      "plan_operations", "plan_operation_materials"):
            if not inspector.has_table(table, schema="public"):
                raise RuntimeError(f"Missing V2 prerequisite table: {table}.")
        constraints = {
            item["name"]
            for table in ("plan_operations", "plan_operation_materials")
            for item in inspector.get_check_constraints(table, schema="public")
        }
        needed = {
            "ck_plan_operation_position_positive",
            "ck_plan_material_position_positive",
            "ck_plan_material_one_source",
            "ck_plan_material_rate_positive",
            "ck_plan_material_quantity_positive",
        }
        if not needed.issubset(constraints):
            raise RuntimeError("Missing V2 data integrity constraints.")
        plan_unique = {
            item["name"] for item in inspector.get_unique_constraints("plans",
                                                                        schema="public")
        }
        if "uq_plans_season_field" not in plan_unique:
            raise RuntimeError("Missing unique season/field plan constraint.")

# Register staged models only after verifying the physical tables exist.
from modules.plans.operation_models import PlanOperation, PlanMaterial  # noqa: F401
from modules.plans.v2_builder.routes import v2_bp

app.config["AGROERP_V2_PRODUCTION_ENABLED"] = True
app.register_blueprint(v2_bp)
