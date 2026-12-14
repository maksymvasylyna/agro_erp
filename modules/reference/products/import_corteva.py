"""Corteva 2026 controlled product import: audit first, never automatic.

Usage:
    python -m modules.reference.products.import_corteva --check
    # Once the complete source is independently verified and reviewed:
    CORTEVA_IMPORT_APPROVED=CORTEVA_2026_SOURCE_AUDITED \
      python -m modules.reference.products.import_corteva --apply

The verified manifest requires a separate explicit approval flag.
The import is explicit and does not run automatically without the deployment gate.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from collections import Counter
from pathlib import Path
from sqlalchemy import func, text
from app import create_app
from extensions import db
from modules.reference.products.models import Product, ActiveIngredient, ProductIngredient
from modules.reference.products.catalog_import import sync_components
from modules.reference.categories.models import Category
from modules.reference.groups.models import Group
from modules.reference.manufacturers.models import Manufacturer
from modules.reference.units.models import Unit

SOURCE = Path(__file__).with_name("corteva_catalog_2026.review.json")
AUDITED = "SOURCE_CATALOG_VERIFIED_PENDING_IMPORT_TEST"
GATE = "CORTEVA_2026_SOURCE_AUDITED"
IMPORT_KEY = "corteva_ua_catalog_verified_subset_2026_v1"
REQUIRED = ("name", "category", "group", "manufacturer", "unit",
            "container", "formulation_name", "composition", "source_url")
COMPOSITION = re.compile(r"^(.+?)\s+(\d+(?:[.,]\d+)?)\s*(г/л|г/кг|мг/л|мг/кг|%|КУО/мл|КУО/г)$", re.I)
PACK = re.compile(r"^(\d+(?:[.,]\d+)?)\s*(л|кг)$", re.I)


def validate(payload):
    rows = payload.get("products")
    errors = []
    if not isinstance(rows, list) or not rows:
        return ["Missing products array"]
    seen = set()
    for i, row in enumerate(rows, 1):
        for key in REQUIRED:
            if not str(row.get(key, "")).strip():
                errors.append(f"row {i}: missing {key}")
        if row.get("manufacturer") != "Corteva":
            errors.append(f"row {i}: unexpected manufacturer")
        unit = row.get("unit")
        pack = PACK.fullmatch(str(row.get("container", "")).strip())
        if not pack or pack.group(2).lower() != str(unit).lower():
            errors.append(f"row {i}: package/unit mismatch")
        key = tuple(str(row.get(k, "")).strip().casefold()
                    for k in ("name", "manufacturer", "category", "container"))
        if key in seen:
            errors.append(f"row {i}: duplicated product variant")
        seen.add(key)
        if row.get("formulation_code") and not re.fullmatch(
            r"[A-Za-zА-Яа-яІіЇїЄєҐґ0-9]{1,8}", str(row["formulation_code"])
        ):
            errors.append(f"row {i}: invalid formulation code")
        for component in str(row.get("composition", "")).split(";"):
            if not COMPOSITION.fullmatch(component.strip()):
                # Non-chemical additives can lack concentrations; flag, not invent.
                if "концентрацію не наведено" not in component:
                    errors.append(f"row {i}: unparseable composition: {component[:65]}")
    return errors


def report(payload):
    rows = payload.get("products", [])
    print(json.dumps({
        "quality": payload.get("quality"),
        "variants": len(rows),
        "unique_names": len({str(p["name"]).casefold() for p in rows}),
        "categories": dict(Counter(p["category"] for p in rows)),
        "errors": validate(payload),
    }, ensure_ascii=False, indent=2))


def apply(payload):
    if payload.get("quality") != AUDITED:
        raise RuntimeError("Import blocked: manifest must be independently audited")
    if os.getenv("Corteva_IMPORT_APPROVED") != GATE:
        raise RuntimeError("Import blocked: explicit one-shot approval flag missing")
    errors = validate(payload)
    if errors:
        raise RuntimeError("Import blocked by validation: " + "; ".join(errors[:20]))
    rows = payload["products"]
    if len(rows) != 54 or len({r["name"].casefold() for r in rows}) != 47:
        raise RuntimeError("Corteva source cardinality mismatch")
    if db.engine.dialect.name != "postgresql":
        raise RuntimeError("Production import requires PostgreSQL")
    # Baseline safety gate: never import onto an unexpected product catalog.
    syngenta_before = db.session.execute(text("""
        SELECT count(*) FROM products p JOIN manufacturers m ON m.id=p.manufacturer_id
        WHERE lower(m.name) = 'syngenta' AND p.is_archived = false
    """)).scalar()
    if syngenta_before != 108:
        raise RuntimeError(f"Unexpected Syngenta baseline: {syngenta_before}")
    ukravit_before = db.session.execute(text("""
        SELECT count(*) FROM products p JOIN manufacturers m ON m.id=p.manufacturer_id
        WHERE lower(m.name) = 'ukravit' AND p.is_archived = false
    """)).scalar()
    if ukravit_before != 155:
        raise RuntimeError(f"Unexpected Ukravit baseline: {ukravit_before}")

    bayer_before = db.session.execute(text("""
        SELECT count(*) FROM products p JOIN manufacturers m ON m.id=p.manufacturer_id
        WHERE lower(m.name) = 'bayer' AND p.is_archived = false
    """)).scalar()
    if bayer_before != 75:
        raise RuntimeError(f"Unexpected Bayer baseline: {bayer_before}")
    alfa_before = db.session.execute(text("""
        SELECT count(*) FROM products p JOIN manufacturers m ON m.id=p.manufacturer_id
        WHERE lower(m.name) = 'alfa smart agro' AND p.is_archived = false
    """)).scalar()
    if alfa_before != 114:
        raise RuntimeError(f"Unexpected Alfa Smart Agro baseline: {alfa_before}")
    adama_before = db.session.execute(text("""
        SELECT count(*) FROM products p JOIN manufacturers m ON m.id=p.manufacturer_id
        WHERE lower(m.name) = 'adama' AND p.is_archived = false
    """)).scalar()
    if adama_before != 80:
        raise RuntimeError(f"Unexpected ADAMA baseline: {adama_before}")
    corteva_before = db.session.execute(text("""
        SELECT count(*) FROM products p JOIN manufacturers m ON m.id=p.manufacturer_id
        WHERE lower(m.name) = 'corteva' AND p.is_archived = false
    """)).scalar()
    if corteva_before:
        raise RuntimeError(f"Corteva import found {corteva_before} existing entries without audit")
    if db.session.execute(text("SELECT count(*) FROM products WHERE is_archived = false")).scalar() != 532:
        raise RuntimeError("Unexpected overall active product baseline")

    with db.session.begin_nested():
        db.session.execute(text("SELECT pg_advisory_xact_lock(381529, 20261219)"))
        db.session.execute(text("""
            CREATE TABLE IF NOT EXISTS public.corteva_import_audit (
                import_key text PRIMARY KEY,
                imported_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
                count_inserted integer NOT NULL,
                source_quality text NOT NULL
            )
        """))
        already = db.session.execute(text(
            "SELECT 1 FROM public.corteva_import_audit WHERE import_key=:k"
        ), {"k": IMPORT_KEY}).scalar()
        if already:
            return {"status": "already_imported"}
        manufacturer = Manufacturer.query.filter(
            func.lower(Manufacturer.name) == "corteva").first()
        if manufacturer is None:
            manufacturer = Manufacturer(name="Corteva")
            db.session.add(manufacturer)
            db.session.flush()
        cats = {x.name: x for x in Category.query.all()}
        groups = {x.name: x for x in Group.query.all()}
        units = {x.name: x for x in Unit.query.all()}
        missing_units = set(p["unit"] for p in rows) - set(units)
        if missing_units:
            raise RuntimeError(f"Unmapped units: {missing_units}")

        def reference(cache, cls, name):
            if name not in cache:
                obj = cls(name=name)
                db.session.add(obj)
                db.session.flush()
                cache[name] = obj
            return cache[name]

        # Never overwrite, archive or replace any existing product.
        existing = Product.query.filter(
            func.lower(Product.name).in_([p["name"].lower() for p in rows]),
            Product.manufacturer_id == manufacturer.id
        ).all()
        identities = {(p.name.strip().casefold(), p.category.name,
                       (p.container or "").strip().casefold()) for p in existing}
        overlaps = [(p["name"], p["container"]) for p in rows
                    if (p["name"].strip().casefold(), p["category"],
                        p["container"].strip().casefold()) in identities]
        if overlaps:
            raise RuntimeError(f"Import conflicts with existing products: {overlaps[:15]}")
        for p in rows:
            product = Product(
                name=p["name"].strip(),
                category_id=reference(cats, Category, p["category"]).id,
                group_id=reference(groups, Group, p["group"]).id,
                manufacturer_id=manufacturer.id,
                unit_id=units[p["unit"]].id,
                container=p["container"],
                formulation_code=p.get("formulation_code") or None,
                formulation_name=p["formulation_name"],
                composition=p["composition"],
                source_url=p["source_url"],
                source_note=p.get("source_note") or None,
                registration_status="Не перевірялась",
                is_archived=False,
            )
            db.session.add(product)
            db.session.flush()
            # Proprietary adjuvant blends without declared concentrations must
            # not become invented rows in the active_ingredients table.
            # No imaginary concentrations for the proprietary Civik blend.
            # For all other products sync the exact numeric components, including
            # foliar nutrients expressed as percentage by mass, not g/l.
            if p["name"] == "Блу N":
                from modules.reference.products.models import ActiveIngredient, ProductIngredient
                name = "Methylobacterium symbioticum"
                ai = ActiveIngredient.query.filter(
                    func.lower(ActiveIngredient.name) == name.lower()).first()
                if ai is None:
                    ai = ActiveIngredient(name=name)
                    db.session.add(ai)
                    db.session.flush()
                product.components.append(ProductIngredient(
                    ingredient=ai, concentration_value=30000000.0,
                    concentration_unit="КУО/г", is_safener=False))
            else:
                sync_components(product, product.composition)
        db.session.execute(text("""
            INSERT INTO public.corteva_import_audit
              (import_key, count_inserted, source_quality)
            VALUES (:key, :count, :quality)
        """), {"key": IMPORT_KEY, "count": len(rows), "quality": AUDITED})
    db.session.commit()
    print(f"Imported {len(rows)} variants (no existing products modified)")
    return {"status": "imported", "inserted": len(rows)}


def main():
    parser = argparse.ArgumentParser()
    choices = parser.add_mutually_exclusive_group(required=True)
    choices.add_argument("--check", action="store_true")
    choices.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    payload = json.loads(SOURCE.read_text(encoding="utf-8"))
    if args.check:
        report(payload)
        return
    app = create_app()
    with app.app_context():
        try:
            apply(payload)
        except Exception:
            db.session.rollback()
            raise


if __name__ == "__main__":
    main()
