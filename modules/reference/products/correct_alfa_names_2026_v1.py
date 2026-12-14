"""Reversible by audit, exact-ID correction of Alfa Smart Agro 2026 product names.

Requires both explicit environment approval keys. Updates products.name only;
does not change IDs, FKs, categories, packs, compositions or plan references.
"""
import json
import os
from pathlib import Path
from sqlalchemy import text
from extensions import db

REVIEW_PATH = Path(__file__).with_name("alfa_names_2026_audit_v1.review.json")
APPROVAL = "CONFIRM_34_ALFA_NAMES_20261214"
OPERATION = "alfa_2026_brand_name_review_v1"


def apply():
    if os.getenv("AGROERP_ALFA_2026_NAMES_APPROVED") != APPROVAL:
        raise RuntimeError("Missing second approval key for Alfa 2026 name review")
    if db.engine.dialect.name != "postgresql":
        raise RuntimeError("Requires PostgreSQL")
    data = json.loads(REVIEW_PATH.read_text(encoding="utf-8"))
    changes = data.get("changes", [])
    if (data.get("manufacturer_id") != 24
            or data.get("all_active_products_expected") != 590
            or data.get("brand_active_skus_expected") != 114
            or data.get("operation") != OPERATION
            or data.get("reviewed_manufacturer_english_names") != 34
            or len(changes) != 34):
        raise RuntimeError("Alfa review manifest does not match approved scope")
    by_id = {}
    for c in changes:
        id_ = int(c["id"])
        if (id_ in by_id or id_ < 391 or id_ > 504
                or not c["original_uk"] or not c["corrected_uk"]
                or not c["old_latin"] or not c["new_latin"]
                or c["old_latin"] == c["new_latin"]
                or not c["new_latin"].isascii()
                or not c["source_url"].startswith("https://alfasmartagro.com/")):
            raise RuntimeError("Malformed or repeated Alfa review record")
        by_id[id_] = c
    if len(by_id) != 34:
        raise RuntimeError("Incorrect 34-SKU manifest cardinality")
    db.session.execute(text("SELECT pg_advisory_xact_lock(381529, 20261224)"))
    totals = db.session.execute(text("""
        SELECT (SELECT COUNT(*) FROM products WHERE NOT is_archived) all_count,
               (SELECT COUNT(*) FROM products
                  WHERE manufacturer_id = 24 AND NOT is_archived) alfa_count,
               (SELECT COUNT(*) FROM product_name_latin_audit
                  WHERE manufacturer = 'Alfa Smart Agro') first_audit_count
    """)).mappings().one()
    if dict(totals) != {"all_count": 590, "alfa_count": 114,
                        "first_audit_count": 108}:
        raise RuntimeError(f"Baseline counts changed: {dict(totals)}")
    db.session.execute(text("""
        CREATE TABLE IF NOT EXISTS public.alfa_2026_name_review_audit_v1 (
            product_id bigint PRIMARY KEY REFERENCES public.products(id),
            operation_key text NOT NULL,
            original_uk_before text NOT NULL,
            original_uk_corrected text NOT NULL,
            old_latin text NOT NULL,
            corrected_latin text NOT NULL,
            original_container text NOT NULL,
            manufacturer_en_source text NOT NULL,
            reviewed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """))
    previous = db.session.execute(text("""
        SELECT product_id FROM alfa_2026_name_review_audit_v1
        WHERE operation_key=:key ORDER BY product_id
    """), {"key": OPERATION}).scalars().all()
    if previous:
        if previous != sorted(by_id):
            raise RuntimeError("Partial prior audit; refusing changes")
        renamed = db.session.execute(text("""
            SELECT id, name FROM products WHERE id = ANY(:ids) ORDER BY id
        """), {"ids": sorted(by_id)}).all()
        if any(name != by_id[id_]["new_latin"] for id_, name in renamed):
            raise RuntimeError("Existing Alfa audit conflicts with current DB")
        db.session.commit()
        return {"status": "already_applied", "skus": len(previous)}
    all_alfa = db.session.execute(text("""
        SELECT p.id, p.name, p.container, p.category_id,
               p.manufacturer_id, a.previous_name original_uk
        FROM products p
        LEFT JOIN product_name_latin_audit a ON a.product_id = p.id
        WHERE p.manufacturer_id = 24 AND NOT p.is_archived
        ORDER BY p.id FOR UPDATE OF p
    """)).mappings().all()
    if len(all_alfa) != 114:
        raise RuntimeError("Expected all 114 current Alfa SKUs")
    lookup = {p["id"]: p for p in all_alfa}
    for id_, fix in by_id.items():
        p = lookup.get(id_)
        if (not p or p["name"] != fix["old_latin"]
                or p["container"] != fix["container"]
                or p["original_uk"] != fix["original_uk"]):
            raise RuntimeError(f"Alfa product changed since review: ID {id_}")
    prospective = set()
    for p in all_alfa:
        c = by_id.get(p["id"])
        name = (c["new_latin"] if c else p["name"]).casefold()
        k = (name, p["category_id"], (p["container"] or "").casefold())
        if k in prospective:
            raise RuntimeError(f"Product name/pack/category collision: {k}")
        prospective.add(k)
    with db.session.begin_nested():
        for id_ in sorted(by_id):
            c = by_id[id_]
            db.session.execute(text("""
                INSERT INTO public.alfa_2026_name_review_audit_v1
                  (product_id,operation_key,original_uk_before,
                   original_uk_corrected,old_latin,corrected_latin,
                   original_container,manufacturer_en_source)
                VALUES (:id,:operation,:uk,:correct_uk,:old,:new,:container,:source)
            """), {"id": id_, "operation": OPERATION,
                   "uk": c["original_uk"],
                   "correct_uk": c["corrected_uk"],
                   "old": c["old_latin"],
                   "new": c["new_latin"],
                   "container": c["container"],
                   "source": c["source_url"]})
            db.session.execute(text("""
                UPDATE products SET name=:new WHERE id=:id
            """), {"id": id_, "new": c["new_latin"]})
    db.session.commit()
    return {"status": "corrected", "skus": len(by_id),
            "manufacturer": "Alfa Smart Agro"}
