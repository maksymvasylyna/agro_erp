"""One-time audited correction of mistranscribed Ukravit 'Асгард'.
Only products.name changes. All historical spellings remain in audit.
"""
import os
from sqlalchemy import text
from extensions import db

GATE = "VERIFY_ASGARD_2_SKUS_20261214"
KEY = "ukravit_asgard_canonical_name_20261214"
SOURCE = "https://www.ukravit.ua/media/catalog/Catalog2026.pdf#page=119"
PRODUCTS = {296: "5 л", 297: "10 л"}

def apply():
    if os.getenv("AGROERP_UKRAVIT_ASGARD_APPROVED") != GATE:
        raise RuntimeError("Missing second approval key for Asgard correction")
    if db.engine.dialect.name != "postgresql":
        raise RuntimeError("PostgreSQL is required")
    db.session.execute(text("SELECT pg_advisory_xact_lock(381529, 20261221)"))
    n = db.session.execute(text("""
        SELECT COUNT(*) FROM products WHERE NOT is_archived
    """)).scalar()
    if n != 590:
        raise RuntimeError("Unexpected product count; no changes applied")
    db.session.execute(text("""
        CREATE TABLE IF NOT EXISTS public.ukravit_asgard_correction_audit (
           product_id bigint PRIMARY KEY REFERENCES public.products(id),
           operation_key text NOT NULL,
           old_latin_name text NOT NULL,
           corrected_latin_name text NOT NULL,
           old_original_uk text NOT NULL,
           canonical_original_uk text NOT NULL,
           source_url text NOT NULL,
           applied_at timestamptz DEFAULT CURRENT_TIMESTAMP NOT NULL
        )
    """))
    prior = db.session.execute(text("""
        SELECT product_id FROM public.ukravit_asgard_correction_audit
        WHERE operation_key=:op ORDER BY product_id
    """), {"op": KEY}).scalars().all()
    if prior:
        if prior != [296, 297]:
            raise RuntimeError(f"Incomplete prior fix: {prior}")
        existing = db.session.execute(text("""
            SELECT id,name FROM products WHERE id IN (296,297) ORDER BY id
        """)).all()
        if any(name != "Asgard" for _,name in existing):
            raise RuntimeError("Prior audit conflicts with live names")
        db.session.commit()
        return {"status": "already_applied", "count": 2}
    rows = db.session.execute(text("""
        SELECT p.id, p.name, p.container, p.composition, p.formulation_code,
               m.name AS manufacturer, a.previous_name AS original_uk
        FROM public.products p
        JOIN public.manufacturers m ON m.id=p.manufacturer_id
        JOIN public.product_name_latin_audit a ON a.product_id=p.id
        WHERE p.id IN (296,297) AND NOT p.is_archived
        ORDER BY p.id FOR UPDATE OF p
    """)).mappings().all()
    if len(rows) != 2:
        raise RuntimeError("Expected exact two original products")
    for p in rows:
        if (p["manufacturer"] != "Ukravit" or p["name"] != "Astard"
                or p["container"] != PRODUCTS.get(p["id"])
                or p["original_uk"] != "Астард"
                or p["formulation_code"] != "SL"
                or "мепікват" not in p["composition"].casefold()
                or "метконазол" not in p["composition"].casefold()):
            raise RuntimeError(f"Unexpected baseline for product {p['id']}")
    existing = db.session.execute(text("""
        SELECT count(*) FROM products p
        JOIN manufacturers m ON m.id=p.manufacturer_id
        WHERE m.name='Ukravit' AND p.name='Asgard' AND NOT p.is_archived
    """)).scalar()
    if existing:
        raise RuntimeError("Asgard already exists: refusing potential duplicate")
    with db.session.begin_nested():
        for p in rows:
            db.session.execute(text("""
                INSERT INTO public.ukravit_asgard_correction_audit
                (product_id, operation_key, old_latin_name, corrected_latin_name,
                 old_original_uk, canonical_original_uk, source_url)
                VALUES (:id,:op,:old,:new,:old_uk,:new_uk,:url)
            """), {"id":p["id"],"op":KEY,"old":"Astard","new":"Asgard",
                   "old_uk":"Астард","new_uk":"Асгард","url":SOURCE})
            db.session.execute(text("""
                UPDATE public.products SET name='Asgard' WHERE id=:id
            """), {"id":p["id"]})
    db.session.commit()
    return {"status":"corrected","count":len(rows)}
