"""Offline validation of Corteva official-card-verified subset, no DB writes."""
import json
import unittest
from pathlib import Path
from modules.reference.products.import_corteva import validate, AUDITED
ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "modules/reference/products/corteva_catalog_2026.review.json"

class CortevaCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = json.loads(SOURCE.read_text(encoding="utf-8"))
        cls.rows = cls.payload["products"]

    def test_cardinality(self):
        self.assertEqual(self.payload["quality"], AUDITED)
        self.assertEqual(len(self.rows), 58)
        self.assertEqual(len({r["name"].casefold() for r in self.rows}), 50)
        self.assertEqual(sum(len(r["composition"].split(";")) for r in self.rows), 104)

    def test_source_validation(self):
        self.assertEqual(validate(self.payload), [])

    def test_no_unverified_brands(self):
        names = {r["name"] for r in self.rows}
        for name in ("Карібу","Вареон"):
            self.assertNotIn(name, names)

    def test_packaging_and_special_ingredients(self):
        def pack(name):
            return {r["container"] for r in self.rows if r["name"] == name}
        self.assertEqual(pack("Тітус"), {"0,05 кг", "0,5 кг"})
        self.assertEqual(pack("Радіант"), {"0,5 л", "5 л"})
        self.assertEqual(pack("Блу N"), {"1 кг", "3 кг"})
        by={r["name"]:r for r in self.rows}
        self.assertIn("30000000 КУО/г",by["Блу N"]["composition"])
        self.assertIn("90 %",by["Віволт"]["composition"])
        self.assertNotIn("Bioactive",by["Косайд 2000"]["composition"])

    def test_2026_seed_treatment_product_details(self):
        def pack(name):
            return {r["container"] for r in self.rows if r["name"] == name}
        self.assertEqual(pack("Лумівія"), {"10 л", "200 л"})
        self.assertEqual(pack("Лумішур"), {"113,56 л"})
        self.assertEqual(pack("Лумітрео"), {"4,7 л"})
        self.assertEqual(pack("Луміпоса"), {"10 л", "200 л"})
        self.assertEqual(pack("Тібарі"), {"5 л"})
        self.assertEqual(pack("Лумісена"), {"10 л", "200 л"})

    def test_explicit_environment_gate_is_consistent(self):
        s=(ROOT/"modules/reference/products/import_corteva.py").read_text(encoding="utf-8")
        self.assertIn('os.getenv("CORTEVA_IMPORT_APPROVED")',s)
        self.assertNotIn('os.getenv("Corteva_IMPORT_APPROVED")',s)

    def test_existing_532_protected(self):
        s=(ROOT/"modules/reference/products/import_corteva.py").read_text(encoding="utf-8")
        for check in ("syngenta_before != 108","ukravit_before != 155","bayer_before != 75","alfa_before != 114","adama_before != 80","!= 532"):
            self.assertIn(check,s)
