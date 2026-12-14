"""Checks for reversible product Latin labels; never writes database."""
import json
import unittest
from collections import Counter
from pathlib import Path
from modules.reference.products.normalize_latin_names import validate, CYRILLIC
ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "modules/reference/products/latin_names_20261214.review.json"
MANIFEST = json.loads(FILE.read_text(encoding="utf-8"))

class LatinProductNamesTests(unittest.TestCase):
    def test_all_404_unique_mappings(self):
        self.assertEqual(MANIFEST["base_active_products"], 590)
        self.assertEqual(len(MANIFEST["rows"]), 404)
        self.assertEqual(validate(MANIFEST), [])

    def test_manufacturer_coverage(self):
        counts = Counter(r["manufacturer"] for r in MANIFEST["rows"])
        self.assertEqual(counts, {
            "ADAMA": 62, "Alfa Smart Agro": 108, "Bayer": 73,
            "Corteva": 50, "Ukravit": 111
        })

    def test_latin_names_and_collision_guard(self):
        by_maker = {}
        for r in MANIFEST["rows"]:
            self.assertIsNone(CYRILLIC.search(r["new_name"]))
            key = (r["manufacturer"], r["new_name"].casefold())
            self.assertNotIn(key, by_maker)
            by_maker[key] = r["old_name"]

    def test_original_brand_spellings(self):
        items = {(r["manufacturer"], r["old_name"]):r["new_name"]
                 for r in MANIFEST["rows"]}
        expected={
            ("Bayer","Раундап Макс"):"Roundup Max",
            ("Bayer","Луна Сенсейшн"):"Luna Sensation",
            ("Corteva","Белкар Флекс"):"Belkar Flex",
            ("ADAMA","БАМПЕР"):"Bumper",
            ("Corteva","Блу N"):"Blue N",
            ("Alfa Smart Agro","Альфа-Прометрин"):"Alfa-Prometryn",
            ("Ukravit","Голд Стар"):"Gold Star",
        }
        for key,desired in expected.items():
            self.assertEqual(items[key],desired)

    def test_audit_rollback_protection(self):
        text=(ROOT/"modules/reference/products/normalize_latin_names.py").read_text(encoding="utf-8")
        for literal in ("product_name_latin_audit","FOR UPDATE OF p",
                        "len(affected) != 476","p[\"id\"]","products SET name",
                        "Unexpected production baseline","with db.session.begin_nested()"):
            self.assertIn(literal,text)
