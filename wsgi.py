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


# Operator-approved generic mineral fertilizer planning catalog, 2026-12-17.
# One explicit production flag; insert only, never overwrite existing records.
if os.environ.get("AGROERP_IMPORT_GENERIC_FERTILIZERS_20261217") == "APPROVED_17_N_NPK_TONNES":
    from sqlalchemy import text, func
    from extensions import db
    from modules.reference.nutrition.models import Fertilizer
    from modules.reference.manufacturers.models import Manufacturer
    from modules.reference.categories.models import Category
    from modules.reference.units.models import Unit

    with app.app_context():
        try:
            if db.engine.dialect.name != "postgresql" or db.session.execute(text("SELECT current_database()")).scalar() != "agro_erp_db":
                raise RuntimeError("Refusing generic fertilizer import outside main PostgreSQL")
            db.session.execute(text("SELECT pg_advisory_xact_lock(2026121701)"))
            unit = Unit.query.filter_by(name="т").one()
            nitrogen = Category.query.filter_by(name="Азотні добрива", directory="fertilizer", is_deprecated=False).one()
            npk = Category.query.filter_by(name="NPK", directory="fertilizer", is_deprecated=False).one()
            maker = Manufacturer.query.filter(func.lower(Manufacturer.name) == "україна").one_or_none()
            if maker is None:
                maker = Manufacturer(name="Україна")
                db.session.add(maker)
                db.session.flush()
            rows = [
                ("Ammonium Nitrate", "N 34,4%", "N загальний — 34,4% (амонійний і нітратний).", 0, "https://vaagroukraine.com/mindobriva/"),
                ("Ammonium Sulphate", "N 21%; S 24%", "N — 21%; S — 24%.", 0, "https://uapg.ua/products-category/azot-tw/"),
                ("UAN 28 (KAS 28)", "N 28%", "N загальний — 28%; амідна, амонійна та нітратна форми.", 1, "https://uapg.ua/blog/kas/"),
                ("UAN 30 (KAS 30)", "N 30%", "N загальний — 30%; амідна, амонійна та нітратна форми.", 1, "https://uapg.ua/blog/kas/"),
                ("UAN 32 (KAS 32)", "N 32%", "N загальний — 32%; амідна, амонійна та нітратна форми.", 1, "https://uapg.ua/blog/kas/"),
                ("Urea (Carbamide)", "N 46%", "N — 46% (амідний).", 0, "https://vaagroukraine.com/mindobriva/"),
                ("CAN 27", "N 27%", "N — 27%; кальцієві/магнієві компоненти залежать від марки.", 0, "https://uapg.ua/products-category/azot-tw/"),
                ("NPK 10-26-26", "10-26-26", "N — 10%; P₂O₅ — 26%; K₂O — 26%.", 2, "https://agromax.com.ua/catalog/fertilizers/granular-npk"),
                ("NPK 7-21-21", "7-21-21", "N — 7%; P₂O₅ — 21%; K₂O — 21%.", 2, "https://makosh-group.com.ua/product/npk-7-21-21-s-zn-600-kg/"),
                ("NPK 8-24-24", "8-24-24", "N — 8%; P₂O₅ — 24%; K₂O — 24%.", 2, "https://vaagroukraine.com/kompleksni-dobriva/"),
                ("NPK 16-16-16", "16-16-16", "N — 16%; P₂O₅ — 16%; K₂O — 16%.", 2, "https://agromax.com.ua/catalog/fertilizers/granular-npk"),
                ("NPK 15-15-15", "15-15-15", "N — 15%; P₂O₅ — 15%; K₂O — 15%.", 2, "https://vaagroukraine.com/kompleksni-dobriva/"),
                ("NPK 10-20-20", "10-20-20", "N — 10%; P₂O₅ — 20%; K₂O — 20%.", 2, "https://ifagri.ua/dobriva/npk-10-20-20-7s/"),
                ("NPK 8-19-29", "8-19-29", "N — 8%; P₂O₅ — 19%; K₂O — 29%.", 2, "https://sumykhimprom.com.ua/mineralnye-udobreniya/superagro-npk-8-19-29/"),
                ("NPK 6-24-12", "6-24-12", "N — 6%; P₂O₅ — 24%; K₂O — 12%.", 2, "https://uapc.com.ua/product/%D0%BC%D1%96%D0%BD%D0%B5%D1%80%D0%B0%D0%BB%D1%8C%D0%BD%D1%96-%D0%B4%D0%BE%D0%B1%D1%80%D0%B8%D0%B2%D0%B0-npk-62412/"),
                ("NPK 6-20-30", "6-20-30", "N — 6%; P₂O₅ — 20%; K₂O — 30%.", 2, "https://catalog.volpex.ua/products/105/grupa-azoty-polifoska-6.html"),
                ("NPK 5-15-30", "5-15-30", "N — 5%; P₂O₅ — 15%; K₂O — 30%.", 2, "https://m.agrarii-razom.com.ua/preparations/fertis-npk-5-15-30"),
            ]
            inserted = 0
            for name, formula, composition, kind, source in rows:
                cat = npk if kind == 2 else nitrogen
                container = "1 т (налив)" if kind == 1 else "1 т (Big Bag)"
                existing = Fertilizer.query.filter(
                    Fertilizer.manufacturer_id == maker.id,
                    func.lower(Fertilizer.name) == name.lower()
                ).all()
                if existing:
                    if len(existing) != 1 or existing[0].category_id != cat.id or existing[0].unit_id != unit.id or existing[0].container != container or existing[0].is_archived:
                        raise RuntimeError("Conflicting existing generic fertilizer: " + name)
                    continue
                note = ("Умовна позиція виробничого планування. Україна — умовний виробник, "
                        "не підтвердження походження. Склад номінальний за масою; "
                        "фактичну марку, склад та упаковку звірити перед закупівлею. "
                        "Посилання — приклад ринкової формули, не етикетка цієї умовної позиції.")
                if kind == 2:
                    note += " Додаткові елементи не нормовано."
                if kind == 1:
                    note += " Налив: 1 т є розрахунковою одиницею, не фізичною тарою."
                db.session.add(Fertilizer(
                    name=name, manufacturer_id=maker.id, category_id=cat.id, unit_id=unit.id,
                    container=container, formulation_name="Рідина" if kind == 1 else "Гранули",
                    nutrient_formula=formula, composition=composition, source_url=source,
                    source_note=note, function_tags="", is_archived=False,
                ))
                inserted += 1
            db.session.commit()
            app.logger.warning("Generic fertilizers 20261217: inserted=%s; retained=%s", inserted, len(rows)-inserted)
        except Exception:
            db.session.rollback()
            app.logger.exception("Generic fertilizers 20261217: rolled back; no changes applied")
