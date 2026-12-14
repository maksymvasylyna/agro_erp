"""SQLite integration tests for the phase-2 universal TMC picker.

Every test runs in a disposable in-memory database; no production writes.
"""
import os
import unittest

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.pop("RENDER_DATABASE_URL", None)
os.environ["SECRET_KEY"] = "picker-tests-only-2026"

from app import create_app
from extensions import db
from modules.reference.categories.models import Category
from modules.reference.groups.models import Group
from modules.reference.manufacturers.models import Manufacturer
from modules.reference.products.models import Product
from modules.reference.seeds.models import Seed
from modules.reference.treatment_types.models import TreatmentType
from modules.reference.units.models import Unit


class MaterialPickerTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.client = self.app.test_client()

        self.liter = Unit(name="л")
        self.packs = Unit(name="п.о.")
        self.manufacturer = Manufacturer(name="Виробник ЛГ")
        self.alt_manufacturer = Manufacturer(name="Тест Виробник Два")
        self.fungicide = Category(name="Фунгіциди")
        self.fertilizer = Category(name="Мікродобрива")
        self.fungicide_group = Group(name="Системні")
        db.session.add_all([
            self.liter, self.packs, self.manufacturer,
            self.alt_manufacturer, self.fungicide, self.fertilizer,
            self.fungicide_group,
        ])
        db.session.flush()
        self.seed = Seed(
            name="LG SUN 4014 CLP", manufacturer=self.manufacturer,
            crop="Соняшник", kind="Гібрид", maturity="середньостиглий",
            packaging_unit=self.packs, is_archived=False,
        )
        self.seed2 = Seed(
            name="LG CORN 320", manufacturer=self.alt_manufacturer,
            crop="Кукурудза", kind="Гібрид", fao=320,
            is_archived=False,  # no verified unit
        )
        self.product = Product(
            name="Фунгіцид ALPHA 250 SC-909",
            category=self.fungicide, group=self.fungicide_group,
            manufacturer=self.manufacturer, unit=self.liter,
            formulation_code="SC-909", composition="Азоксистробін 250 г/л",
            is_archived=False,
        )
        self.micro = Product(
            name="Стартове мікродобриво М-111",
            category=self.fertilizer, manufacturer=self.alt_manufacturer,
            unit=self.liter, is_archived=False,
        )
        self.archived = Product(
            name="ARCHIVED MATERIAL 4014", category=self.fungicide,
            unit=self.liter, manufacturer=self.manufacturer,
            is_archived=True,
        )
        db.session.add_all([self.seed, self.seed2, self.product, self.micro,
                            self.archived])
        db.session.commit()
        self.plan_types_before = TreatmentType.query.count()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def get(self, **params):
        response = self.client.get("/materials/api/search", query_string=params)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        return response.get_json()

    def facets(self, **params):
        response = self.client.get("/materials/api/facets", query_string=params)
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        return response.get_json()["facets"]

    def test_middle_of_name_and_code_search_across_sources(self):
        found = self.get(q="4014")["items"]
        self.assertEqual([x["material_key"] for x in found],
                         [f"seed:{self.seed.id}"])
        self.assertEqual(found[0]["unit_name"], "п.о.")
        self.assertEqual(found[0]["crop"], "Соняшник")
        self.assertEqual(found[0]["manufacturer_name"], "Виробник ЛГ")
        self.assertEqual(
            [x["material_key"] for x in self.get(q="SC-909")["items"]],
            [f"product:{self.product.id}"]
        )
        self.assertEqual(
            [x["material_key"] for x in self.get(q="909")["items"]],
            [f"product:{self.product.id}"]
        )
        self.assertEqual(
            [x["material_key"] for x in self.get(q="стробін")["items"]],
            [f"product:{self.product.id}"]
        )
        self.assertEqual(
            [x["material_key"] for x in self.get(q="320")["items"]],
            [f"seed:{self.seed2.id}"]
        )

    def test_product_and_seed_filters_respect_directory_metadata(self):
        self.assertEqual(
            [x["material_key"] for x in self.get(
                source="seed", crop="Соняшник", kind="Гібрид",
                maturity="середньостиглий", manufacturer_id=str(self.manufacturer.id),
            )["items"]],
            [f"seed:{self.seed.id}"]
        )
        self.assertEqual(
            [x["material_key"] for x in self.get(
                source="seed", crop="Кукурудза", fao="320"
            )["items"]],
            [f"seed:{self.seed2.id}"]
        )
        self.assertEqual(
            [x["material_key"] for x in self.get(
                source="product", category_id=str(self.fungicide.id),
                group_id=str(self.fungicide_group.id),
                manufacturer_id=str(self.manufacturer.id),
                unit_id=str(self.liter.id)
            )["items"]],
            [f"product:{self.product.id}"]
        )

    def test_fertilizers_have_their_own_source_instead_of_a_product_category_hack(self):
        results = self.get(source="fertilizer")["items"]
        self.assertEqual(results, [])
        # Old products remain in the original catalog until separately audited.
        self.assertEqual(len(self.get(source="product")["items"]), 2)
        self.assertEqual(len(self.get(source="all")["items"]), 4)
        self.assertNotIn("ARCHIVED MATERIAL 4014",
                         [item["name"] for item in self.get()["items"]])

    def test_cascading_facets_and_missing_unit(self):
        crop_facets = self.facets(source="seed")
        self.assertNotIn("categories", crop_facets)
        self.assertNotIn("groups", crop_facets)
        crop_names = {x["label"] for x in crop_facets["crops"]["options"]}
        self.assertEqual(crop_names, {"Соняшник", "Кукурудза"})
        self.assertEqual(
            crop_facets["fao_values"]["options"],
            [{"label": "320", "value": "320"}]
        )
        self.assertEqual(
            [x["label"] for x in self.facets(
                source="seed", crop="Соняшник"
            )["manufacturers"]["options"]],
            ["Виробник ЛГ"]
        )
        # Facets ignore their own filter, so the user can undo/reselect it.
        selected = self.facets(source="seed", crop="Соняшник")
        self.assertEqual(
            {x["label"] for x in selected["crops"]["options"]},
            {"Соняшник", "Кукурудза"},
        )
        selected = self.get(source="seed", crop="Кукурудза")["items"][0]
        self.assertIsNone(selected["unit_id"])
        self.assertIsNone(selected["unit_name"])
        categories = self.facets(source="product")["categories"]["options"]
        self.assertEqual({x["label"] for x in categories},
                         {"Фунгіциди", "Мікродобрива"})

    def test_literals_not_wildcards_and_invalid_filters(self):
        self.assertFalse(self.get(q="%")["items"])
        self.assertFalse(self.get(q="_")["items"])
        for args in (
            {"page": "0"}, {"page": "1001"}, {"page": "-1"},
            {"page": "abc"}, {"source": "malicious"},
            {"category_id": "1 OR 1=1"}, {"category_id": "-1"},
            {"q": "x" * 121}, {"crop": "x" * 121},
            {"source": "seed", "group_id": "2"},
            {"source": "product", "fao": "320"},
        ):
            with self.subTest(args=args):
                response = self.client.get("/materials/api/search",
                                           query_string=args)
                self.assertEqual(response.status_code, 400, args)
                self.assertIn("error", response.get_json())

    def test_pagination_has_no_full_catalog_download(self):
        for i in range(43):
            db.session.add(Product(
                name=f"PAGED-{i:03d}", category=self.fungicide,
                manufacturer=self.manufacturer, unit=self.liter
            ))
        db.session.commit()
        first = self.get(q="PAGED", page="1")
        second = self.get(q="PAGED", page="2")
        self.assertEqual(first["page_size"], 40)
        self.assertEqual(len(first["items"]), 40)
        self.assertTrue(first["has_more"])
        self.assertFalse(first["has_previous"])
        self.assertEqual(len(second["items"]), 3)
        self.assertFalse(second["has_more"])
        self.assertTrue(second["has_previous"])
        self.assertEqual(
            len({x["material_key"] for x in first["items"] + second["items"]}),
            43
        )

    def test_picker_page_and_api_are_read_only(self):
        response = self.client.get("/materials/picker")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        for label in ("Швидкий пошук", "Каталог із фільтрами",
                      "Насіння", "Добрива", "Продукти / ЗЗР"):
            self.assertIn(label, html)
        self.assertIn("/materials/api/search", html)
        self.assertIn("/materials/api/facets", html)
        self.assertIn("js/material_picker.js", html)
        self.assertIn("не зберігає план", html)
        self.assertEqual(self.client.post("/materials/api/search").status_code, 405)
        self.assertEqual(self.client.post("/materials/api/facets").status_code, 405)
        self.assertEqual(self.client.post("/materials/picker").status_code, 405)
        self.assertEqual(TreatmentType.query.count(), self.plan_types_before)

    def test_archive_and_rename_immediately_reflected(self):
        self.seed.name = "LG NEW 2027 TEST"
        self.product.is_archived = True
        db.session.commit()
        self.assertEqual(
            [x["material_key"] for x in self.get(q="2027")["items"]],
            [f"seed:{self.seed.id}"]
        )
        self.assertFalse(self.get(q="SC-909")["items"])
        self.assertEqual(len(self.get(source="product")["items"]), 1)


if __name__ == "__main__":
    unittest.main()
