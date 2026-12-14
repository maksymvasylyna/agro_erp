"""Transactional one-off migration of 36 individually reviewed source records.

35 source Product records become archived historic evidence, not deleted.
20 active Fertilizer and 15 active Biostimulant records get fresh typed keys.
Stimulate remains a live Product, now correctly categorized as a PGR.
Original source components, full product metadata and unique IDs stay intact.
Strict two-key approval + source-data comparisons prevent accidental reruns.

DO NOT run this outside the explicit, audited production gate.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from sqlalchemy import text
from extensions import db

APPROVAL_GATE = "MOVE_EXACTLY_35_REVIEWED_SKUS_KEEP_STIMULATE_20261214"
APPROVAL_KEY = "APPROVE_ANNA_NUTRITION_20_FERT_15_BIO_1_PGR_20261214"
OPERATION = "anna_nutrition_classification_36_v1"
MANIFEST = Path(__file__).with_name("classification_20261214.review.json")
LEGACY_CATEGORIES = ("Антистресанти", "Біостимулятори та мікродобрива")
EXTRA_CATEGORIES = (
    ("Стабілізатори азоту", "fertilizer"),
    ("Регулятори росту", "product"),
)
DEPENDENCY_TABLES = (
    "plan_operation_materials",
    "plan_treatments",
    "treatments",
    "payer_allocations",
    "stock_transactions",
    "shipment_request_items",
)
TABLES = {"fertilizer": "fertilizers", "biostimulant": "biostimulants"}


def load_review():
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    records = data["records"]
    ids = [int(r["expected"]["id"]) for r in records]
    if (data["operation"] != OPERATION or len(records) != 36
            or len(set(ids)) != 36 or data["classification_counts"] != {
                "fertilizer": 20, "biostimulant": 15, "product": 1,
            }):
        raise RuntimeError("Inconsistent nutrition classification manifest")
    for item in records:
        dest = item["decision"]
        if dest["directory"] not in TABLES and dest["directory"] != "product":
            raise RuntimeError("Unknown nutrition target directory")
        if not dest["reason"] or not dest["evidence_url"]:
            raise RuntimeError("Missing written justification or source")
    return records


def _table_exists(conn, name):
    return conn.execute(text("SELECT to_regclass(:name) IS NOT NULL"),
                        {"name": "public." + name}).scalar_one()


def _category_id(conn, name, scope):
    row = conn.execute(text("""
        SELECT id, directory, is_deprecated
        FROM public.categories
        WHERE name=:name
    """), {"name": name}).mappings().first()
    if not row:
        raise RuntimeError("Required nutrition category missing: " + name)
    if row["directory"] != scope or row["is_deprecated"]:
        raise RuntimeError("Invalid category scope/archival status: " + name)
    return row["id"]


def _baseline(conn, records, migrated=False):
    d = conn.execute(text("""
        SELECT
          (SELECT count(*) FROM public.products WHERE NOT is_archived) active_product,
          (SELECT count(*) FROM public.seeds WHERE NOT is_archived) active_seed,
          (SELECT count(*) FROM public.fertilizers) fertilizers,
          (SELECT count(*) FROM public.biostimulants) biostimulants,
          (SELECT count(*) FROM public.anna_nutrition_review_queue) review_total,
          (SELECT count(*) FROM public.anna_nutrition_review_queue
           WHERE review_status='pending') review_pending,
          (SELECT count(*) FROM public.anna_nutrition_review_queue
           WHERE review_status='approved') review_approved
    """)).mappings().one()
    expected = ({"active_product": 603, "active_seed":126,
                 "fertilizers":20, "biostimulants":15,
                 "review_total":36, "review_pending":0, "review_approved":36}
                if migrated else
                {"active_product":638, "active_seed":126,
                 "fertilizers":0, "biostimulants":0,
                 "review_total":36, "review_pending":36, "review_approved":0})
    if dict(d) != expected:
        raise RuntimeError("Nutrition pre/post-migration inventory changed: " + repr(dict(d)))
    return dict(d)


def _verify_complete(conn, records):
    totals = _baseline(conn, records, migrated=True)
    rows = conn.execute(text("""
        SELECT product_id, target_directory, target_id
        FROM public.anna_nutrition_classification_audit_20261214
        WHERE operation_key=:operation
    """), {"operation": OPERATION}).mappings().all()
    if len(rows) != 36:
        raise RuntimeError("Incomplete migration audit")
    by_id = {r["product_id"]: r for r in rows}
    if set(by_id) != {x["expected"]["id"] for x in records}:
        raise RuntimeError("Incorrect audited ID set")
    for item in records:
        expected, decision = item["expected"], item["decision"]
        dbrow = by_id[expected["id"]]
        if dbrow["target_directory"] != decision["directory"]:
            raise RuntimeError("Destination changed for original " + str(expected["id"]))
        target_table = (TABLES.get(decision["directory"]) or "products")
        source_and_target = conn.execute(text(f"""
            SELECT (SELECT is_archived FROM public.products WHERE id=:source) old_archived,
                   (SELECT name FROM public.{target_table} WHERE id=:target) target_name
        """), {"source": expected["id"], "target": dbrow["target_id"]}).mappings().one()
        if (source_and_target["target_name"] != expected["name"]
                or source_and_target["old_archived"] != (decision["directory"] != "product")):
            raise RuntimeError("Source mapping mismatch: " + str(expected["id"]))
    # Every old normalized ingredient and every other original Product FK stays.
    return totals


def apply_reviewed_migration():
    if (os.getenv("AGROERP_NUTRITION_CLASSIFICATION_ONCE") != APPROVAL_GATE
            or os.getenv("AGROERP_NUTRITION_CLASSIFICATION_APPROVED") != APPROVAL_KEY):
        raise RuntimeError("Two explicit nutrition migration approvals are required")
    if db.engine.dialect.name != "postgresql":
        raise RuntimeError("Reviewed source migration is PostgreSQL-only")
    records = load_review()

    with db.engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(381529, 20261230)"))
        for name in ("fertilizers", "biostimulants",
                     "anna_nutrition_review_queue", "product_ingredients"):
            if not _table_exists(conn, name):
                raise RuntimeError("Missing original/new table: " + name)
        # Ensure category migration is deployed already: do not change model
        # schema here other than durable classification audit.
        if not conn.execute(text("""
            SELECT EXISTS (
               SELECT 1 FROM information_schema.columns
               WHERE table_schema='public' AND table_name='categories'
               AND column_name='is_deprecated'
            )
        """)).scalar_one():
            raise RuntimeError("Category archival migration not deployed")

        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS public.anna_nutrition_classification_audit_20261214 (
                product_id bigint PRIMARY KEY REFERENCES public.products(id),
                operation_key varchar(100) NOT NULL,
                target_directory varchar(32) NOT NULL,
                target_id bigint NOT NULL,
                original_category_id bigint,
                original_group_id bigint,
                classification_reason text NOT NULL,
                evidence_url text NOT NULL,
                source_snapshot jsonb NOT NULL,
                ingredient_snapshot jsonb NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
                CHECK (target_directory IN ('fertilizer', 'biostimulant', 'product')),
                UNIQUE (target_directory,target_id)
            )
        """))
        already = conn.execute(text("""
            SELECT count(*) FROM public.anna_nutrition_classification_audit_20261214
            WHERE operation_key=:op
        """), {"op": OPERATION}).scalar_one()
        all_audit = conn.execute(text("""
            SELECT count(*) FROM public.anna_nutrition_classification_audit_20261214
        """)).scalar_one()
        if already == 36 and all_audit == 36:
            result = _verify_complete(conn, records)
            return {"status":"already_applied", **result}
        if already != 0 or all_audit != 0:
            raise RuntimeError(f"Partial or alien classification audit: {already=}, {all_audit=}")

        _baseline(conn, records, migrated=False)
        # Before any mutations, reject if reviewed Product IDs are referenced
        # by operating plans, warehouse, purchasing or requests.
        for table in DEPENDENCY_TABLES:
            if not _table_exists(conn, table):
                raise RuntimeError("Missing dependency check table: " + table)
            count = conn.execute(text(f"""
                SELECT count(*) FROM public.{table}
                WHERE product_id = ANY(:ids)
            """), {"ids": [x["expected"]["id"] for x in records]}).scalar_one()
            if count:
                raise RuntimeError(f"Operational FKs in {table}: {count}")
        # Lock reviewed rows and compare every original value to the curated
        # manifest before writing anything. This includes original source URLs.
        locked = {}
        for item in records:
            e = item["expected"]
            row = conn.execute(text("""
                SELECT p.*, (SELECT count(*) FROM public.product_ingredients i
                             WHERE i.product_id=p.id) ingredient_count,
                       q.review_status,q.original_name,q.original_category_id,
                       q.original_group_id
                FROM public.products p
                JOIN public.anna_nutrition_review_queue q ON q.product_id=p.id
                WHERE p.id=:id FOR UPDATE OF p
            """), {"id": e["id"]}).mappings().one()
            for field, expected_value in e.items():
                if row[field] != expected_value:
                    raise RuntimeError(
                        f"Reviewed source #{e['id']} changed: {field} {row[field]!r} != {expected_value!r}"
                    )
            if (row["review_status"] != "pending"
                    or row["original_name"] != e["name"]
                    or row["original_category_id"] != e["category_id"]
                    or row["original_group_id"] != e["group_id"]):
                raise RuntimeError("Unreviewed/modified source queue row " + str(e["id"]))
            locked[e["id"]] = row

        # This SQL executes only after every record and dependency has passed.
        for name, scope in EXTRA_CATEGORIES:
            existing = conn.execute(text("""
                SELECT id, directory, is_deprecated FROM public.categories WHERE name=:name
            """), {"name": name}).mappings().first()
            if existing is None:
                conn.execute(text("""
                    INSERT INTO public.categories(name,directory,is_deprecated)
                    VALUES (:name,:scope,false)
                """), {"name": name, "scope": scope})
            elif existing["directory"] != scope or existing["is_deprecated"]:
                raise RuntimeError("Unexpected collision for special category: " + name)
        category_ids = {(item["decision"]["category"],item["decision"]["directory"]):
                        _category_id(conn,item["decision"]["category"],item["decision"]["directory"])
                        for item in records}
        counts = {"fertilizer":0, "biostimulant":0, "product":0}
        for item in records:
            e,d = item["expected"],item["decision"]
            source_id, directory = e["id"], d["directory"]
            dest_cat = category_ids[(d["category"],directory)]
            old = locked[source_id]
            original = conn.execute(text("""
                SELECT to_jsonb(p) AS full_snapshot FROM public.products p WHERE p.id=:id
            """), {"id": source_id}).scalar_one()
            ingredients = conn.execute(text("""
                SELECT coalesce(jsonb_agg(to_jsonb(i) ORDER BY i.id),'[]'::jsonb)
                FROM public.product_ingredients i WHERE i.product_id=:id
            """), {"id": source_id}).scalar_one()
            if directory == "product":
                # Preserve Stimulate (PGR): no new row, no archiving.
                changed = conn.execute(text("""
                    UPDATE public.products SET category_id=:category
                    WHERE id=:id AND is_archived=false
                """), {"category":dest_cat,"id":source_id})
                if changed.rowcount != 1:
                    raise RuntimeError("Could not reclassify the hormone-based PGR")
                target_id = source_id
            else:
                table = TABLES[directory]  # hardcoded whitelist, not an SQL arg
                details = {
                    "name": old["name"],
                    "manufacturer": old["manufacturer_id"],
                    "category": dest_cat,
                    "unit": old["unit_id"],
                    "container": old["container"],
                    "formulation": old["formulation_name"],
                    "composition": old["composition"],
                    "tags": "|".join(d["functions"]),
                    "url": old["source_url"],
                    "note": (old["source_note"] or "")
                        + f"\n[Перенесено з Products ID {source_id} 14.12.2026; "
                          f"перевірка: {d['reason']}; "
                          f"оригінальний код форми: {old['formulation_code'] or 'не вказаний'}]",
                    "extra": (d["nutrient_formula"] if directory == "fertilizer"
                              else d["basis"]),
                }
                extra_field = ("nutrient_formula" if directory == "fertilizer"
                               else "active_basis")
                target_id = conn.execute(text(f"""
                    INSERT INTO public.{table}
                    (name,manufacturer_id,category_id,unit_id,container,
                     formulation_name,composition,function_tags,source_url,
                     source_note,{extra_field},is_archived)
                    VALUES (:name,:manufacturer,:category,:unit,:container,
                            :formulation,:composition,:tags,:url,:note,:extra,false)
                    RETURNING id
                """), details).scalar_one()
                changed = conn.execute(text("""
                    UPDATE public.products SET is_archived=true
                    WHERE id=:id AND is_archived=false
                """), {"id":source_id})
                if changed.rowcount != 1:
                    raise RuntimeError("Could not archive original source Product")
            review_changed = conn.execute(text("""
                UPDATE public.anna_nutrition_review_queue
                SET review_status='approved', proposed_directory=:directory,
                    reviewer_note=:reason
                WHERE product_id=:id AND review_status='pending'
            """), {"id":source_id,"directory":directory,"reason":d["reason"]})
            if review_changed.rowcount != 1:
                raise RuntimeError("Unexpected review queue update count")
            conn.execute(text("""
                INSERT INTO public.anna_nutrition_classification_audit_20261214
                (product_id,operation_key,target_directory,target_id,
                 original_category_id,original_group_id,classification_reason,
                 evidence_url,source_snapshot,ingredient_snapshot)
                VALUES (:id,:op,:directory,:target,:old_category,:old_group,
                        :reason,:evidence,CAST(:snapshot AS jsonb),CAST(:ingredients AS jsonb))
            """), {
                "id":source_id,"op":OPERATION,"directory":directory,"target":target_id,
                "old_category":e["category_id"],"old_group":e["group_id"],
                "reason":d["reason"],"evidence":d["evidence_url"],
                "snapshot":json.dumps(original,ensure_ascii=False,default=str),
                "ingredients":json.dumps(ingredients,ensure_ascii=False,default=str),
            })
            counts[directory] += 1

        if counts != {"fertilizer":20,"biostimulant":15,"product":1}:
            raise RuntimeError("Incorrect item totals after classification")
        for name in LEGACY_CATEGORIES:
            cat = conn.execute(text("""
                SELECT id FROM public.categories WHERE name=:name AND directory='product'
            """), {"name":name}).scalar_one()
            if conn.execute(text("""
                SELECT EXISTS(SELECT 1 FROM products
                              WHERE category_id=:id AND NOT is_archived)
            """), {"id":cat}).scalar_one():
                raise RuntimeError("Historical mixed category still has live products: " + name)
            conn.execute(text("""
                UPDATE public.categories SET is_deprecated=true WHERE id=:id
            """), {"id":cat})
        result = _verify_complete(conn, records)
    return {"status":"migrated","counts":counts,**result}
