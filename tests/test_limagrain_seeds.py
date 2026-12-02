"""Isolated SQLite tests for the sourced LG Seeds catalog and AgroERP seed module."""
import copy
import json
import re
import unittest

from app import create_app
from extensions import db
from modules.reference.seeds.catalog_import import EXPECTED, SOURCE, validate_catalog
from modules.reference.seeds.latin_name_migration import build_rename_plan
from modules.reference.seeds.models import Seed
from modules.reference.manufacturers.models import Manufacturer
from modules.reference.products.models import Product
from modules.reference.units.models import Unit
from sqlalchemy import inspect


class LimagrainSeedCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = json.loads(SOURCE.read_text(encoding="utf-8"))

    def test_official_126_entries_complete_and_unique(self):
        self.assertTrue(validate_catalog(self.catalog))
        seeds = self.catalog["products"]
        self.assertEqual(126, len(seeds))
        self.assertEqual(126, len({s["source_url"].rstrip("/") for s in seeds}))
        self.assertTrue(all(s["detail_verified"] and s["maturity"] for s in seeds))
        self.assertEqual(28, sum(s["fao"] is not None for s in seeds))
        self.assertEqual(126, sum(EXPECTED.values()))
        self.assertEqual(1, sum(s["name"] == "LG OPTIMIST" for s in seeds))
        self.assertFalse(any(s["name"] == "ЛГ ОПТІМІСТ" for s in seeds))
        self.assertTrue(all(s["name"].isascii() for s in seeds))
        self.assertTrue(all(s["name_original_uk"] for s in seeds))
        self.assertTrue(all(s["container"] is None for s in seeds))
        self.assertTrue(all(s["seed_unit"] is None for s in seeds))
        self.assertTrue(all(s["source_url"].startswith("https://lgseeds.com.ua/product/") for s in seeds))

    def test_all_latin_names_are_sourced_and_map_to_previous_identity(self):
        plan = build_rename_plan(self.catalog)
        self.assertEqual(126, len(plan))
        self.assertEqual(
            {"old": "ЛГ31305", "new": "LG31305",
             "crop": "Кукурудза на зерно",
             "source": "official_product_page_latin_heading"},
            plan["https://lgseeds.com.ua/product/kukurudza-na-zerno/lg31305/"],
        )
        self.assertEqual("JODIE",
                         plan["https://lgseeds.com.ua/product/kukurudza-na-sylos/dzhodi/"]["new"])
        self.assertEqual("HONOREEN",
                         plan["https://lgseeds.com.ua/product/kukurudza-na-sylos/honorin/"]["new"])
        self.assertEqual("LG AUCKLAND",
                         plan["https://lgseeds.com.ua/product/ripak-ozymyj/lg-auckland/"]["new"])
        self.assertEqual("CARLTON CL",
                         plan["https://lgseeds.com.ua/product/ripak-ozymyj/karlton-sl/"]["new"])

    def test_rename_plan_rejects_cyrillic_or_duplicate(self):
        bad = copy.deepcopy(self.catalog)
        bad["products"][0]["name"] = "БОКСЕР"
        with self.assertRaises(ValueError):
            build_rename_plan(bad)
        bad = copy.deepcopy(self.catalog)
        bad["products"][1]["name"] = bad["products"][0]["name"]
        bad["products"][1]["crop"] = bad["products"][0]["crop"]
        with self.assertRaises(ValueError):
            build_rename_plan(bad)

    def test_reject_invented_packaging(self):
        bad = copy.deepcopy(self.catalog)
        bad["products"][0]["container"] = "20 кг"
        with self.assertRaises(ValueError):
            validate_catalog(bad)

    def test_reject_unsupported_fao_and_name_duplicate(self):
        bad = copy.deepcopy(self.catalog)
        bad["products"][0]["fao"] = 250
        with self.assertRaises(ValueError):
            validate_catalog(bad)
        bad = copy.deepcopy(self.catalog)
        bad["products"][1]["name"] = bad["products"][0]["name"]
        bad["products"][1]["crop"] = bad["products"][0]["crop"]
        with self.assertRaises(ValueError):
            validate_catalog(bad)

    def test_reject_false_registration_claim(self):
        bad = copy.deepcopy(self.catalog)
        bad["registration_verified"] = True
        with self.assertRaises(ValueError):
            validate_catalog(bad)


