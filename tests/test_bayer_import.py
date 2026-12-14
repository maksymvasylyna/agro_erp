"""Bayer 2026 manifest regression tests (offline; no production writes)."""
import json
import unittest
from pathlib import Path
from modules.reference.products.import_bayer import validate, AUDITED

SOURCE = Path(__file__).resolve().parents[1] / "modules/reference/products/bayer_catalog_2026.review.json"


class BayerCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = json.loads(SOURCE.read_text(encoding="utf-8"))
        cls.rows = cls.payload["products"]

    def test_cardinality_and_quality_marker(self):
        self.assertEqual(len(self.rows), 75)
        self.assertEqual(len({r["name"].casefold() for r in self.rows}), 73)
        self.assertEqual(self.payload["quality"], AUDITED)

    def test_no_duplicates_or_malformed_units_and_chemistry(self):
        self.assertEqual(validate(self.payload), [])

    def test_keep_bayer_document_corrections(self):
        index = {r["name"]: r for r in self.rows}
        self.assertEqual(index["Децис 100"]["composition"], "Дельтаметрин 100 г/л")
        self.assertIn("трифлоксістробін 250 г/л", index["Луна Сенсейшн"]["composition"].lower())
        self.assertNotIn("720 г/кг", index["Раундап Пауер"]["composition"])
        self.assertIn("792 г/кг", index["Раундап Пауер"]["composition"])

    def test_bio_and_undeclared_adjuvant(self):
        index = {r["name"]: r for r in self.rows}
        self.assertEqual(index["Серенада ACO"]["category"], "Біофунгіциди")
        self.assertEqual(index["Серенада ACO"]["group"], "Біологічні продукти")
        self.assertIn("1000000000 КУО/мл", index["Серенада ACO"]["composition"])
        self.assertIn("концентрація не підтверджена", index["БіоПауер"]["composition"])


if __name__ == "__main__":
    unittest.main()
