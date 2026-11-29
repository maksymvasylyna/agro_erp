"""Isolated SQLite tests for the sourced LG Seeds catalog and AgroERP seed module."""
import copy
import json
import unittest

from app import create_app
from extensions import db
from modules.reference.seeds.catalog_import import EXPECTED, SOURCE, validate_catalog
from modules.reference.seeds.models import Seed
from modules.reference.manufacturers.models import Manufacturer
from modules.reference.products.models import Product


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
        self.assertEqual(1, sum(s["name"] == "ЛГ ОПТІМІСТ" for s in seeds))
        self.assertFalse(any(s["name"] == "ЛГ ОПТИМІСТ" for s in seeds))
        self.assertTrue(all(s["container"] is None for s in seeds))
        self.assertTrue(all(s["seed_unit"] is None for s in seeds))
        self.assertTrue(all(s["source_url"].startswith("https://lgseeds.com.ua/product/") for s in seeds))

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


class LimagrainSeedDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config.update(TESTING=True)
        self.ctx = self.app.app_context()
        self.ctx.push()
        manufacturer = Manufacturer.query.filter_by(name="TEST-LG-SEEDS").first()
        if manufacturer is None:
            manufacturer = Manufacturer(name="TEST-LG-SEEDS")
            db.session.add(manufacturer)
            db.session.flush()
        self.manufacturer_id = manufacturer.id
        self.hybrid = Seed(
            name="LG-TEST-500", crop="Кукурудза на зерно", kind="Гібрид",
            fao=290, maturity="середньоранній", manufacturer_id=manufacturer.id,
            technology="Тестова технологія", packaging=None,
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
        db.session.add_all([self.hybrid, self.variety, self.archived])
        db.session.commit()

    def tearDown(self):
        Seed.query.filter(Seed.manufacturer_id == self.manufacturer_id).delete(synchronize_session=False)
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
            self.assertIn("https://lgseeds.com.ua/product/kukurudza-na-zerno/lg31305/", page)
            self.assertIn("LG Seeds", page)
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

    def test_seeds_do_not_enter_chemical_products(self):
        self.assertEqual(
            0, Product.query.filter(Product.name.like("LG-TEST-%")).count()
        )
        self.assertEqual(
            3, Seed.query.filter_by(manufacturer_id=self.manufacturer_id).count()
        )


if __name__ == "__main__":
    unittest.main()
