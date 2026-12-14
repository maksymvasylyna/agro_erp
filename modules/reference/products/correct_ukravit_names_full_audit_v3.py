"""Conservative Ukravit trade-name correction after complete 2026 catalog audit.

Only exact product IDs and 'name' change. Never recreates SKUs or touches
the category, pack, formulation, manufacturer, composition or plan references.
Safe across repeated app starts; keeps an append-only correction journal.
"""
import json
import os
from pathlib import Path
from sqlalchemy import text
from extensions import db

SOURCE = Path(__file__).with_name("ukravit_names_full_audit_v3.review.json")
APPROVAL_GATE = "APPROVE_UKRAVIT_7_NAMES_12_SKUS_AUDIT_V3"
OPERATION = "ukravit_2026_full_name_audit_v3"

def apply(manifest):
    if os.getenv("AGROERP_UKRAVIT_FULL_AUDIT_APPROVAL") != APPROVAL_GATE:
        raise RuntimeError("Second-key explicit approval is missing")
    corrections = manifest.get("corrections", [])
    if (manifest.get("manufacturer") != "Ukravit"
            or manifest.get("sku_total_expected") != 155
            or manifest.get("products_total_expected") != 590
            or manifest.get("operation_key") != OPERATION
            or len(corrections) != 7
            or sum(len(x.get("ids", [])) for x in corrections) != 11):
        raise RuntimeError("Manifest preflight: wrong expected scope")
    if db.engine.dialect.name != "postgresql":
        raise RuntimeError("Requires PostgreSQL")
    by_id = {}
    for x in corrections:
        if (not x.get("uk") or not x.get("old") or not x.get("next")
                or not x["next"].isascii() or x["old"] == x["next"]
                or not x.get("url", "").startswith("https://")):
            raise RuntimeError("Invalid review entry")
        for id_ in x["ids"]:
            if id_ in by_id:
                raise RuntimeError("Duplicate product ID in correction list")
            by_id[id_] = x
    if len(by_id) != 11:
        raise RuntimeError("Not exactly 11 SKU IDs")
    db.session.execute(text("SELECT pg_advisory_xact_lock(381529, 20261222)"))
    totals = db.session.execute(text("""
        SELECT (SELECT COUNT(*) FROM products WHERE NOT is_archived) AS all_count,
               (SELECT COUNT(*) FROM products p JOIN manufacturers m
                  ON p.manufacturer_id=m.id WHERE NOT p.is_archived
                  AND m.name='Ukravit') AS uk_count,
               (SELECT COUNT(*) FROM product_name_latin_audit
                  WHERE manufacturer='Ukravit') AS first_pass_audit
    """)).mappings().one()
    if dict(totals) != {"all_count":590, "uk_count":155, "first_pass_audit":155}:
        raise RuntimeError(f"Database baseline mismatch: {dict(totals)}")
    db.session.execute(text("""
        CREATE TABLE IF NOT EXISTS public.ukravit_full_name_review_audit_v3 (
            product_id bigint PRIMARY KEY REFERENCES public.products(id),
            operation_key text NOT NULL,
            original_uk text NOT NULL,
            prior_latin text NOT NULL,
            confirmed_latin text NOT NULL,
            reason text NOT NULL,
            source_url text NOT NULL,
            confidence text NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """))
    prior = db.session.execute(text("""
        SELECT product_id FROM public.ukravit_full_name_review_audit_v3
        WHERE operation_key=:key ORDER BY product_id
    """),{"key":OPERATION}).scalars().all()
    if prior:
        if prior != sorted(by_id):
            raise RuntimeError("Partial audit exists; refusing all subsequent writes")
        existing = db.session.execute(text("""
            SELECT id,name FROM products WHERE id = ANY(:ids) ORDER BY id
        """),{"ids":sorted(by_id)}).all()
        if any(name != by_id[id_]["next"] for id_,name in existing):
            raise RuntimeError("Previously applied audit conflicts with live product names")
        db.session.commit()
        return {"status":"already_applied","renamed_skus":len(prior)}
    current = db.session.execute(text("""
        SELECT p.id,p.name,p.container,p.category_id,
               m.name manufacturer,a.previous_name original_uk
        FROM products p JOIN manufacturers m ON m.id=p.manufacturer_id
        JOIN product_name_latin_audit a ON a.product_id=p.id
        WHERE NOT p.is_archived AND m.name='Ukravit'
        ORDER BY p.id FOR UPDATE OF p
    """)).mappings().all()
    if len(current) != 155:
        raise RuntimeError("Missing Ukravit SKUs before correction")
    db_ids = {p["id"]: p for p in current}
    for id_, entry in by_id.items():
        p = db_ids.get(id_)
        if (not p or p["original_uk"] != entry["uk"] or
                p["name"] != entry["old"]):
            raise RuntimeError(f"Live product differs from review manifest, ID {id_}")
    future=set()
    for p in current:
        renamed = by_id[p["id"]]["next"] if p["id"] in by_id else p["name"]
        key = (renamed.casefold(),p["category_id"],(p["container"] or "").casefold())
        if key in future:
            raise RuntimeError(f"SKU name/category/pack collision {key}")
        future.add(key)
    with db.session.begin_nested():
        for id_ in sorted(by_id):
            r=by_id[id_]
            db.session.execute(text("""
                INSERT INTO public.ukravit_full_name_review_audit_v3
                  (product_id,operation_key,original_uk,prior_latin,
                   confirmed_latin,reason,source_url,confidence)
                VALUES (:id,:op,:uk,:old,:new,:reason,:url,:confidence)
            """),{"id":id_,"op":OPERATION,"uk":r["uk"],"old":r["old"],
                   "new":r["next"],"reason":r["reason"],
                   "url":r["url"],"confidence":r["confidence"]})
            db.session.execute(text("""
                UPDATE products SET name=:new WHERE id=:id
            """),{"id":id_,"new":r["next"]})
    db.session.commit()
    return {"status":"corrected","reviewed_names":len(corrections),
            "renamed_skus":len(by_id)}
