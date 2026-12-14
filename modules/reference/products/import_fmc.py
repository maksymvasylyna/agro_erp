"""FMC / ФМС Україна 2026 controlled additive import.

Manufacturer's 2026 PDF: https://admin.fmc.com.ua/media/fmc_catalog_2026.pdf
37 brand names / 49 package variants audited. One unconfirmed-registration
product (Cedelis, 1L) remains documented but excluded from active products.
The approved manifest is immutable for this import; no legacy rows are updated.

Env gate 1: AGROERP_IMPORT_FMC_2026_ONCE=IMPORT_FMC_48_SOURCE_VERIFIED_SKUS_2026
Env gate 2: FMC_IMPORT_APPROVED=FMC_2026_37_NAMES_48_READY_SKUS_AUDITED
"""
from __future__ import annotations
import json
import os
import re
from collections import Counter
from pathlib import Path
from sqlalchemy import func, text
from extensions import db
from modules.reference.products.models import Product
from modules.reference.products.catalog_import import sync_components
from modules.reference.categories.models import Category
from modules.reference.groups.models import Group
from modules.reference.manufacturers.models import Manufacturer
from modules.reference.units.models import Unit

SOURCE = Path(__file__).with_name("fmc_catalog_2026.review.json")
FLAG_2 = "FMC_2026_37_NAMES_48_READY_SKUS_AUDITED"
OPERATION = "fmc_2026_37_names_48_ready_skus_v1"
QUALITY = "SOURCE_CATALOG_VERIFIED_PENDING_IMPORT_TEST"
PACK = re.compile(r"^(\d+(?:[.,]\d+)?)\s*(л|кг)$")
COMPOSITION = re.compile(r"^(.+?)\s+(\d+(?:[.,]\d+)?)\s*(г/л|г/кг|%)$", re.I)
EXPECTED_BY_CATEGORY = {
    "Гербіциди": 16,
    "Інсектециди": 21,  # 22 in printed catalogue incl. held Cedelis
    "Фунгіциди": 4,
    "Біостимулятори та мікродобрива": 1,
    "Ад’юванти та коректори води": 3,
    "Протравники": 3,
}
NON_QUANTITATIVE = {"Amalisto", "Codaside", "All Clear Extra"}


def validate(payload):
    errors = []
    rows = payload.get("products")
    if not isinstance(rows, list):
        return ["Missing products array"]
    if payload.get("quality") != QUALITY or payload.get("manufacturer") != "FMC":
        errors.append("Catalog quality/manufacturer mismatch")
    if len(rows) != 49:
        errors.append(f"Expected 49 printed pack variants, got {len(rows)}")
    if len({p.get("original_name_uk", "").casefold() for p in rows}) != 37:
        errors.append("Expected 37 unique source trade names")
    seen = set()
    for i, p in enumerate(rows, 1):
        for k in ("name", "original_name_uk", "category", "group", "manufacturer",
                  "unit", "container", "formulation_name", "composition",
                  "source_url", "source_note", "product_key", "import_status"):
            if not str(p.get(k) or "").strip():
                errors.append(f"Row {i} missing {k}")
        if p.get("manufacturer") != "FMC":
            errors.append(f"Row {i} wrong manufacturer")
        if not p.get("name", "").isascii():
            errors.append(f"Row {i} Latin brand name is not ASCII")
        pack = PACK.fullmatch(str(p.get("container", "")))
        if not pack or pack.group(2) != p.get("unit"):
            errors.append(f"Row {i} pack/unit mismatch")
        if p.get("category") not in EXPECTED_BY_CATEGORY:
            errors.append(f"Row {i} category unexpected")
        if p.get("formulation_code") is not None and not re.fullmatch(
              r"[A-Z]{2,4}", p.get("formulation_code")):
            errors.append(f"Row {i} formulation code invalid")
        if p.get("source_url") != "https://admin.fmc.com.ua/media/fmc_catalog_2026.pdf":
            errors.append(f"Row {i} unexpected source URL")
        key = (p.get("name","").casefold(), p.get("category",""),
               p.get("container","").casefold())
        if key in seen:
            errors.append(f"Row {i} duplicated product variant")
        seen.add(key)
        if (p.get("product_key") != f"FMC|{p.get('original_name_uk')}|"
                                    f"{p.get('category')}|{p.get('container')}"):
            errors.append(f"Row {i} product key mismatch")
        if p.get("import_status") not in ("ready_source_verified", "hold_registration"):
            errors.append(f"Row {i} unknown import status")
        if p.get("name") not in NON_QUANTITATIVE:
            for part in (p.get("composition") or "").split(";"):
                if not COMPOSITION.fullmatch(part.strip()):
                    errors.append(f"Row {i} cannot parse component {part[:50]}")
    approved = [x for x in rows if x["import_status"] == "ready_source_verified"]
    held = [x for x in rows if x["import_status"] == "hold_registration"]
    if (len(approved) != 48 or len(held) != 1
            or held[0]["name"] != "Cedelis" or held[0]["container"] != "1 л"
            or len({x["name"] for x in approved}) != 36):
        errors.append("Unsafe registration scope: expected only Cedelis held")
    if Counter(x["category"] for x in approved) != Counter(EXPECTED_BY_CATEGORY):
        errors.append("Approved category cardinalities mismatch")
    return errors


