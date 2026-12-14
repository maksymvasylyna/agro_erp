"""Approved FMC 2026 Latin trademark corrections, two existing SKUs only.

Products ID 685: Codaside -> Codacide  (uk: Кодасайд, 1 л, 95% vegetable oil)
Products ID 690: Semaphore -> Semafor (uk: Семафор, 5 л, bifenthrin 200 g/l)
The production trade-name audit must be updated atomically with the two
products so the idempotent original FMC importer continues to pass.
Do not touch package, registration, components, manufacturer, other products.
"""
import os
from sqlalchemy import text
from extensions import db

APPROVAL = "APPROVE_ONLY_FMC_LATIN_IDS_685_690_20261214"
OPERATION = "fmc_names_codacide_semafor_20261214_v1"
CHANGES = (
    {
        "id": 685,
        "uk": "Кодасайд",
        "old": "Codaside",
        "new": "Codacide",
        "pack": "1 л",
        "composition": "натуральна рослинна олія 95 %; емульгатори (концентрацію не наведено)",
        "form": None,
        "page": 94,
        "proof": "https://admin.fmc.com.ua/media/fmc/product_pdf/a6d22216-fa06-4084-b41e-5c465eba38cf_FMC_L_A4_Codacide_2022-2.pdf",
    },
    {
        "id": 690,
        "uk": "Семафор",
        "old": "Semaphore",
        "new": "Semafor",
        "pack": "5 л",
        "composition": "біфентрин 200 г/л",
        "form": "FS",
        "page": 108,
        "proof": "https://aoplatforma.com/shop/cpp/protectants/semafor",
    },
)


def apply():
    if os.getenv("AGROERP_FMC_NAMES_APPROVED") != APPROVAL:
        raise RuntimeError("Second approval key for FMC 2-SKU correction not provided")
    if db.engine.dialect.name != "postgresql":
        raise RuntimeError("Production name review is PostgreSQL-only")
    db.session.execute(text("SELECT pg_advisory_xact_lock(381529, 20261227)"))
    db.session.execute(text("""
        CREATE TABLE IF NOT EXISTS public.fmc_names_correction_audit_20261214 (
            product_id bigint PRIMARY KEY REFERENCES products(id),
            operation_key text NOT NULL,
            original_uk text NOT NULL,
            latin_before text NOT NULL,
            latin_after text NOT NULL,
            verification_source text NOT NULL,
            applied_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """))
    baseline = db.session.execute(text("""
        SELECT
        (SELECT COUNT(*) FROM products WHERE NOT is_archived) AS total,
        (SELECT COUNT(*) FROM products
         WHERE manufacturer_id=27 AND NOT is_archived) AS fmc,
        (SELECT COUNT(*) FROM fmc_2026_name_source_audit) AS fmc_source,
        (SELECT COUNT(*) FROM fmc_2026_import_audit) AS fmc_import_events,
        (SELECT COUNT(*) FROM public.fmc_names_correction_audit_20261214) AS already_count,
        (SELECT COUNT(*) FROM products
         WHERE manufacturer_id=27 AND id NOT IN (685,690)
           AND lower(name) IN ('codacide','semafor')) AS collisions
    """)).mappings().one()
    if (baseline["fmc"] != 48 or baseline["fmc_source"] != 48
            or baseline["fmc_import_events"] != 1 or baseline["collisions"] != 0
            or baseline["already_count"] not in (0, 2)):
        raise RuntimeError(f"FMC baseline or audit conflict: {dict(baseline)}")
    if baseline["already_count"] == 0 and baseline["total"] != 638:
        raise RuntimeError(f"Unexpected first-application total {baseline['total']}")
    for c in CHANGES:
        row = db.session.execute(text("""
            SELECT p.id,p.name,p.container,p.composition,p.formulation_code,
                   p.manufacturer_id,p.is_archived,a.name_uk,a.trade_name_latin,
                   a.source_page
              FROM products p
              JOIN fmc_2026_name_source_audit a ON a.product_id=p.id
             WHERE p.id=:id FOR UPDATE OF p
        """), {"id": c["id"]}).mappings().one()
        if (row["id"] != c["id"] or row["name_uk"] != c["uk"]
                or row["container"] != c["pack"]
                or row["composition"] != c["composition"]
                or row["formulation_code"] != c["form"]
                or row["source_page"] != c["page"]
                or row["manufacturer_id"] != 27 or row["is_archived"] is not False):
            raise RuntimeError(f"Target SKU {c['id']} no longer matches the catalog")
        if baseline["already_count"] == 2:
            prior = db.session.execute(text("""
                SELECT operation_key,original_uk,latin_before,latin_after,
                       verification_source
                FROM fmc_names_correction_audit_20261214
                WHERE product_id=:id
            """), {"id": c["id"]}).mappings().one()
            if (row["name"] != c["new"] or row["trade_name_latin"] != c["new"]
                    or dict(prior) != {
                        "operation_key": OPERATION, "original_uk":c["uk"],
                        "latin_before":c["old"], "latin_after":c["new"],
                        "verification_source":c["proof"],
                    }):
                raise RuntimeError(f"Previously corrected SKU {c['id']} changed unexpectedly")
        else:
            if row["name"] != c["old"] or row["trade_name_latin"] != c["old"]:
                raise RuntimeError(f"Original FMC brand spelling changed on SKU {c['id']}")
            changed_product = db.session.execute(text("""
                UPDATE products SET name=:new
                WHERE id=:id AND manufacturer_id=27 AND name=:old
            """), c)
            changed_source = db.session.execute(text("""
                UPDATE fmc_2026_name_source_audit
                SET trade_name_latin=:new
                WHERE product_id=:id AND trade_name_latin=:old
            """), c)
            if changed_product.rowcount != 1 or changed_source.rowcount != 1:
                raise RuntimeError(f"Unexpected rowcount updating FMC SKU {c['id']}")
            db.session.execute(text("""
                INSERT INTO fmc_names_correction_audit_20261214
                    (product_id,operation_key,original_uk,latin_before,latin_after,
                     verification_source)
                VALUES (:id,:op,:uk,:old,:new,:proof)
            """), dict(c, op=OPERATION))
    matched = db.session.execute(text("""
        SELECT COUNT(*)
        FROM fmc_2026_name_source_audit a
        JOIN products p ON p.id=a.product_id
        WHERE p.manufacturer_id=27 AND NOT p.is_archived
          AND p.name=a.trade_name_latin AND p.container=a.normalized_container
    """)).scalar_one()
    reviewed = db.session.execute(text("""
        SELECT COUNT(*) FROM fmc_names_correction_audit_20261214
        WHERE operation_key=:op
    """), {"op": OPERATION}).scalar_one()
    if matched != 48 or reviewed != 2:
        raise RuntimeError(f"FMC post-migration audit mismatch: {matched=} {reviewed=}")
    db.session.commit()
    return {
        "status": "already_applied" if baseline["already_count"] == 2 else "corrected",
        "changed": 0 if baseline["already_count"] == 2 else 2,
        "product_ids": [685,690],
        "fmc_source_matched": matched,
    }
