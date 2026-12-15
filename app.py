import sys, os
from time import perf_counter
sys.path.append(os.path.abspath(os.path.dirname(__file__)))

from flask import Flask, render_template, flash, redirect, request, url_for, g
from datetime import timedelta
from sqlalchemy.exc import IntegrityError
from urllib.parse import urlparse
from config import Config
from extensions import db
from register_blueprints import register_blueprints

def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=8)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    if not app.config.get("SECRET_KEY"):
        app.config["SECRET_KEY"] = "dev-change-me"  # щоб flash точно працював у dev

    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)
    register_blueprints(app)

    @app.before_request
    def _start_navigation_timing():
        # Lightweight diagnostics: never log query strings or request bodies.
        g._request_started_at = perf_counter()

    @app.after_request
    def _report_navigation_timing(response):
        started = getattr(g, "_request_started_at", None)
        if started is not None:
            elapsed_ms = (perf_counter() - started) * 1000
            response.headers["Server-Timing"] = f"app;dur={elapsed_ms:.1f}"
            if elapsed_ms >= 1200 and request.method == "GET":
                app.logger.warning(
                    "Slow page: %s %s status=%s duration_ms=%.0f",
                    request.method, request.path, response.status_code, elapsed_ms
                )
        return response

    @app.context_processor
    def inject_admin_context():
        from admin_auth import is_admin, AdminLogoutForm
        from flask_wtf.csrf import generate_csrf
        return {
            "erp_is_admin": is_admin(),
            "erp_logout_form": AdminLogoutForm(),
            # Older action templates expected this global without registering
            # CSRFProtect. Exposing it does not turn on global CSRF enforcement.
            "csrf_token": generate_csrf,
            "erp_is_test_preview": os.environ.get("AGROERP_TEST_INSTANCE") == "1",
        }

    # Імпорт моделей (зв’язки)
    from modules.reference.products.models import Product
    from modules.reference.seeds.models import Seed  # separate seed hybrid/variety directory
    from modules.reference.nutrition.models import Fertilizer, Biostimulant
    from modules.reference.categories.models import Category
    from modules.reference.units.models import Unit
    from modules.reference.groups.models import Group
    from modules.reference.manufacturers.models import Manufacturer
    from modules.reference.payers.models import Payer
    from modules.reference.currencies.models import Currency
    from modules.reference.clusters.models import Cluster
    from modules.reference.cultures.models import Culture
    from modules.reference.companies.models import Company
    from modules.reference.fields.field_models import Field
    from modules.reference.fields.season_models import Season, FieldSeason, FieldPlanting

    with app.app_context():
        from modules.plans.migration import ensure_schema as ensure_plans_schema
        from modules.reference.products.catalog_import import (
            ensure_schema as ensure_products_schema,
            import_if_requested as import_syngenta_if_requested,
        )
        ensure_plans_schema()
        ensure_products_schema()
        # Existing categories must gain their owner scope BEFORE create_all's
        # model validation. Additive migration, no existing TMC reassignment.
        from modules.reference.nutrition.migration import ensure_schema as ensure_nutrition_schema
        nutrition_report = ensure_nutrition_schema()
        if nutrition_report.get("status") == "applied":
            app.logger.warning("Nutrition dictionaries: %s", nutrition_report)
        db.create_all()
        # Existing PostgreSQL seed tables need an additive unit-FK migration;
        # db.create_all does not modify existing table columns.
        from modules.reference.seeds.schema import ensure_schema as ensure_seeds_schema
        ensure_seeds_schema()
        import_report = import_syngenta_if_requested()
        if import_report.get("status") not in ("not_requested", "already_imported"):
            app.logger.warning("Syngenta products catalog: %s", import_report)
        # Explicit one-time Ukravit import. Inert without TWO dedicated flags;
        # never performs a destructive replacement of the Syngenta directory.
        if (os.getenv("AGROERP_IMPORT_UKRAVIT_2026_ONCE")
                == "IMPORT_UKRAVIT_155_PACK_VARIANTS_2026"):
            import json
            from modules.reference.products.import_ukravit import (
                SOURCE as ukravit_source, apply as apply_ukravit,
            )
            try:
                ukravit_payload = json.loads(
                    ukravit_source.read_text(encoding="utf-8"))
                ukravit_result = apply_ukravit(ukravit_payload)
                app.logger.warning("Ukravit guarded import: %s", ukravit_result)
            except Exception:
                db.session.rollback()
                app.logger.exception("Ukravit guarded import FAILED; transaction rolled back")
        # Bayer 2026 guarded one-time additive import.
        # Never alters or archives the 263 Syngenta + Ukravit baseline.
        if (os.getenv("AGROERP_IMPORT_BAYER_2026_ONCE")
                == "IMPORT_BAYER_75_PACK_VARIANTS_2026"):
            import json
            from modules.reference.products.import_bayer import (
                SOURCE as bayer_source, apply as apply_bayer,
            )
            try:
                bayer_payload = json.loads(
                    bayer_source.read_text(encoding="utf-8"))
                bayer_result = apply_bayer(bayer_payload)
                app.logger.warning("Bayer guarded import: %s", bayer_result)
            except Exception:
                db.session.rollback()
                app.logger.exception("Bayer guarded import FAILED; transaction rolled back")
        # Alfa Smart Agro 2026 one-time additive import.
        # Requires TWO operator flags and preserves the 338-product baseline.
        if (os.getenv("AGROERP_IMPORT_ALFA_2026_ONCE")
                == "IMPORT_ALFA_114_PRODUCTS_2026"):
            import json
            from modules.reference.products.import_alfa import (
                SOURCE as alfa_source, apply as apply_alfa,
            )
            try:
                alfa_payload = json.loads(alfa_source.read_text(encoding="utf-8"))
                alfa_report = apply_alfa(alfa_payload)
                app.logger.warning("Alfa Smart Agro guarded import: %s", alfa_report)
            except Exception:
                db.session.rollback()
                app.logger.exception("Alfa Smart Agro import FAILED; transaction rolled back")
        # One-off ADAMA 2026 import, additive only. Disabled unless both flags set.
        if (os.getenv("AGROERP_IMPORT_ADAMA_2026_ONCE")
                == "IMPORT_ADAMA_80_SKUS_2026"):
            import json
            from modules.reference.products.import_adama import (
                SOURCE as adama_source, apply as apply_adama,
            )
            try:
                adama_payload = json.loads(adama_source.read_text(encoding="utf-8"))
                adama_report = apply_adama(adama_payload)
                app.logger.warning("ADAMA guarded import: %s", adama_report)
            except Exception:
                db.session.rollback()
                app.logger.exception("ADAMA import FAILED; transaction rolled back")
        # Corteva 2026 (manufacturer-card verified subset). Two-key one-time import.
        if (os.getenv("AGROERP_IMPORT_CORTEVA_2026_ONCE")
                == "IMPORT_CORTEVA_58_VERIFIED_SKUS_2026"):
            import json
            from modules.reference.products.import_corteva import (
                SOURCE as corteva_source, apply as apply_corteva,
            )
            try:
                corteva_payload = json.loads(
                    corteva_source.read_text(encoding="utf-8"))
                corteva_report = apply_corteva(corteva_payload)
                app.logger.warning("Corteva guarded import: %s", corteva_report)
            except Exception:
                db.session.rollback()
                app.logger.exception("Corteva import FAILED; transaction rolled back")
        # Reversible, explicitly approved 2026 Latin product labels.
        # Only product.name changes; all IDs and linked data stay intact.
        if (os.getenv("AGROERP_LATIN_NAMES_ONCE") == "RENAME_476_PRODUCT_LABELS_20261214"):
            import json
            from modules.reference.products.normalize_latin_names import (
                SOURCE as latin_source, apply as apply_latin_names,
            )
            try:
                latin_manifest = json.loads(latin_source.read_text(encoding="utf-8"))
                latin_result = apply_latin_names(latin_manifest)
                app.logger.warning("Latin product labels: %s", latin_result)
            except Exception:
                db.session.rollback()
                app.logger.exception("Latin product rename FAILED, transaction rolled back")
        # 2026 Ukravit Latin trade-name corrections, 19 reviewed names.
        # Updates only products.name by existing ID; retains old values in audit.
        if (os.getenv("AGROERP_UKRAVIT_LATIN_REVIEW_ONCE")
                == "CORRECT_27_UKRAVIT_SKUS_20261214"):
            import json
            from modules.reference.products.normalize_ukravit_latin_review import (
                SOURCE as ukravit_latin_source, apply as apply_ukravit_latin,
            )
            try:
                spelling_payload = json.loads(
                    ukravit_latin_source.read_text(encoding="utf-8"))
                spelling_report = apply_ukravit_latin(spelling_payload)
                app.logger.warning("Ukravit Latin spelling review: %s", spelling_report)
            except Exception:
                db.session.rollback()
                app.logger.exception("Ukravit Latin spelling correction aborted")
        # Reviewed Ukravit trade spellings: 15 names / 19 SKUs, only product.name.
        # Two approval flags; idempotent with an append-only audit for reversal.
        if (os.getenv("AGROERP_UKRAVIT_TRADE_REVIEW_ONCE")
                == "CORRECT_19_UKRAVIT_SKUS_20261214_V2"):
            import json
            from modules.reference.products.normalize_ukravit_trade_spellings_v2 import (
                SOURCE as trade_source, apply as apply_ukravit_trade,
            )
            try:
                trade_payload = json.loads(trade_source.read_text(encoding="utf-8"))
                trade_report = apply_ukravit_trade(trade_payload)
                app.logger.warning("Ukravit trade spelling review v2: %s", trade_report)
            except Exception:
                db.session.rollback()
                app.logger.exception("Ukravit trade spelling review v2 aborted")
        # Correct OCR mistake: official Ukravit "Асгард", not "Астард".
        # Two-key gated, two SKU IDs only, audited with previous spelling.
        if (os.getenv("AGROERP_UKRAVIT_ASGARD_ONCE")
                == "CORRECT_ASGARD_2_SKUS_20261214"):
            from modules.reference.products.fix_ukravit_asgard_20261214 import (
                apply as correct_ukravit_asgard,
            )
            try:
                asgard_report = correct_ukravit_asgard()
                app.logger.warning("Ukravit Asgard source correction: %s", asgard_report)
            except Exception:
                db.session.rollback()
                app.logger.exception("Ukravit Asgard correction aborted")
        # Full Ukravit 2026 two-pass naming audit: approved 7 names/11 SKUs.
        # Explicit two-key flag; product IDs and original Ukrainian audit intact.
        if (os.getenv("AGROERP_UKRAVIT_FULL_AUDIT_ONCE")
                == "APPLY_UKRAVIT_11_SKU_FULL_AUDIT_20261214"):
            import json
            from modules.reference.products.correct_ukravit_names_full_audit_v3 import (
                SOURCE as full_ukravit_source, apply as apply_full_ukravit_review,
            )
            try:
                ukravit_review_payload = json.loads(
                    full_ukravit_source.read_text(encoding="utf-8"))
                ukravit_review_report = apply_full_ukravit_review(
                    ukravit_review_payload)
                app.logger.warning("Ukravit full names audit: %s", ukravit_review_report)
            except Exception:
                db.session.rollback()
                app.logger.exception("Ukravit full names audit correction failed")
        # Audited two-pass Alfa Smart Agro 2026 name review.
        # Changes ONLY approved Latin product names; preserves SKU IDs and FKs.
        if (os.getenv("AGROERP_ALFA_2026_NAMES_ONCE")
                == "APPLY_34_ALFA_SKUS_20261214"):
            from modules.reference.products.correct_alfa_names_2026_v1 import (
                apply as apply_alfa_names_2026_review,
            )
            try:
                alfa_names_report = apply_alfa_names_2026_review()
                app.logger.warning("Alfa 2026 names review: %s", alfa_names_report)
            except Exception:
                db.session.rollback()
                app.logger.exception("Alfa 2026 names review aborted")
        # Exact single-SKU Alfa Smart Agro correction: Хаммер -> Hummer.
        # Hammer Duo and all other products remain untouched.
        if (os.getenv("AGROERP_ALFA_HUMMER_ONCE")
                == "APPLY_ONLY_ALFA_436_HUMMER_20261214"):
            from modules.reference.products.fix_alfa_hummer_20261214 import (
                apply as apply_alfa_hummer_2026,
            )
            try:
                alfa_hummer_report = apply_alfa_hummer_2026()
                app.logger.warning("Alfa Hummer name correction: %s", alfa_hummer_report)
            except Exception:
                db.session.rollback()
                app.logger.exception("Alfa Hummer name correction aborted")
        # FMC / ФМС Україна 2026: 37 names, 49 catalogue packs.
        # Only 48 source-reviewed packs enter active products; Cedelis on registration hold.
        # Requires separate two-key approval and records source Ukrainian + Latin names.
        if (os.getenv("AGROERP_IMPORT_FMC_2026_ONCE")
                == "IMPORT_FMC_48_SOURCE_VERIFIED_SKUS_2026"):
            import json
            from modules.reference.products.import_fmc import (
                SOURCE as fmc_source, apply as apply_fmc_2026,
            )
            try:
                fmc_payload = json.loads(fmc_source.read_text(encoding="utf-8"))
                fmc_import_report = apply_fmc_2026(fmc_payload)
                app.logger.warning("FMC 2026 guarded import: %s", fmc_import_report)
            except Exception:
                db.session.rollback()
                app.logger.exception("FMC 2026 import FAILED; transaction rolled back")
        # Two explicitly approved FMC Latin trade spellings only:
        # Codaside -> Codacide (ID 685), Semaphore -> Semafor (ID 690).
        if (os.getenv("AGROERP_FMC_TWO_NAMES_ONCE")
                == "FIX_ONLY_FMC_685_690_NAMES_20261214"):
            from modules.reference.products.fix_fmc_latin_names_20261214 import (
                apply as apply_fmc_two_names_2026,
            )
            try:
                fmc_two_names_report = apply_fmc_two_names_2026()
                app.logger.warning("FMC 2 trade names corrected: %s", fmc_two_names_report)
            except Exception:
                db.session.rollback()
                app.logger.exception("FMC 2 trade names correction aborted")
        # Guarded one-time import from the verified 2027 history source.
        # This is inert unless the operator explicitly sets its one-use flag.
        from modules.reference.fields.import_structure_2027 import import_if_requested
        import_if_requested()
        # Explicit, audited one-time fix of the two original 2027 demo records.
        from modules.reference.fields.correct_structure_2027 import correct_if_requested
        correct_if_requested()
        # Guarded one-time 2027 source revision; no other season is affected.
        from modules.reference.fields.sync_structure_2027_revision import apply_if_requested
        apply_if_requested()
        # Add empty seasons only; legacy fields have no verified year and must
        # never be silently attributed to 2026 or 2027.
        if not Season.query.first():
            db.session.add_all([Season(year=2026), Season(year=2027)])
            db.session.commit()
        # 36 individually reviewed nutrition SKUs: 20 fertilizer + 15 bio,
        # plus Stimulate remains a PGR. Requires two exact production approvals.
        # Originals keep their IDs, normalized ingredients and full audit.
        if (os.getenv("AGROERP_NUTRITION_CLASSIFICATION_ONCE")
                == "MOVE_EXACTLY_35_REVIEWED_SKUS_KEEP_STIMULATE_20261214"):
            from modules.reference.nutrition.classify_legacy_20261214 import (
                apply_reviewed_migration,
            )
            # A previous lookup may have opened a SQLAlchemy Session
            # transaction. Close that read transaction before schema writes.
            db.session.remove()
            try:
                reviewed_nutrition = apply_reviewed_migration()
                app.logger.warning(
                    "Reviewed nutrition migration: %s", reviewed_nutrition)
            except Exception:
                db.session.rollback()
                app.logger.exception(
                    "Reviewed nutrition migration aborted; full SQL rollback")
                raise

    @app.route('/')
    def index():
        # The home page is the one place to select the shared harvest season.
        from modules.reference.fields.routes import _view_context
        return render_template('index.html', **_view_context())

    # ── куди редіректити після помилки
    def _safe_redirect_target() -> str:
        path = (request.path or "").lower()
        if any(seg in path for seg in ("/create", "/edit")):
            return request.path  # GET на ту ж форму
        ref = request.referrer
        if ref:
            ref_netloc = urlparse(ref).netloc
            if not ref_netloc or ref_netloc == request.host:
                return ref
        return url_for('index')

    # ── єдиний обробник IntegrityError
    def _integrity_error_handler(e):
        db.session.rollback()
        msg = str(getattr(e, "orig", e))
        app.logger.warning(f"IntegrityError caught: {msg}")  # ✅ побачиш у консолі

        if "UNIQUE constraint failed" in msg:
            flash('Запис з такою назвою вже існує.', 'warning')
            return redirect(_safe_redirect_target()), 303
        if "FOREIGN KEY constraint failed" in msg:
            flash('Операція неможлива: запис використовується в інших даних.', 'warning')
            return redirect(_safe_redirect_target()), 303

        flash('Порушення цілісності даних. Перевірте унікальність та звʼязки.', 'warning')
        return redirect(_safe_redirect_target()), 303

    # ✅ ЯВНО реєструємо (працює для всіх blueprint’ів)
    app.register_error_handler(IntegrityError, _integrity_error_handler)

    return app

if __name__ == '__main__':
    app = create_app()
    app.run(host='0.0.0.0', port=5001, debug=True)
