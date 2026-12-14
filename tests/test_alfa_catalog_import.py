"""Offline Alfa Smart Agro 2026 source integrity and safe-import gates."""
import json
import unittest
from pathlib import Path
from modules.reference.products.import_alfa import validate, AUDITED

SOURCE = Path(__file__).resolve().parents[1] / "modules/reference/products/alfa_catalog_2026.review.json"


class AlfaCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = json.loads(SOURCE.read_text(encoding="utf-8"))
        cls.rows = cls.payload["products"]

    def test_source_cardinality(self):
        self.assertEqual(len(self.rows), 114)
        self.assertEqual(len({p["name"].casefold() for p in self.rows}), 114)
        self.assertEqual(self.payload["quality"], AUDITED)

    def test_complete_unique_packaging_and_numeric_composition(self):
        self.assertEqual(validate(self.payload), [])

    def test_manufacturer_name_corrections(self):
        d = {p["name"]: p for p in self.rows}
        for name in ("Альфа-Маїс", "Альфалип", "Альфалип Екстра", "Віапес", "Альфа-Мідь"):
            self.assertIn(name, d)
        for wrong in ("Альфа-Майс", "Альфалайн", "Віарес"):
            self.assertNotIn(wrong, d)
        self.assertEqual(d["Командор Екстра"]["composition"], "імідаклоприд 600 г/л")
        self.assertIn("протіоконазол 340 г/л", d["Баррет"]["composition"].lower())

    def test_special_forms_and_nutrients(self):
        d = {p["name"]: p for p in self.rows}
        self.assertEqual(d["Джин"]["unit"], "кг")
        self.assertEqual(d["Номайс"]["container"], "1 л")
        self.assertIn("концентрацію не наведено", d["Цивік"]["composition"])
        self.assertEqual(len([p for p in self.rows if p["category"] == "Мікродобрива"]), 12)
        self.assertIn("B 11 %", d["Найс Бор"]["composition"])
        self.assertIn("антидот", d["Лівендор"]["composition"])

    def test_keep_previous_catalogs_intact(self):
        source = (Path(__file__).resolve().parents[1] / "modules/reference/products/import_alfa.py").read_text(encoding="utf-8")
        self.assertIn("syngenta_before != 108", source)
        self.assertIn("ukravit_before != 155", source)
        self.assertIn("bayer_before != 75", source)


if __name__ == "__main__":
    unittest.main()
