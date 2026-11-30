"""Isolated Render entrypoint for the Phase-4 grouped-plan builder.

Production continues to serve wsgi:app; no new models or blueprint are
imported in production startup and no production migrations are performed.
"""
import os
from config import Config

if os.environ.get("AGROERP_V2_PREVIEW") != "1":
    raise RuntimeError("V2 preview may run only with explicit preview flag.")
if os.environ.get("AGROERP_TEST_INSTANCE") != "1":
    raise RuntimeError("V2 preview must identify itself as a test instance.")
if os.environ.get("RENDER_DATABASE_URL"):
    raise RuntimeError("V2 preview must NEVER use Render PostgreSQL.")
if Config.SQLALCHEMY_DATABASE_URI != (
    "sqlite:////tmp/agro_erp_plan_v2_preview.sqlite"
):
    raise RuntimeError("V2 preview requires its dedicated disposable SQLite URI.")

# Register staged models BEFORE create_app calls db.create_all().
from modules.plans.operation_models import PlanOperation, PlanMaterial  # noqa: F401
from app import create_app
from modules.plans.v2_builder.routes import v2_bp
from scripts.seed_v2_preview import seed_demo

app = create_app()
app.config["AGROERP_V2_PREVIEW"] = True
app.register_blueprint(v2_bp)

with app.app_context():
    seed_demo()