def apply(payload):
    if os.getenv("FMC_IMPORT_APPROVED") != FLAG_2:
        raise RuntimeError("Second explicit authorization key missing")
    if db.engine.dialect.name != "postgresql":
        raise RuntimeError("FMC production import requires PostgreSQL")
    errors = validate(payload)
    if errors:
        raise RuntimeError("Invalid FMC source: " + "; ".join(errors[:20]))
    items = [x for x in payload["products"]
             if x["import_status"] == "ready_source_verified"]
    db.session.execute(text("SELECT pg_advisory_xact_lock(381529, 20261226)"))
    db.session.execute(text("""
        CREATE TABLE IF NOT EXISTS public.fmc_2026_import_audit (
            import_key text PRIMARY KEY,
            executed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            imported_skus integer NOT NULL,
            source_skus integer NOT NULL,
            held_skus integer NOT NULL,
            source_url text NOT NULL
        )
    """))
    db.session.execute(text("""
        CREATE TABLE IF NOT EXISTS public.fmc_2026_name_source_audit (
            product_id bigint PRIMARY KEY REFERENCES products(id),
            import_key text NOT NULL,
            name_uk text NOT NULL,
            trade_name_latin text NOT NULL,
            source_page integer NOT NULL,
            original_pack_label text NOT NULL,
            normalized_container text NOT NULL,
            source_url text NOT NULL,
            registration_status_note text NOT NULL
        )
    """))
    previous = db.session.execute(text("""
        SELECT imported_skus,source_skus,held_skus FROM fmc_2026_import_audit
        WHERE import_key=:key
    """), {"key": OPERATION}).mappings().first()
    if previous:
        if dict(previous) != {"imported_skus":48,"source_skus":49,"held_skus":1}:
            raise RuntimeError("Partial FMC audit present; refusing new writes")
        observed = db.session.execute(text("""
            SELECT count(*) FROM fmc_2026_name_source_audit a
            JOIN products p ON p.id=a.product_id
            JOIN manufacturers m ON m.id=p.manufacturer_id
            WHERE a.import_key=:key AND m.name='FMC'
              AND p.name=a.trade_name_latin AND p.container=a.normalized_container
              AND NOT p.is_archived
        """), {"key": OPERATION}).scalar_one()
        if observed != 48:
            raise RuntimeError("Prior FMC import audit and live data disagree")
        db.session.commit()
        return {"status":"already_imported","inserted":48,"held":1}
    counts=db.session.execute(text("""
        SELECT
        (SELECT count(*) FROM products WHERE NOT is_archived) n_total,
        (SELECT count(*) FROM products p JOIN manufacturers m
         ON p.manufacturer_id=m.id WHERE lower(m.name)='fmc'
           AND NOT p.is_archived) n_fmc,
        (SELECT count(*) FROM manufacturers WHERE lower(name)='fmc') m_fmc,
        (SELECT count(*) FROM products WHERE manufacturer_id=5 AND NOT is_archived) n_ukr,
        (SELECT count(*) FROM products WHERE manufacturer_id=24 AND NOT is_archived) n_alfa,
        (SELECT count(*) FROM products WHERE manufacturer_id=26 AND NOT is_archived) n_corteva
    """)).mappings().one()
    if dict(counts) != {
        "n_total":590,"n_fmc":0,"m_fmc":0,
        "n_ukr":155,"n_alfa":114,"n_corteva":58
    }:
        raise RuntimeError(f"Unexpected production baseline: {dict(counts)}")
    manufacturer=Manufacturer(name="FMC")
    db.session.add(manufacturer)
    db.session.flush()
    categories={x.name:x for x in Category.query.all()}
    groups={x.name:x for x in Group.query.all()}
    units={x.name:x for x in Unit.query.all()}
    for row in items:
        if (row["category"] not in categories
                or row["group"] not in groups or row["unit"] not in units):
            raise RuntimeError(f"Missing dictionary entry: {row['name']}")
    inserted=[]
    with db.session.begin_nested():
        for row in items:
            item=Product(
                name=row["name"],
                category_id=categories[row["category"]].id,
                group_id=groups[row["group"]].id,
                manufacturer_id=manufacturer.id,
                unit_id=units[row["unit"]].id,
                container=row["container"],
                formulation_code=row["formulation_code"],
                formulation_name=row["formulation_name"],
                composition=row["composition"],
                source_url=row["source_url"],
                source_note=row["source_note"],
                registration_status="Потребує звірки з Держреєстром",
                is_archived=False,
            )
            db.session.add(item)
            db.session.flush()
            if row["name"] not in NON_QUANTITATIVE:
                sync_components(item, item.composition)
            db.session.execute(text("""
                INSERT INTO public.fmc_2026_name_source_audit
                    (product_id,import_key,name_uk,trade_name_latin,source_page,
                     original_pack_label,normalized_container,source_url,
                     registration_status_note)
                VALUES (:id,:key,:uk,:latin,:page,:pack,:container,:url,:status)
            """),{
                "id":item.id,"key":OPERATION,
                "uk":row["original_name_uk"],"latin":row["name"],
                "page":row["printed_page"],
                "pack":row["original_pack_label"],
                "container":row["container"],
                "url":row["source_url"],
                "status":row["registration_status"],
            })
            inserted.append(item.id)
        db.session.execute(text("""
            INSERT INTO public.fmc_2026_import_audit
                (import_key,imported_skus,source_skus,held_skus,source_url)
            VALUES (:key,48,49,1,:source)
        """), {"key":OPERATION,"source":payload["source_url"]})
        if len(inserted)!=48:
            raise RuntimeError("Unexpected FMC insert count")
    db.session.commit()
    return {"status":"imported","inserted":48,"held_registration":1,
            "manufacturer_id":manufacturer.id,"first_id":min(inserted),
            "last_id":max(inserted)}


if __name__ == "__main__":
    payload=json.loads(SOURCE.read_text(encoding="utf-8"))
    import argparse
    parser=argparse.ArgumentParser()
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check",action="store_true")
    group.add_argument("--apply",action="store_true")
    args=parser.parse_args()
    if args.check:
        print(json.dumps({"source":len(payload["products"]),
                          "ready":sum(x["import_status"]=="ready_source_verified"
                                      for x in payload["products"]),
                          "errors":validate(payload)},ensure_ascii=False,indent=2))
    else:
        from app import create_app
        app=create_app()
        with app.app_context():
            try:
                print(apply(payload))
            except Exception:
                db.session.rollback()
                raise