class SeedUnitMigrationTests(unittest.TestCase):
    def test_category_mapping_and_existing_units(self):
        from modules.reference.seeds.unit_migration import build_updates
        categories = ["Насіння кукурудзи", "Насіння соняшнику",
                      "Насіння ріпаку озимого", "Насіння пшениці",
                      "Насіння ячменю", "Насіння гороху", "Насіння сої"]
        rows = [{"id": i, "category": category,
                 "packaging_unit_id": 4 if i == 0 else None}
                for i, category in enumerate(categories)]
        changes, counts = build_updates(rows, {"п.од.": 4, "т": 1})
        self.assertEqual(counts, {"п.од.": 3, "т": 3})
        self.assertEqual({r["id"]: r["new_unit"] for r in changes},
                         {1: 4, 2: 4, 3: 1, 4: 1, 5: 1})
        self.assertTrue(all(r["old_unit"] is None for r in changes))
        with self.assertRaises(ValueError):
            build_updates(rows, {"т": 1})

    def test_wrong_existing_unit_is_recorded_for_audit(self):
        from modules.reference.seeds.unit_migration import build_updates
        rows = [{"id": 8, "category": "Насіння гороху", "packaging_unit_id": 4}]
        changes, counts = build_updates(rows, {"п.од.": 4, "т": 1})
        self.assertEqual(changes, [{"id": 8, "old_unit": 4, "new_unit": 1}])
        self.assertEqual(counts, {"т": 1})


class LimagrainSeedDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.ctx = self.app.app_context()
        self.ctx.push()
        manufacturer = Manufacturer.query.filter_by(name="TEST-LG-SEEDS").first()
        if manufacturer is None:
            manufacturer = Manufacturer(name="TEST-LG-SEEDS")
            db.session.add(manufacturer)
            db.session.flush()
        self.manufacturer_id = manufacturer.id
        self.unit = Unit(name="TEST-SEED-PACK-UNIT")
        db.session.add(self.unit)
        db.session.flush()
        self.unit_id = self.unit.id
        self.hybrid = Seed(
            name="LG-TEST-500", crop="Кукурудза на зерно", kind="Гібрид",
            fao=290, maturity="середньоранній", manufacturer_id=manufacturer.id,
            technology="Тестова технологія", packaging=None,
            packaging_unit_id=self.unit_id,
            description="Джерельна характеристика для збереження",
            sowing_rate="60-70 тис./га",
            source_url="https://lgseeds.com.ua/product/kukurudza-na-zerno/lg31305/",
        )
        self.variety = Seed(
            name="LG-TEST-WHEAT", crop="Пшениця", kind="Сорт",
            maturity="ранній", manufacturer_id=manufacturer.id,
            source_url="https://lgseeds.com.ua/product/pshenyczya/lg-kvitum/",
        )
        self.archived = Seed(
            name="LG-TEST-ARCHIVE", crop="Ріпак озимий", kind="Гібрид",
            maturity="середньостиглий", manufacturer_id=manufacturer.id, is_archived=True,
        )
        from modules.reference.categories.models import Category
        self.corn_category = Category(name="Насіння кукурудзи")
        self.wheat_category = Category(name="Насіння пшениці")
        self.rape_category = Category(name="Насіння ріпаку озимого")
        self.hybrid.category = self.corn_category
        self.variety.category = self.wheat_category
        self.archived.category = self.rape_category
        db.session.add_all([self.hybrid, self.variety, self.archived])
        db.session.commit()

    def tearDown(self):
        Seed.query.filter(Seed.manufacturer_id == self.manufacturer_id).delete(synchronize_session=False)
        from modules.reference.categories.models import Category
        Category.query.filter(Category.id.in_([self.corn_category.id, self.wheat_category.id, self.rape_category.id])).delete(synchronize_session=False)
        Unit.query.filter(Unit.id == self.unit_id).delete(synchronize_session=False)
        Manufacturer.query.filter_by(id=self.manufacturer_id).delete(synchronize_session=False)
        db.session.commit()
        self.ctx.pop()

    def test_active_tab_and_filters(self):
        with self.app.test_client() as client:
            res = client.get("/seeds")
            self.assertEqual(200, res.status_code)
            page = res.get_data(as_text=True)
            self.assertIn("LG-TEST-500", page)
            self.assertIn("LG-TEST-WHEAT", page)
            self.assertNotIn("LG-TEST-ARCHIVE", page)
            self.assertIn("290", page)
            self.assertIn('data-seed-row', page)
            self.assertIn('js/seeds_filters.js', page)
            self.assertIn('id="seeds-reset-filters"', page)
            self.assertIn("TEST-SEED-PACK-UNIT", page)
            # Exactly six planning columns plus a separate actions column.
            header = re.search(r'<thead class="text-center">(.*?)</thead>', page, re.S).group(1)
            self.assertEqual(7, header.count("<th"))
            for label in ("Сорт / гібрид", "Категорія", "Тип", "ФАО", "Стиглість", "Одиниці виміру", "Дії"):
                self.assertIn(label, header)
            for label in ("Виробник", "Технологія", "Особливості", "Джерело"):
                self.assertNotIn(f"<th>{label}</th>", header)
            self.assertNotIn("LG Seeds</a>", page)
            self.assertIn('name="maturity"', page)
            self.assertNotIn('name="manufacturer"', page)
            self.assertNotIn('name="technology"', page)
            self.assertNotIn("Фільтрувати</button>", page.split("<noscript>")[0])

            filtered = client.get("/seeds?q=LG-TEST-WHEAT&server_filter=1")
            self.assertEqual(200, filtered.status_code)
            filtered_text = filtered.get_data(as_text=True)
            self.assertIn("LG-TEST-WHEAT", filtered_text)
            self.assertNotIn("LG-TEST-500", filtered_text)

            archived = client.get("/seeds?archived=archived")
            self.assertEqual(200, archived.status_code)
            self.assertIn("LG-TEST-ARCHIVE", archived.get_data(as_text=True))
            self.assertNotIn("LG-TEST-WHEAT", archived.get_data(as_text=True))

    def test_reference_menu_and_edit_forms(self):
        with self.app.test_client() as client:
            hub = client.get("/reference")
            self.assertEqual(200, hub.status_code)
            self.assertIn('href="/seeds"', hub.get_data(as_text=True))
            form = client.get("/seeds/create")
            self.assertEqual(200, form.status_code)
            self.assertIn("ФАО", form.get_data(as_text=True))
            edit = client.get(f"/seeds/{self.hybrid.id}/edit")
            self.assertEqual(200, edit.status_code)
            self.assertIn("LG-TEST-500", edit.get_data(as_text=True))

            content = edit.get_data(as_text=True)
            for field in ("name", "category", "kind", "fao", "maturity", "packaging_unit"):
                self.assertIn(f'name="{field}"', content)
            self.assertIn('href="/units"', content)
            self.assertIn("TEST-SEED-PACK-UNIT", content)
            self.assertIn(f'value="{self.unit_id}"', content)
            self.assertIn("selected", content)
            for field in ("packaging", "manufacturer", "technology", "crop_use", "oil_type",
                          "grain_type", "quality_group", "sowing_rate", "description",
                          "seed_unit", "source_url"):
                self.assertNotIn(f'name="{field}"', content)

    def test_saving_six_fields_preserves_source_and_other_traits(self):
        with self.app.test_client() as client:
            old_manufacturer = self.hybrid.manufacturer_id
            old_source = self.hybrid.source_url
            response = client.post(f"/seeds/{self.hybrid.id}/edit", data={
                "name": "LG-TEST-500",
                "category": str(self.corn_category.id),
                "kind": "Гібрид",
                "fao": "290",
                "maturity": "середньостиглий",
                "packaging_unit": str(self.unit_id),
            })
            self.assertEqual(response.status_code, 302)
            db.session.refresh(self.hybrid)
            self.assertEqual(self.hybrid.maturity, "середньостиглий")
            self.assertEqual(self.hybrid.packaging_unit_id, self.unit_id)
            self.assertEqual(self.hybrid.packaging_unit.name, "TEST-SEED-PACK-UNIT")
            self.assertIsNone(self.hybrid.packaging)
            self.assertEqual(self.hybrid.manufacturer_id, old_manufacturer)
            self.assertEqual(self.hybrid.source_url, old_source)
            self.assertEqual(self.hybrid.technology, "Тестова технологія")
            self.assertEqual(self.hybrid.description, "Джерельна характеристика для збереження")
            self.assertEqual(self.hybrid.sowing_rate, "60-70 тис./га")

    def test_create_defaults_to_limagrain_without_visible_manufacturer(self):
        with self.app.test_client() as client:
            response = client.post("/seeds/create", data={
                "name": "LG-TEST-NEW",
                "category": str(self.rape_category.id),
                "kind": "Гібрид",
                "fao": "",
                "maturity": "середньоранній",
                "packaging_unit": "",
            })
            self.assertEqual(response.status_code, 302)
            created = Seed.query.filter_by(name="LG-TEST-NEW").one()
            self.assertEqual(created.manufacturer.name, "Limagrain")
            self.assertIsNone(created.packaging_unit_id)
            self.assertIsNone(created.packaging)
            db.session.delete(created)
            db.session.commit()

    def test_server_fallback_filters_visible_fields_only(self):
        with self.app.test_client() as client:
            response = client.get("/seeds?q=290&server_filter=1")
            page = response.get_data(as_text=True)
            self.assertIn("LG-TEST-500", page)
            self.assertNotIn("LG-TEST-WHEAT", page)

            response = client.get("/seeds?maturity=ранній&server_filter=1")
            page = response.get_data(as_text=True)
            self.assertIn("LG-TEST-WHEAT", page)
            self.assertNotIn("LG-TEST-500", page)

    def test_unit_dictionary_changes_are_immediately_reflected(self):
        with self.app.test_client() as client:
            self.unit.name = "TEST-SEED-PACK-RENAMED"
            db.session.commit()
            list_page = client.get("/seeds").get_data(as_text=True)
            self.assertIn("TEST-SEED-PACK-RENAMED", list_page)
            editor = client.get(f"/seeds/{self.hybrid.id}/edit").get_data(as_text=True)
            self.assertIn("TEST-SEED-PACK-RENAMED", editor)
            self.assertIn('href="/units"', editor)
            self.assertEqual(self.hybrid.packaging_unit_id, self.unit_id)

    def test_unit_fk_and_dependency_prevent_deleting_in_use_unit(self):
        constraints = inspect(db.engine).get_foreign_keys("seeds")
        self.assertTrue(any(
            c.get("referred_table") == "units" and
            "packaging_unit_id" in c.get("constrained_columns", [])
            for c in constraints
        ))
        with self.app.test_client() as client:
            response = client.post(f"/units/delete/{self.unit_id}")
            self.assertEqual(response.status_code, 302)
            self.assertIsNotNone(db.session.get(Unit, self.unit_id))

    def test_invalid_unit_cannot_be_saved(self):
        with self.app.test_client() as client:
            response = client.post(f"/seeds/{self.hybrid.id}/edit", data={
                "name": "LG-TEST-500",
                "category": str(self.corn_category.id),
                "kind": "Гібрид",
                "fao": "290",
                "maturity": "середньоранній",
                "packaging_unit": "999999999",
            })
            self.assertEqual(response.status_code, 200)
            db.session.refresh(self.hybrid)
            self.assertEqual(self.hybrid.packaging_unit_id, self.unit_id)

    def test_server_side_search_matches_current_unit_name(self):
        with self.app.test_client() as client:
            response = client.get("/seeds?q=TEST-SEED-PACK-UNIT&server_filter=1")
            self.assertEqual(response.status_code, 200)
            page = response.get_data(as_text=True)
            self.assertIn("LG-TEST-500", page)
            self.assertNotIn("LG-TEST-WHEAT", page)

    def test_editor_rejects_cyrillic_cultivar_name(self):
        with self.app.test_client() as client:
            response = client.post(f"/seeds/{self.hybrid.id}/edit", data={
                "name": "ЛГ31305",
                "category": str(self.corn_category.id),
                "kind": "Гібрид",
                "fao": "290",
                "maturity": "середньоранній",
                "packaging_unit": str(self.unit_id),
            })
            self.assertEqual(200, response.status_code)
            self.assertIn("Назву сорту або гібрида вводьте латиницею.",
                          response.get_data(as_text=True))
            db.session.refresh(self.hybrid)
            self.assertEqual("LG-TEST-500", self.hybrid.name)

    def test_editor_preserves_original_latin_product_labels(self):
        with self.app.test_client() as client:
            response = client.post(f"/seeds/{self.hybrid.id}/edit", data={
                "name": "LG31305",
                "category": str(self.corn_category.id),
                "kind": "Гібрид",
                "fao": "290",
                "maturity": "середньоранній",
                "packaging_unit": str(self.unit_id),
            })
            self.assertEqual(302, response.status_code)
            db.session.refresh(self.hybrid)
            self.assertEqual("LG31305", self.hybrid.name)
            self.assertEqual(self.unit_id, self.hybrid.packaging_unit_id)

    def test_seeds_do_not_enter_chemical_products(self):
        self.assertEqual(
            0, Product.query.filter(Product.name.like("LG-TEST-%")).count()
        )
        self.assertEqual(
            3, Seed.query.filter_by(manufacturer_id=self.manufacturer_id).count()
        )


if __name__ == "__main__":
    unittest.main()
