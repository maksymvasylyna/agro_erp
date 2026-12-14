"""One-product, id-preserving naming correction: Alfa Smart Agro Хаммер.

Manufacturer English website identifies the florasulam 250 g/kg, WG, 0.5 kg
product as 'Hummer'. It lists the separate 5 L Hammer Duo as 'Hammer Duo'.
Only product ID 436 is modified; no other columns, products or plan links.
Requires two explicit operational environment switches.
"""
import os
from sqlalchemy import text
from extensions import db

APPROVAL = "APPROVE_ONLY_ALFA_436_HUMMER_20261214"
OPERATION = "alfa_2026_hummer_single_sku_20261214"
SOURCE = "https://alfasmartagro.com/en/catalog/gerbitsidi/hammer/"


def apply():
    if os.getenv("AGROERP_ALFA_HUMMER_APPROVED") != APPROVAL:
        raise RuntimeError("Missing explicit second approval key for Alfa Hummer")
    if db.engine.dialect.name != "postgresql":
        raise RuntimeError("Requires PostgreSQL")
    db.session.execute(text("SELECT pg_advisory_xact_lock(381529, 20261225)"))
    totals = db.session.execute(text("""
        SELECT
            (SELECT COUNT(*) FROM products WHERE NOT is_archived) n_all,
            (SELECT COUNT(*) FROM products
             WHERE manufacturer_id=24 AND NOT is_archived) n_alfa,
            (SELECT COUNT(*) FROM public.alfa_2026_name_review_audit_v1) n_prior_review,
            (SELECT COUNT(*) FROM products
             WHERE manufacturer_id=24 AND name='Hummer' AND id<>436) n_hummer_collision,
            (SELECT COUNT(*) FROM products
             WHERE id=437 AND manufacturer_id=24 AND name='Hammer Duo'
               AND container='5 л') n_duo
    """)).mappings().one()
    if dict(totals) != {
        "n_all": 590, "n_alfa": 114, "n_prior_review": 34,
        "n_hummer_collision": 0, "n_duo": 1,
    }:
        raise RuntimeError(f"Alfa preflight mismatch; refusing write: {dict(totals)}")
    db.session.execute(text("""
        CREATE TABLE IF NOT EXISTS public.alfa_hummer_single_name_audit_20261214 (
            product_id bigint PRIMARY KEY REFERENCES products(id),
            operation_key text NOT NULL,
            original_uk text NOT NULL,
            previous_latin text NOT NULL,
            new_latin text NOT NULL,
            source_url text NOT NULL,
            applied_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """))
    row = db.session.execute(text("""
        SELECT p.id,p.name,p.container,p.formulation_code,p.composition,
               p.category_id,p.manufacturer_id,p.is_archived,
               a.previous_name AS source_uk
        FROM products p
        JOIN product_name_latin_audit a ON a.product_id=p.id
        WHERE p.id=436
        FOR UPDATE OF p
    """)).mappings().one()
    expected = (row["id"] == 436
        and row["source_uk"] == "Хаммер"
        and row["container"] == "0,5 кг"
        and row["formulation_code"] == "WG"
        and row["composition"] == "флорасулам 250 г/кг"
        and row["manufacturer_id"] == 24
        and row["category_id"] == 4
        and row["is_archived"] is False)
    if not expected:
        raise RuntimeError(f"Target product 436 no longer matches catalog: {dict(row)}")
    audited = db.session.execute(text("""
        SELECT operation_key,original_uk,previous_latin,new_latin,source_url
        FROM public.alfa_hummer_single_name_audit_20261214
        WHERE product_id=436
    """)).mappings().first()
    if audited:
        if (row["name"]!="Hummer" or dict(audited)!={
            "operation_key": OPERATION, "original_uk": "Хаммер",
            "previous_latin": "Khammer", "new_latin": "Hummer",
            "source_url": SOURCE,
        }):
            raise RuntimeError("Prior Hummer correction conflicts with database")
        db.session.commit()
        return {"status": "already_applied", "skus": 1, "product_id": 436}
    if row["name"] != "Khammer":
        raise RuntimeError(f"Target name changed; refusing write: {row['name']}")
    db.session.execute(text("""
        INSERT INTO public.alfa_hummer_single_name_audit_20261214
            (product_id,operation_key,original_uk,previous_latin,new_latin,source_url)
        VALUES (436,:op,'Хаммер','Khammer','Hummer',:src)
    """), {"op": OPERATION, "src": SOURCE})
    db.session.execute(text("""
        UPDATE products SET name='Hummer'
        WHERE id=436 AND manufacturer_id=24 AND name='Khammer'
    """))
    final = db.session.execute(text("""
        SELECT COUNT(*) FROM products
        WHERE id=436 AND manufacturer_id=24 AND name='Hummer'
    """)).scalar_one()
    if final != 1:
        raise RuntimeError("Hummer final write verification failed")
    db.session.commit()
    return {"status": "corrected", "skus": 1, "product_id": 436}
