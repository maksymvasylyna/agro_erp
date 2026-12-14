"""Controlled, reversible rename of product *labels*, preserving all product IDs.

Run:
  python -m modules.reference.products.normalize_latin_names --check
  AGROERP_LATIN_NAMES_APPROVED=LATINIZE_476_20261214 python -m modules.reference.products.normalize_latin_names --apply

Only products.name is updated. Old names are stored by product ID in
public.product_name_latin_audit. All other product fields and relations remain.
"""
from __future__ import annotations
import argparse
import json
import os
import re
from collections import Counter
from pathlib import Path
from sqlalchemy import text, func
from app import create_app
from extensions import db
from modules.reference.products.models import Product
from modules.reference.manufacturers.models import Manufacturer

SOURCE = Path(__file__).with_name("latin_names_20261214.review.json")
GATE = "LATINIZE_476_20261214"
AUDIT_KEY = "products_latin_names_20261214_v1"
CYRILLIC = re.compile(r"[А-Яа-яІіЇїЄєҐґ]")
EXPECTED = {
    "Syngenta": 108, "Ukravit": 155, "Bayer": 75,
    "Alfa Smart Agro": 114, "ADAMA": 80, "Corteva": 58,
}

def validate(manifest):
    errors = []
    rows = manifest.get("rows", [])
    if manifest.get("base_active_products") != 590 or len(rows) != 404:
        errors.append("Unexpected source cardinality / active count")
    seen = set()
    mapped = Counter()
    for i, row in enumerate(rows, 1):
        maker, old, new = (str(row.get(k, "")).strip()
                           for k in ("manufacturer", "old_name", "new_name"))
        if maker not in EXPECTED or not old or not CYRILLIC.search(old):
            errors.append(f"entry {i}: invalid manufacturer or old name")
        if not new or CYRILLIC.search(new) or not re.fullmatch(r"[A-Za-z0-9 .+\-()]+", new):
            errors.append(f"entry {i}: new label must use Latin only: {new!r}")
        key = (maker.casefold(), old.casefold())
        if key in seen:
            errors.append(f"entry {i}: duplicated original name {maker} {old}")
        seen.add(key)
        mapped[maker] += 1
    if sum(mapped.values()) != 404:
        errors.append("Mapping names count mismatch")
    return errors

def inspect(manifest):
    errors = validate(manifest)
    return {"mapping_names": len(manifest["rows"]), "manufacturer_names":
            dict(Counter(x["manufacturer"] for x in manifest["rows"])),
            "errors": errors}

def apply(manifest):
    if os.getenv("AGROERP_LATIN_NAMES_APPROVED") != GATE:
        raise RuntimeError("Rename disabled: explicit guarded approval missing")
    errors = validate(manifest)
    if errors:
        raise RuntimeError("Manifest fails validation: " + "; ".join(errors[:20]))
    if db.engine.dialect.name != "postgresql":
        raise RuntimeError("Production only: PostgreSQL is required")

    # Serialise across workers: PostgreSQL transaction-scoped advisory lock.
    db.session.execute(text("SELECT pg_advisory_xact_lock(381529, 20261214)"))
    db.session.execute(text("""
        CREATE TABLE IF NOT EXISTS public.product_name_latin_audit (
            product_id integer PRIMARY KEY REFERENCES public.products(id),
            operation_key text NOT NULL,
            manufacturer text NOT NULL,
            previous_name text NOT NULL,
            latin_name text NOT NULL,
            method text NOT NULL,
            changed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """))
    previous = db.session.execute(text("""
        SELECT COUNT(*) FROM public.product_name_latin_audit
        WHERE operation_key = :operation
    """), {"operation": AUDIT_KEY}).scalar()
    if previous:
        db.session.rollback()
        return {"status": "already_applied", "previously_renamed": previous}

    counts = dict(db.session.execute(text("""
        SELECT m.name, COUNT(*) FROM public.products p
        JOIN public.manufacturers m ON m.id = p.manufacturer_id
        WHERE p.is_archived = false GROUP BY m.name
    """)).all())
    if counts != EXPECTED or sum(counts.values()) != 590:
        raise RuntimeError(f"Unexpected production baseline: {counts}")

    candidates = db.session.execute(text("""
        SELECT p.id, m.name AS manufacturer, p.name AS old_name, p.container,
               p.category_id
        FROM public.products p
        JOIN public.manufacturers m ON m.id=p.manufacturer_id
        WHERE NOT p.is_archived
        ORDER BY p.id FOR UPDATE OF p
    """)).mappings().all()
    by_source = {}
    for p in candidates:
        by_source.setdefault((p["manufacturer"], p["old_name"]), []).append(p)
    mapping = {(m["manufacturer"], m["old_name"]): m
               for m in manifest["rows"]}
    affected = [p for p in candidates if (p["manufacturer"], p["old_name"]) in mapping]
    if len(affected) != 476 or len({p["id"] for p in affected}) != 476:
        raise RuntimeError(f"Unexpected rename count: {len(affected)}")
    missing = set(mapping) - set(by_source)
    if missing:
        raise RuntimeError(f"Missing product names: {sorted(missing)[:10]}")
    leftovers = [p for p in candidates if CYRILLIC.search(p["old_name"])
                 and (p["manufacturer"], p["old_name"]) not in mapping]
    if leftovers:
        raise RuntimeError(f"Unmapped Cyrillic products: {leftovers[:8]}")

    # Simulate the final complete product list to protect uniqueness of
    # (manufacturer, lower(name), category, packaging).
    target = set()
    for p in candidates:
        m = mapping.get((p["manufacturer"], p["old_name"]))
        name = m["new_name"] if m else p["old_name"]
        k = (p["manufacturer"].casefold(), name.casefold(), p["category_id"],
             (p["container"] or "").casefold().strip())
        if k in target:
            raise RuntimeError(f"Would create duplicate product: {k}")
        target.add(k)
        if CYRILLIC.search(name):
            raise RuntimeError(f"Final name still contains Cyrillic: {name}")

    with db.session.begin_nested():
        for p in affected:
            m = mapping[(p["manufacturer"], p["old_name"])]
            db.session.execute(text("""
                INSERT INTO public.product_name_latin_audit
                   (product_id, operation_key, manufacturer,
                    previous_name, latin_name, method)
                VALUES (:id, :operation, :maker, :old, :new, :method)
            """), {"id": p["id"], "operation": AUDIT_KEY,
                    "maker": p["manufacturer"], "old": p["old_name"],
                    "new": m["new_name"], "method": m["method"]})
            db.session.execute(text("""
                UPDATE public.products SET name = :latin WHERE id = :id
            """), {"latin": m["new_name"], "id": p["id"]})
    db.session.commit()
    return {"status": "renamed", "count": len(affected), "audit": AUDIT_KEY}

def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    manifest = json.loads(SOURCE.read_text(encoding="utf-8"))
    if args.check:
        report = inspect(manifest)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        if report["errors"]:
            raise SystemExit(1)
        return
    app = create_app()
    with app.app_context():
        try:
            print(json.dumps(apply(manifest), ensure_ascii=False))
        except Exception:
            db.session.rollback()
            raise

if __name__ == "__main__":
    main()
