"""Conservative second pass for Ukravit trading names; names only.
Run on startup only when two independent Render flags are both set.
Requires exact prior names and linked original Ukrainian names; all-or-nothing.
"""
import json
import os
from pathlib import Path
from sqlalchemy import text
from extensions import db

SOURCE = Path(__file__).with_name("ukravit_trade_spellings_20261214_v2.review.json")
GATE = "UKRAVIT_TRADE_REVIEW_15_20261214_V2"
KEY = "ukravit_trade_spellings_20261214_v2"

def apply(payload):
    if os.getenv("UKRAVIT_TRADE_REVIEW_APPROVED") != GATE:
        raise RuntimeError("Missing second approval flag")
    corrections = payload.get("corrections", [])
    if (payload.get("manufacturer") != "Ukravit" or
            payload.get("base_total") != 590 or
            payload.get("manufacturer_skus") != 155 or len(corrections) != 15 or
            payload.get("operation_key") != KEY):
        raise RuntimeError("Manifest expectations failed")
    changes = {}
    for entry in corrections:
        old, new = entry.get("current_name"), entry.get("new_name")
        if (not old or not new or old == new or
                not new.isascii() or old in changes or
                not entry.get("original_uk") or
                not entry.get("source_url","").startswith("https://")):
            raise RuntimeError("Invalid or duplicate spelling entry")
        changes[old] = entry
    if len({entry["new_name"].casefold() for entry in corrections}) != 15:
        raise RuntimeError("New trading names collide")
    if db.engine.dialect.name != "postgresql":
        raise RuntimeError("PostgreSQL required")
    db.session.execute(text("SELECT pg_advisory_xact_lock(381529, 20261220)"))
    baseline = dict(db.session.execute(text("""
       SELECT m.name, count(*) FROM products p
       JOIN manufacturers m ON m.id=p.manufacturer_id
       WHERE NOT p.is_archived GROUP BY m.name
    """)).all())
    expected = {"ADAMA":80, "Alfa Smart Agro":114, "Bayer":75,
                "Corteva":58, "Syngenta":108, "Ukravit":155}
    if baseline != expected:
        raise RuntimeError(f"Production counts changed: {baseline}")
    originals = db.session.execute(text("""
        SELECT count(*) FROM public.product_name_latin_audit
        WHERE manufacturer='Ukravit'
    """)).scalar()
    if originals != 155:
        raise RuntimeError(f"Original product audit incomplete: {originals}")
    db.session.execute(text("""
        CREATE TABLE IF NOT EXISTS public.ukravit_latin_spelling_audit_v2 (
           product_id bigint NOT NULL REFERENCES public.products(id),
           operation_key text NOT NULL,
           previous_latin_name text NOT NULL,
           corrected_latin_name text NOT NULL,
           original_uk_name text NOT NULL,
           source_url text NOT NULL,
           reason text NOT NULL,
           reviewed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
           PRIMARY KEY (product_id, operation_key)
        )
    """))
    already = db.session.execute(text("""
        SELECT count(*) FROM public.ukravit_latin_spelling_audit_v2
        WHERE operation_key=:op
    """), {"op":KEY}).scalar()
    if already:
        db.session.rollback()
        if already != 19:
            raise RuntimeError(f"Partial audit unexpectedly found: {already}")
        return {"status":"already_applied","renamed_skus":already}
    products = db.session.execute(text("""
        SELECT p.id,p.name,p.category_id,p.container,
               a.previous_name AS original_uk
        FROM public.products p
        JOIN public.manufacturers m ON m.id=p.manufacturer_id
        JOIN public.product_name_latin_audit a ON a.product_id=p.id
        WHERE m.name='Ukravit' AND NOT p.is_archived
        ORDER BY p.id FOR UPDATE OF p
    """)).mappings().all()
    if len(products) != 155:
        raise RuntimeError(f"Missing Ukravit products: {len(products)}")
    found = {p["name"] for p in products}
    if set(changes) - found:
        raise RuntimeError(f"Obsolete Latin labels: {set(changes)-found}")
    future = set()
    selected = []
    for p in products:
        mapping = changes.get(p["name"])
        if mapping and mapping["original_uk"] != p["original_uk"]:
            raise RuntimeError(f"Original name mismatch on product ID {p['id']}")
        new = mapping["new_name"] if mapping else p["name"]
        key = (new.casefold(), p["category_id"], (p["container"] or "").casefold())
        if key in future:
            raise RuntimeError(f"SKU collision after renaming: {key}")
        future.add(key)
        if mapping:
            selected.append((p,mapping))
    if len(selected) != 19:
        raise RuntimeError(f"Expected 19 SKU changes, got {len(selected)}")
    with db.session.begin_nested():
        for p, mapping in selected:
            db.session.execute(text("""
                INSERT INTO public.ukravit_latin_spelling_audit_v2
                (product_id,operation_key,previous_latin_name,corrected_latin_name,
                 original_uk_name,source_url,reason)
                VALUES (:id,:op,:old,:new,:uk,:url,:reason)
            """), {"id":p["id"],"op":KEY,"old":p["name"],
                   "new":mapping["new_name"],"uk":p["original_uk"],
                   "url":mapping["source_url"],"reason":mapping["reason"]})
            db.session.execute(text("""
               UPDATE public.products SET name=:new WHERE id=:id
            """), {"new":mapping["new_name"],"id":p["id"]})
    db.session.commit()
    return {"status":"corrected","reviewed_names":len(changes),
            "renamed_skus":len(selected)}
