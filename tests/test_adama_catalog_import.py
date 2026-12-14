"""Offline integrity checks for the ADAMA 2026 prepared catalog."""
import json
import unittest
from pathlib import Path
from modules.reference.products.import_adama import validate, AUDITED
PATH = Path(__file__).resolve().parents[1] / "modules/reference/products/adama_catalog_2026.review.json"

class Adama2026CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = json.loads(PATH.read_text(encoding="utf-8"))
        cls.products = cls.payload["products"]

    def test_cardinality_and_review_marker(self):
        self.assertEqual(self.payload["quality"], AUDITED)
        self.assertEqual(len(self.products), 80)
        self.assertEqual(len({p["name"].casefold() for p in self.products}), 62)

    def test_form_pack_and_numeric_ingredient_validation(self):
        self.assertEqual(validate(self.payload), [])
        self.assertEqual(sum(len(p["composition"].split(";")) for p in self.products), 136)

    def test_separate_packaging(self):
        def packs(name):
            return {p["container"] for p in self.products if p["name"] == name}
        self.assertEqual(packs("БАМПЕР"), {"1 л", "5 л"})
        self.assertEqual(packs("СКУДЕРО БОРОН"), {"10 л", "1000 л"})
        self.assertEqual(packs("СКУДЕРО CaB"), {"10 л", "1000 л"})

    def test_category_special_cases(self):
        lookup = {p["name"]: p for p in self.products}
        self.assertEqual(lookup["СФЕРІКО"]["category"], "Протравники")
        self.assertEqual(lookup["ЕКО ОЙЛ СПРЕЙ"]["category"], "Прилипачі")
        self.assertEqual(lookup["ЕКСПЕРТ ГРОУ"]["group"], "Стимулятори росту")
        self.assertEqual(lookup["СКУДЕРО Zn+"]["group"], "Добрива")
        self.assertIn("Ca 137.5 г/л; B 24.8 г/л",lookup["СКУДЕРО CaB"]["composition"])
        self.assertNotIn("CaO 184.2",lookup["СКУДЕРО CaB"]["composition"])

    def test_existing_452_baseline(self):
        import_source=(Path(__file__).resolve().parents[1]/"modules/reference/products/import_adama.py").read_text(encoding="utf-8")
        for guard in ("syngenta_before != 108","ukravit_before != 155","bayer_before != 75","alfa_before != 114","!= 452"):
            self.assertIn(guard,import_source)
