"""Full 36-SKU migration rehearsal on isolated PostgreSQL 17 (never AnnA).

Reconstruct every reviewed source record and ingredient-count from the signed
source manifest, add 602 unrelated products + 126 seeds to reproduce production
cardinalities, then exercise drift rejection, atomic migration and idempotency.
"""
import os
import unittest
from flask import Flask
from sqlalchemy import text

from extensions import db
from modules.reference.nutrition.classify_legacy_20261214 import (
    APPROVAL_GATE, APPROVAL_KEY, apply_reviewed_migration, load_review,
)


class CuratedNutritionMigrationPGTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = Flask(__name__)
        cls.app.config["SQLALCHEMY_DATABASE_URI"] = os.environ["NUTRITION_TEST_DATABASE_URL"]
        cls.app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
        db.init_app(cls.app)
        cls.ctx = cls.app.app_context()
        cls.ctx.push()
        cls.records = load_review()
        with db.engine.begin() as c:
            c.execute(text("""
                CREATE TABLE categories(
                    id serial PRIMARY KEY,
                    name varchar(100) NOT NULL UNIQUE,
                    directory varchar(32) NOT NULL DEFAULT 'product',
                    is_deprecated boolean NOT NULL DEFAULT false
                );
                CREATE TABLE manufacturers(id integer PRIMARY KEY,name text);
                CREATE TABLE units(id integer PRIMARY KEY,name text);
                CREATE TABLE products(
                    id integer PRIMARY KEY,
                    name varchar(255), manufacturer_id integer,
                    category_id integer, group_id integer,
                    unit_id integer, container varchar(100),
                    composition text, formulation_name varchar(160),
                    formulation_code varchar(32),
                    source_url text,source_note text,registration_status varchar(80),
                    is_archived boolean NOT NULL DEFAULT false
                );
                CREATE TABLE seeds(id serial PRIMARY KEY,name text,is_archived boolean NOT NULL DEFAULT false);
                CREATE TABLE product_ingredients(
                    id serial PRIMARY KEY,
                    product_id integer REFERENCES products(id),
                    ingredient_id integer NOT NULL
                );
                CREATE TABLE fertilizers(
                    id bigserial PRIMARY KEY,
                    name varchar(255) NOT NULL,
                    manufacturer_id bigint NOT NULL REFERENCES manufacturers(id),
                    category_id bigint NOT NULL REFERENCES categories(id),
                    unit_id bigint NOT NULL REFERENCES units(id),
                    container varchar(100) NOT NULL,
                    formulation_name varchar(160),composition text,
                    function_tags varchar(500) NOT NULL DEFAULT '',
                    source_url text,source_note text,nutrient_formula varchar(160),
                    is_archived boolean NOT NULL DEFAULT false,
                    UNIQUE(manufacturer_id,name,category_id,container)
                );
                CREATE TABLE biostimulants(
                    id bigserial PRIMARY KEY,
                    name varchar(255) NOT NULL,
                    manufacturer_id bigint NOT NULL REFERENCES manufacturers(id),
                    category_id bigint NOT NULL REFERENCES categories(id),
                    unit_id bigint NOT NULL REFERENCES units(id),
                    container varchar(100) NOT NULL,
                    formulation_name varchar(160),composition text,
                    function_tags varchar(500) NOT NULL DEFAULT '',
                    source_url text,source_note text,active_basis varchar(255),
                    is_archived boolean NOT NULL DEFAULT false,
                    UNIQUE(manufacturer_id,name,category_id,container)
                );
                CREATE TABLE anna_nutrition_review_queue(
                    product_id bigint PRIMARY KEY REFERENCES products(id),
                    original_name text NOT NULL,
                    original_category_id bigint,original_group_id bigint,
                    review_status varchar(40) NOT NULL DEFAULT 'pending',
                    proposed_directory varchar(32),reviewer_note text,
                    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
            """))
            for table in (
                "plan_operation_materials","plan_treatments","treatments",
                "payer_allocations","stock_transactions","shipment_request_items"
            ):
                c.execute(text(f"""
                    CREATE TABLE {table} (
                        id serial PRIMARY KEY,
                        product_id integer REFERENCES products(id)
                    )
                """))
            c.execute(text("""
                INSERT INTO categories(id,name,directory) VALUES
                    (7,'Мікродобрива','fertilizer'),
                    (18,'Антистресанти','product'),
                    (20,'Біостимулятори та мікродобрива','product');
                SELECT setval(pg_get_serial_sequence('categories','id'),200,false);
                INSERT INTO manufacturers(id,name) VALUES
                  (3,'Syngenta'),(24,'Alfa Smart Agro'),(25,'ADAMA'),
                  (26,'Corteva'),(27,'FMC');
                INSERT INTO units(id,name) VALUES (2,'л'),(3,'кг');
            """))
            target_categories = {(x["decision"]["category"],x["decision"]["directory"])
                                 for x in cls.records}
            for name, scope in sorted(target_categories):
                if name in ("Стабілізатори азоту","Регулятори росту","Мікродобрива"):
                    continue
                c.execute(text("""
                    INSERT INTO categories(name,directory) VALUES (:name,:scope)
                """), {"name":name,"scope":scope})
            # Unrelated live records: do not touch, copy, archive or reclassify.
            c.execute(text("""
                INSERT INTO products(id,name,is_archived)
                SELECT 10000+x,'UNRELATED-'||x,false
                FROM generate_series(0,601) x;
                INSERT INTO seeds(name)
                SELECT 'SEED-'||x FROM generate_series(1,126) x;
            """))
            for item in cls.records:
                e = item["expected"]
                params = {
                    "id": e["id"], "name":e["name"],
                    "m":e["manufacturer_id"],"cat":e["category_id"],
                    "grp":e["group_id"],"unit":e["unit_id"],
                    "pack":e["container"],"composition":e["composition"],
                    "formname":e["formulation_name"],"formcode":e["formulation_code"],
                    "url":e["source_url"],"note":e["source_note"],
                    "registration":e["registration_status"]
                }
                c.execute(text("""
                    INSERT INTO products
                    (id,name,manufacturer_id,category_id,group_id,unit_id,
                     container,composition,formulation_name,formulation_code,
                     source_url,source_note,registration_status,is_archived)
                    VALUES (:id,:name,:m,:cat,:grp,:unit,
                            :pack,:composition,:formname,:formcode,
                            :url,:note,:registration,false)
                """), params)
                c.execute(text("""
                    INSERT INTO anna_nutrition_review_queue
                    (product_id,original_name,original_category_id,original_group_id)
                    VALUES (:id,:name,:cat,:grp)
                """), params)
                if e["ingredient_count"]:
                    c.execute(text("""
                        INSERT INTO product_ingredients(product_id,ingredient_id)
                        SELECT :pid, x FROM generate_series(1,:cnt) x
                    """), {"pid":e["id"],"cnt":e["ingredient_count"]})

    @classmethod
    def tearDownClass(cls):
        db.session.remove()
        with db.engine.begin() as c:
            for table in (
                "anna_nutrition_classification_audit_20261214",
                "plan_operation_materials","plan_treatments","treatments",
                "payer_allocations","stock_transactions","shipment_request_items",
                "product_ingredients","anna_nutrition_review_queue",
                "fertilizers","biostimulants","products","seeds",
                "manufacturers","units","categories",
            ):
                c.execute(text("DROP TABLE IF EXISTS " + table + " CASCADE"))
        cls.ctx.pop()

    def test_01_manifest_counts_and_drift_rejection_are_atomic(self):
        self.assertEqual(len(self.records),36)
        old_gate=os.environ.pop("AGROERP_NUTRITION_CLASSIFICATION_ONCE",None)
        old_approval=os.environ.pop("AGROERP_NUTRITION_CLASSIFICATION_APPROVED",None)
        try:
            with self.assertRaisesRegex(RuntimeError,"approvals"):
                apply_reviewed_migration()
        finally:
            if old_gate: os.environ["AGROERP_NUTRITION_CLASSIFICATION_ONCE"]=old_gate
            if old_approval: os.environ["AGROERP_NUTRITION_CLASSIFICATION_APPROVED"]=old_approval
        os.environ["AGROERP_NUTRITION_CLASSIFICATION_ONCE"]=APPROVAL_GATE
        os.environ["AGROERP_NUTRITION_CLASSIFICATION_APPROVED"]=APPROVAL_KEY
        # A concurrent change to even one pack prevents ALL destination writes.
        with db.engine.begin() as c:
            c.execute(text("UPDATE products SET container='CHANGED' WHERE id=70"))
        with self.assertRaisesRegex(RuntimeError,"source #70 changed"):
            apply_reviewed_migration()
        with db.engine.begin() as c:
            counts=c.execute(text("""
                SELECT (SELECT count(*) FROM products WHERE NOT is_archived),
                       (SELECT count(*) FROM fertilizers),
                       (SELECT count(*) FROM biostimulants)
            """)).one()
            self.assertEqual(tuple(counts),(638,0,0))
            c.execute(text("UPDATE products SET container='10 л' WHERE id=70"))
            # The source's original pack might not be 10 l: always restore
            # directly from the source manifest, never a hardcoded estimate.
            c.execute(text("""
                UPDATE products SET container=:pack WHERE id=70
            """), {"pack":self.records[0]["expected"]["container"]})

    def test_02_complete_migration_is_idempotent_and_preserves_history(self):
        os.environ["AGROERP_NUTRITION_CLASSIFICATION_ONCE"]=APPROVAL_GATE
        os.environ["AGROERP_NUTRITION_CLASSIFICATION_APPROVED"]=APPROVAL_KEY
        before=db.session.execute(text(
            "SELECT count(*) FROM product_ingredients"
        )).scalar_one()
        db.session.rollback()  # no blocking read transaction during DDL
        first=apply_reviewed_migration()
        self.assertEqual(first["status"],"migrated")
        self.assertEqual(first["counts"],{
            "fertilizer":20,"biostimulant":15,"product":1
        })
        second=apply_reviewed_migration()
        self.assertEqual(second["status"],"already_applied")
        with db.engine.connect() as c:
            self.assertEqual(c.execute(text(
                "SELECT count(*) FROM product_ingredients"
            )).scalar_one(),before)
            self.assertEqual(c.execute(text("""
                SELECT count(*) FROM products WHERE id>=10000 AND is_archived=false
            """)).scalar_one(),602)
            result=c.execute(text("""
                SELECT (SELECT count(*) FROM anna_nutrition_classification_audit_20261214),
                       (SELECT count(*) FROM anna_nutrition_review_queue WHERE review_status='approved'),
                       (SELECT count(*) FROM products WHERE id<>625 AND id<10000 AND is_archived),
                       (SELECT count(*) FROM products WHERE id=625 AND NOT is_archived),
                       (SELECT count(*) FROM categories WHERE is_deprecated),
                       (SELECT count(*) FROM fertilizers),
                       (SELECT count(*) FROM biostimulants)
            """)).one()
            self.assertEqual(tuple(result),(36,36,35,1,2,20,15))
            self.assertEqual(c.execute(text("""
                SELECT c.name FROM products p JOIN categories c ON c.id=p.category_id
                WHERE p.id=625
            """)).scalar_one(),"Регулятори росту")
            self.assertEqual(c.execute(text("""
                SELECT c.name FROM fertilizers f JOIN categories c ON c.id=f.category_id
                WHERE f.name='N-Lock Max'
            """)).scalar_one(),"Стабілізатори азоту")
            self.assertEqual(c.execute(text("""
                SELECT count(*) FROM anna_nutrition_classification_audit_20261214
                WHERE (source_snapshot->>'name') IS NOT NULL
                  AND jsonb_typeof(ingredient_snapshot)='array'
            """)).scalar_one(),36)
            self.assertEqual(c.execute(text("""
                SELECT count(*) FROM categories WHERE is_deprecated=true
                  AND name IN ('Антистресанти','Біостимулятори та мікродобрива')
            """)).scalar_one(),2)


if __name__=="__main__":
    unittest.main()
