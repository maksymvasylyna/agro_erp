from app import create_app

app = create_app()

# Explicit one-time, idempotent migration for the MAIN Render service only.
# The variable is set by the administrator on the production service, then
# reset to zero after verifying the reference dictionaries.
import os
if os.environ.get("AGROERP_SYNC_FIELD_REFS_2020_2026") == "1":
    from scripts.sync_field_history_references import sync_reference_dictionaries
    with app.app_context():
        report = sync_reference_dictionaries(dry_run=False)
        app.logger.warning("AgroERP historical reference synchronization: %s", report)


# Data is securely staged through temporary Render environment variables,
# NOT in this public repository. A transaction and checksum guard both the
# import and any repeated gunicorn worker startups.
if os.environ.get("AGROERP_FIELD_HISTORY_IMPORT") == "1":
    from scripts.import_field_history_2020_2026 import import_from_environment
    with app.app_context():
        result = import_from_environment()
        app.logger.warning("AgroERP 2020-2026 field history import: %s", result)


# Explicit ONE-TIME cleanup of pre-July 2026 demo products and transactions.
# Runs only when the operator sets the exact temporary Render flag.
# Preserves the new Syngenta catalog, field data and every unrelated module.
if os.environ.get("AGROERP_CLEAN_2026_LEGACY_ONCE") == (
    "DELETE_49_PRODUCTS_108_ALLOCATIONS_4_REQUESTS_9_LINES_20261118"
):
    from scripts.cleanup_legacy_products_requests_2026 import run_once
    with app.app_context():
        app.logger.warning("AgroERP legacy cleanup: %s", run_once())


# Explicit one-time Syngenta reference packaging update; never runs by default.
if os.environ.get("AGROERP_BACKFILL_SYNGENTA_PACKAGING_2026_ONCE") == (
    "SET_MAX_PACK_FOR_108_SYNGENTA_PRODUCTS_2026_11_18"
):
    from scripts.backfill_syngenta_packaging_2026 import run_once as update_packaging_once
    with app.app_context():
        app.logger.warning("AgroERP Syngenta packaging: %s", update_packaging_once())


# One-time operator-approved packaging correction; requires exact Render flag.
if os.environ.get("AGROERP_CAP_SYNGENTA_PACKAGING_20_ONCE") == (
    "APPLY_8_VERIFIED_PACKAGING_CORRECTIONS_2026_11_18"
):
    from scripts.cap_syngenta_packaging_20_2026 import run_once as cap_packaging_once
    with app.app_context():
        app.logger.warning("AgroERP Syngenta maximum 20 L/kg packaging: %s", cap_packaging_once())


# Official Limagrain seed index: one-time audited 126-row import.
# Safe by default; enabled only for one controlled production deployment.
if os.environ.get("AGROERP_IMPORT_LIMAGRAIN_SEEDS_2026_ONCE") == (
    "IMPORT_126_OFFICIAL_LIMAGRAIN_SEEDS_20261129"
):
    from modules.reference.seeds.catalog_import import run_once as import_limagrain_seeds_once
    with app.app_context():
        app.logger.warning("AgroERP Limagrain seed directory: %s", import_limagrain_seeds_once())


# Audited in-place Latin naming correction for all 126 imported Limagrain seeds.
# Operator enables for ONE production deploy only; automatically idempotent.
if os.environ.get("AGROERP_NORMALIZE_LIMAGRAIN_NAMES_LATIN_ONCE") == (
    "APPLY_126_VERIFIED_LATIN_NAMES_2026_11_29"
):
    from modules.reference.seeds.latin_name_migration import run_once as fix_lg_latin_names
    with app.app_context():
        app.logger.warning("AgroERP Limagrain Latin names: %s", fix_lg_latin_names())


# Production V2 is completely opt-in. After the audited, one-time PostgreSQL
# migration the existing main WSGI retains legacy routes and adds V2 routes.
from modules.plans.v2_production import activate_if_enabled
activate_if_enabled(app)


# One-time operator-approved assignment of units to existing seed categories.
if os.environ.get("AGROERP_SEED_UNITS_ONCE") == "APPLY_SEED_CATEGORY_UNITS_20261202":
    from modules.reference.seeds.unit_migration import run_once as assign_seed_units
    with app.app_context():
        app.logger.warning("AgroERP seed units: %s", assign_seed_units())
