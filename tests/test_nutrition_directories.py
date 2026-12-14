"""AnnA nutrition four-directory acceptance on disposable SQLite, no live writes."""
import json
import os
import unittest
from decimal import Decimal

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.pop("RENDER_DATABASE_URL", None)
os.environ["SECRET_KEY"] = "nutrition-four-directories-test-secret-2026"
os.environ["ADMIN_PASSWORD"] = "nutrition-only-demo-admin-password-2026"

# Import the V2 models BEFORE create_app, as required by the preview test flow.
from modules.plans.operation_models import PlanOperation, PlanMaterial
from app import create_app
from extensions import db
from modules.materials.registry import MATERIAL_SOURCES, resolve_material, list_materials
from modules.materials.search import parse_search_params, search_materials
from modules.reference.categories.models import Category
from modules.reference.nutrition.models import Fertilizer, Biostimulant
from modules.reference.products.models import Product
from modules.reference.seeds.models import Seed
from modules.reference.manufacturers.models import Manufacturer
from modules.reference.units.models import Unit
from modules.plans.v2_builder.reporting import summary_rows

import test_plan_v2_builder as v2_fixture


class NutritionCatalogTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config.update(
            TESTING=True, WTF_CSRF_ENABLED=False,
            SECRET_KEY="nutrition-four-directories-test-secret-2026",
            ADMIN_PASSWORD="nutrition-only-demo-admin-password-2026",
        )
        self.context = self.app.app_context()
        self.context.push()
        self.client = self.app.test_client()
        response = self.client.post("/admin/login", data={
            "password": self.app.config["ADMIN_PASSWORD"]
        })
        self.assertEqual(response.status_code, 302)

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.context.pop()

    def test_distinct_catalogs_and_navigation_are_available_after_login(self):
        for path, expected in (
            ("/reference", "Добрива"), ("/fertilizers/", "Добрива"),
            ("/biostimulants/", "Біостимулятори"),
            ("/categories/", "Категорії"),
        ):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200, path)
            self.assertIn(expected, response.get_data(as_text=True))
        self.assertEqual(MATERIAL_SOURCES,
                         {"product", "seed", "fertilizer", "biostimulant"})

    def test_can_create_two_distinct_records_with_same_numeric_id(self):
        manufacturer = Manufacturer(name="TEST Quantum")
        unit = Unit(name="л")
        fc = Category(name="Азотні добрива", directory="fertilizer")
        bc = Category(name="Амінокислотні біостимулятори",
                      directory="biostimulant")
        db.session.add_all([manufacturer, unit, fc, bc])
        db.session.commit()
        form_data = {
            "name": "Quantum Example", "manufacturer": str(manufacturer.id),
            "unit": str(unit.id), "container": "5 л",
            "formulation_name": "Розчин", "composition": "N 10 %",
            "source_url": "https://example.org/test-document",
            "function_tags": ["antistress"],
        }
        a = self.client.post("/fertilizers/create", data={
            **form_data, "category": str(fc.id), "nutrient_formula": "N 10%"
        })
        self.assertEqual(a.status_code, 302, a.get_data(as_text=True))
        b = self.client.post("/biostimulants/create", data={
            **form_data, "category": str(bc.id), "active_basis": "Амінокислоти"
        })
        self.assertEqual(b.status_code, 302, b.get_data(as_text=True))
        f = Fertilizer.query.one()
        bio = Biostimulant.query.one()
        self.assertEqual(f.id, bio.id)
        self.assertNotEqual(f"fertilizer:{f.id}", f"biostimulant:{bio.id}")
        self.assertEqual(f.nutrient_formula, "N 10%")
        self.assertEqual(bio.active_basis, "Амінокислоти")
        self.assertEqual(f.functional_labels, ["Антистресова дія"])
        self.assertEqual(resolve_material(f"fertilizer:{f.id}")["source"],
                         "fertilizer")
        self.assertEqual(resolve_material(f"biostimulant:{bio.id}")["source"],
                         "biostimulant")
        self.assertEqual(len(list_materials(source="fertilizer")), 1)
        self.assertEqual(len(list_materials(source="biostimulant")), 1)
        self.assertEqual(
            [i["source"] for i in search_materials(
                parse_search_params({"source": "fertilizer"})
            )["items"]], ["fertilizer"],
        )

    def test_category_scope_is_enforced_for_new_records(self):
        manufacturer = Manufacturer(name="TEST Another")
        unit = Unit(name="л")
        wrong = Category(name="Гербіциди", directory="product")
        db.session.add_all([manufacturer, unit, wrong])
        db.session.commit()
        response = self.client.post("/fertilizers/create", data={
            "name":"WrongCategory", "manufacturer":str(manufacturer.id),
            "unit":str(unit.id), "container":"1 л",
            "category":str(wrong.id),
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Fertilizer.query.count(), 0)

    def test_case_insensitive_duplicate_rejected(self):
        manufacturer = Manufacturer(name="TEST Producer")
        unit = Unit(name="л")
        c = Category(name="Мікродобрива", directory="fertilizer")
        db.session.add_all([manufacturer, unit, c])
        db.session.commit()
        base = {"name":"Quantum Alpha", "manufacturer":str(manufacturer.id),
                "unit":str(unit.id), "container":"1 л", "category":str(c.id)}
        first = self.client.post("/fertilizers/create", data=base)
        second = self.client.post("/fertilizers/create", data={
            **base, "name": "quantum alpha"
        })
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(Fertilizer.query.count(), 1)

    def test_archive_and_restore_feed_live_registry(self):
        manufacturer = Manufacturer(name="TEST M")
        unit = Unit(name="л")
        c = Category(name="Мікродобрива", directory="fertilizer")
        db.session.add_all([manufacturer, unit, c])
        db.session.flush()
        f = Fertilizer(name="Quantum Temp", manufacturer=manufacturer,
                       category=c, unit=unit, container="1 л")
        db.session.add(f)
        db.session.commit()
        key = f"fertilizer:{f.id}"
        self.assertIsNotNone(resolve_material(key))
        response=self.client.post(f"/fertilizers/{f.id}/archive")
        self.assertEqual(response.status_code, 302)
        self.assertIsNone(resolve_material(key))
        self.assertIsNotNone(resolve_material(key, include_archived=True))
        response=self.client.post(f"/fertilizers/{f.id}/restore")
        self.assertEqual(response.status_code, 302)
        self.assertIsNotNone(resolve_material(key))


class NutritionPlanningTests(unittest.TestCase):
    setUp = v2_fixture.V2BuilderTests.setUp
    tearDown = v2_fixture.V2BuilderTests.tearDown
    endpoint = v2_fixture.V2BuilderTests.endpoint
    save = v2_fixture.V2BuilderTests.save
    operation = v2_fixture.V2BuilderTests.operation
    material = v2_fixture.V2BuilderTests.material

    def test_four_sources_save_and_aggregate_without_cross_join(self):
        self.app.config.update(
            SECRET_KEY="nutrition-four-directories-test-secret-2026",
            ADMIN_PASSWORD="nutrition-only-demo-admin-password-2026",
            WTF_CSRF_ENABLED=False,
        )
        login = self.client.post("/admin/login", data={
            "password": self.app.config["ADMIN_PASSWORD"]
        })
        self.assertEqual(login.status_code, 302)
        self.client.get("/fields/select-season", query_string={
            "year": 2027, "next": "/v2/plans/"
        })
        m = Manufacturer.query.first()
        u = Unit.query.filter_by(name="л").one()
        c1 = Category(name="Комплексні добрива", directory="fertilizer")
        c2 = Category(name="Амінокислотні біостимулятори",
                      directory="biostimulant")
        db.session.add_all([c1, c2])
        db.session.flush()
        fertilizer = Fertilizer(name="TEST-FERTILIZER", manufacturer=m,
                                unit=u, category=c1, container="5 л")
        biostimulant = Biostimulant(name="TEST-BIOSTIMULANT",
                                   manufacturer=m, unit=u, category=c2,
                                   container="1 л")
        db.session.add_all([fertilizer, biostimulant])
        db.session.commit()
        operations = [
            self.operation(self.ids["spray"],
                           self.material("seed", self.ids["seed"], "1"),
                           self.material("product", self.ids["product"], "0.2"),
                           self.material("fertilizer", fertilizer.id, "2"),
                           self.material("biostimulant", biostimulant.id, "0.3"))
        ]
        result = self.save(operations)
        self.assertEqual(result.status_code, 302, result.get_data(as_text=True))
        row = PlanOperation.query.one()
        sources = {material.material_key for material in row.materials}
        self.assertEqual(sources, {
            f"seed:{self.ids['seed']}", f"product:{self.ids['product']}",
            f"fertilizer:{fertilizer.id}", f"biostimulant:{biostimulant.id}",
        })
        plan = row.plan
        needs = summary_rows(plan.season, stage="ready")
        by_type = {x["type"]: x for x in needs}
        self.assertEqual(len(needs), 4)
        self.assertEqual(by_type["Добрива"]["quantity"], Decimal("165.000"))
        self.assertEqual(by_type["Біостимулятори"]["quantity"], Decimal("24.750"))
        self.assertEqual(by_type["Продукти (ЗЗР)"]["quantity"], Decimal("16.500"))
        self.assertEqual(by_type["Насіння"]["quantity"], Decimal("82.500"))
        # User-facing summary and generated PDF must accept all four sources.
        html = self.client.get("/v2/plans/summary?stage=ready")
        self.assertEqual(html.status_code, 200)
        for category in ("Добрива", "Біостимулятори", "Продукти (ЗЗР)", "Насіння"):
            self.assertIn(category, html.get_data(as_text=True))
        pdf = self.client.get("/v2/plans/summary/pdf?stage=ready")
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.data.startswith(b"%PDF"))



if __name__ == "__main__":
    unittest.main()
