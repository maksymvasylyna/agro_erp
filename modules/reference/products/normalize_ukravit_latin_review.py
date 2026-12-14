"""Safe additive correction of Ukravit Latin product names (no ID recreation).

All edits are made in one Postgres transaction. The original product ID,
source Cyrillic spelling and prior Latin name remain in audit records.

Only reviewed mappings are applied; provisional suggestions remain in Sheet.
"""
import json
import os
from pathlib import Path
from sqlalchemy import text
from extensions import db

SOURCE = Path(__file__).with_name("ukravit_latin_corrections_20261214.review.json")
GATE = "UKRAVIT_LATIN_REVIEWED_19_20261214"
KEY = "ukravit_latin_spellings_reviewed_20261214_v1"

def validate(payload):
    errors = []
    if payload.get("manufacturer") != "Ukravit" or payload.get("base_total") != 590:
        errors.append("Wrong manufacturer or expected total")
    reviewed = [x for x in payload.get("corrections",[]) if x["confidence"]=="reviewed"]
    if len(reviewed)!=19:
        errors.append("Unexpected approved spelling count")
    originals=set()
    targets=set()
    for x in payload.get("corrections",[]):
        old=x.get("current_name","")
        new=x.get("new_name","")
        if not old or not new or old==new or any(ord(c)>127 for c in new):
            errors.append("Invalid Latin rename: "+repr(x))
        if old.casefold() in originals:
            errors.append("Duplicate source name: "+old)
        originals.add(old.casefold())
        if new.casefold() in targets:
            errors.append("Duplicate resulting name: "+new)
        targets.add(new.casefold())
    return errors

def apply(payload):
    if os.getenv("UKRAVIT_LATIN_CORRECTIONS_APPROVED")!=GATE:
        raise RuntimeError("Missing explicit two-key approval for reviewed Latin names")
    errors=validate(payload)
    if errors:
        raise RuntimeError("Preflight validation failed: "+"; ".join(errors))
    if db.engine.dialect.name!="postgresql":
        raise RuntimeError("Postgres required")
    db.session.execute(text("SELECT pg_advisory_xact_lock(381529, 20261219)"))
    baseline=dict(db.session.execute(text("""
        SELECT m.name, count(*) FROM products p
        JOIN manufacturers m ON m.id=p.manufacturer_id
        WHERE NOT p.is_archived GROUP BY m.name
    """)).all())
    expected={"ADAMA":80,"Alfa Smart Agro":114,"Bayer":75,"Corteva":58,"Syngenta":108,"Ukravit":155}
    if baseline!=expected:
        raise RuntimeError(f"Production baseline changed: {baseline}")
    remaining=db.session.execute(text("""
        SELECT count(*) FROM products WHERE NOT is_archived
          AND name ~ '[А-Яа-яІіЇїЄєҐґ]'
    """)).scalar()
    if remaining:
        raise RuntimeError(f"Prior Latin normalization incomplete: {remaining}")

    # Check legacy original-name audit is present, ensuring reversible chains.
    old_count=db.session.execute(text("""
        SELECT count(*) FROM public.product_name_latin_audit
        WHERE manufacturer='Ukravit'
    """)).scalar()
    if old_count!=155:
        raise RuntimeError(f"Missing first-pass Ukravit name audit: {old_count}")
    db.session.execute(text("""
        CREATE TABLE IF NOT EXISTS public.ukravit_latin_spelling_audit (
          product_id integer PRIMARY KEY REFERENCES public.products(id),
          operation_key text NOT NULL,
          previous_latin_name text NOT NULL,
          corrected_latin_name text NOT NULL,
          original_uk_name text NOT NULL,
          reason text NOT NULL,
          source_url text NOT NULL,
          reviewed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """))
    prior=db.session.execute(text("""
        SELECT count(*) FROM public.ukravit_latin_spelling_audit WHERE operation_key=:k
    """),{"k":KEY}).scalar()
    if prior:
        db.session.rollback()
        return {"status":"already_applied","renamed_skus":prior}

    products=db.session.execute(text("""
        SELECT p.id, p.name, p.container,p.category_id,
               a.previous_name AS original_uk_name
        FROM products p JOIN manufacturers m ON m.id=p.manufacturer_id
        JOIN public.product_name_latin_audit a ON a.product_id=p.id
        WHERE m.name='Ukravit' AND NOT p.is_archived
        ORDER BY p.id FOR UPDATE OF p
    """)).mappings().all()
    names={x["current_name"]:x for x in payload["corrections"]
           if x["confidence"]=="reviewed"}
    by_source={}
    for p in products:
        by_source.setdefault(p["name"],[]).append(p)
    if any(k not in by_source for k in names):
        raise RuntimeError("Outdated current Ukravit names; refusing to apply")
    for old,mapping in names.items():
        if any(p["original_uk_name"]!=mapping["original_uk"]
               for p in by_source[old]):
            raise RuntimeError("Original Cyrillic name mismatch: "+old)
    future=set()
    for p in products:
        name=names[p["name"]]["new_name"] if p["name"] in names else p["name"]
        key=(name.casefold(),p["category_id"],(p["container"] or "").casefold())
        if key in future:
            raise RuntimeError(f"Rename would create SKU collision {key}")
        future.add(key)
    changes=[p for p in products if p["name"] in names]
    if len(changes)!=27:
        raise RuntimeError(f"Expected 27 approved SKU changes, found {len(changes)}")
    with db.session.begin_nested():
        for p in changes:
            m=names[p["name"]]
            db.session.execute(text("""
                INSERT INTO public.ukravit_latin_spelling_audit
                  (product_id,operation_key,previous_latin_name,corrected_latin_name,
                   original_uk_name,reason,source_url)
                VALUES (:id,:op,:old,:new,:original,:reason,:url)
            """),{"id":p["id"],"op":KEY,"old":p["name"],"new":m["new_name"],
                   "original":m["original_uk"],"reason":m["reason"],
                   "url":m["source_url"]})
            db.session.execute(text("UPDATE products SET name=:new WHERE id=:id"),
                               {"new":m["new_name"],"id":p["id"]})
    db.session.commit()
    return {"status":"corrected","reviewed_names":len(names),"renamed_skus":len(changes)}
