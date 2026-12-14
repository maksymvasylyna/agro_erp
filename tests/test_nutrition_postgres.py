"""Temporary PostgreSQL 17 rehearsal: additive taxonomy + 4-source FK upgrade.

Uses only the dedicated GitHub Actions ephemeral service, NEVER real AnnA.
"""
import os
import unittest
from flask import Flask
from sqlalchemy import text
from extensions import db
from modules.reference.nutrition.migration import ensure_schema
from modules.reference.nutrition.planning_schema import ensure_plan_sources


class NutritionPostgresMigrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = Flask(__name__)
        cls.app.config.update(SQLALCHEMY_DATABASE_URI=os.environ["NUTRITION_TEST_DATABASE_URL"])
        db.init_app(cls.app)
        cls.ctx = cls.app.app_context()
        cls.ctx.push()
        with db.engine.begin() as conn:
            # Stand-ins for exact existing source tables inspected by migration.
            conn.execute(text("""
                CREATE TABLE groups(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                                    name text NOT NULL UNIQUE);
                CREATE TABLE categories(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                                        name varchar(100) NOT NULL UNIQUE);
                CREATE TABLE products(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                                      name varchar(255), category_id bigint,
                                      group_id bigint, is_archived boolean NOT NULL DEFAULT false);
                CREATE TABLE seeds(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                                   name varchar(255));
                CREATE TABLE fertilizers(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY);
                CREATE TABLE biostimulants(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY);
                CREATE TABLE plan_operation_materials(
                    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    seed_id bigint REFERENCES seeds(id),
                    product_id bigint REFERENCES products(id),
                    unit_id bigint NOT NULL,
                    CHECK ((seed_id IS NOT NULL AND product_id IS NULL)
                           OR (seed_id IS NULL AND product_id IS NOT NULL))
                );
            """))
            # Constraint's stable name matches the existing production DB.
            conn.execute(text("""
                ALTER TABLE plan_operation_materials
                RENAME CONSTRAINT plan_operation_materials_check
                TO ck_plan_material_one_source
            """))
            conn.execute(text("""
                INSERT INTO groups(name) VALUES ('Добрива'),('Коректори живлення'),
                    ('Стимулятори росту'),('Засоби захисту рослин');
                INSERT INTO categories(name) VALUES ('Мікродобрива'),('Насіння кукурудзи'),
                    ('Фунгіциди'),('Азотні добрива');
                INSERT INTO products(name,category_id,group_id,is_archived) VALUES
                    ('Existing nitrogen fertilizer',1,1,false),
                    ('Existing fungicide',3,4,false);
                INSERT INTO seeds(name) VALUES ('Existing seed hybrid');
                INSERT INTO plan_operation_materials(seed_id,unit_id) VALUES(1,1);
            """))

    @classmethod
    def tearDownClass(cls):
        # Release read transactions first, or PostgreSQL DROP TABLE waits on
        # the Session's AccessShare locks until job timeout.
        db.session.remove()
        with db.engine.begin() as conn:
            for table in (
                "anna_nutrition_plan_schema_audit","anna_nutrition_review_queue",
                "anna_nutrition_schema_audit","plan_operation_materials",
                "biostimulants","fertilizers","products","seeds","categories","groups"
            ):
                conn.execute(text("DROP TABLE IF EXISTS " + table + " CASCADE"))
        db.session.remove()
        cls.ctx.pop()

    def test_additive_taxonomy_does_not_modify_existing_products(self):
        before = db.session.execute(text("""
            SELECT id,name,category_id,group_id,is_archived FROM products ORDER BY id
        """)).all()
        db.session.rollback()  # Release read locks before DDL on a second connection.
        result = ensure_schema()
        self.assertEqual(result["status"], "applied")
        self.assertEqual(result["seeded"], 16)  # already had 2 fertilizer categories
        after = db.session.execute(text("""
            SELECT id,name,category_id,group_id,is_archived FROM products ORDER BY id
        """)).all()
        self.assertEqual(before, after)
        self.assertEqual(
            db.session.execute(text("""
                SELECT directory FROM categories WHERE name='Мікродобрива'
            """)).scalar_one(), "fertilizer"
        )
        self.assertEqual(
            db.session.execute(text("""
                SELECT directory FROM categories WHERE name='Насіння кукурудзи'
            """)).scalar_one(), "seed"
        )
        self.assertEqual(
            db.session.execute(text("""
                SELECT count(*) FROM anna_nutrition_review_queue
            """)).scalar_one(), 1
        )
        db.session.rollback()
        repeat = ensure_schema()
        self.assertEqual(repeat["status"], "already_applied")
        self.assertEqual(
            db.session.execute(text("""
                SELECT count(*) FROM anna_nutrition_schema_audit
            """)).scalar_one(), 1
        )

    def test_preserve_legacy_material_and_allow_four_foreign_keys(self):
        first=ensure_plan_sources()
        self.assertEqual(first["status"], "verified")
        self.assertEqual(first["material_rows"], 1)
        with db.engine.begin() as conn:
            conn.execute(text("INSERT INTO fertilizers DEFAULT VALUES"))
            conn.execute(text("INSERT INTO biostimulants DEFAULT VALUES"))
            conn.execute(text("""
                INSERT INTO plan_operation_materials(fertilizer_id,unit_id)
                VALUES (1,1)
            """))
            conn.execute(text("""
                INSERT INTO plan_operation_materials(biostimulant_id,unit_id)
                VALUES (1,1)
            """))
            counts=conn.execute(text("""
                SELECT count(*),count(seed_id),count(fertilizer_id),
                       count(biostimulant_id) FROM plan_operation_materials
            """)).one()
            self.assertEqual(tuple(counts),(3,1,1,1))
        # It must NOT silently accept two different sources in one line.
        with self.assertRaises(Exception):
            with db.engine.begin() as conn:
                conn.execute(text("""
                    INSERT INTO plan_operation_materials(seed_id,fertilizer_id,unit_id)
                    VALUES (1,1,1)
                """))
        repeat=ensure_plan_sources()
        self.assertEqual(repeat["status"], "verified")
        self.assertEqual(repeat["material_rows"], 3)
        self.assertEqual(
            db.session.execute(text("""
                SELECT count(*) FROM anna_nutrition_plan_schema_audit
            """)).scalar_one(), 1
        )


if __name__ == "__main__":
    unittest.main()
