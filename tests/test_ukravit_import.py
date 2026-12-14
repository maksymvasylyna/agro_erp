"""Offline source-manifest tests; never touch the production database."""
import json
import unittest
from pathlib import Path

from modules.reference.products.import_ukravit import validate

SOURCE = Path(__file__).resolve().parents[1] / "modules/reference/products/ukravit_catalog_2026.review.json"


class UkravitManifestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = json.loads(SOURCE.read_text(encoding="utf-8"))
        cls.rows = cls.payload["products"]

    def test_product_and_package_cardinality(self):
        self.assertEqual(len(self.rows), 155)
        self.assertEqual(len({r["name"].casefold() for r in self.rows}), 111)

    def test_manifest_structural_validation(self):
        self.assertEqual(validate(self.payload), [])

    def test_astard_correction_and_no_duplicate_variants(self):
        names = [r["name"] for r in self.rows]
        self.assertIn("Астард", names)
        self.assertNotIn("Асгард", names)
        keys = [(r["name"].casefold(), r["manufacturer"].casefold(), r["category"].casefold(), r["container"].casefold()) for r in self.rows]
        self.assertEqual(len(set(keys)), len(keys))

    def test_non_quantified_blends_remain_explicit(self):
        unknown = [r for r in self.rows if "концентрацію не наведено" in r["composition"] or "кількісний склад у каталозі не вказаний" in r["composition"]]
        self.assertEqual(len(unknown), 8)

    def test_source_marker_and_explicit_deployment_gate(self):
        self.assertEqual(self.payload["quality"], "SOURCE_CATALOG_VERIFIED_PENDING_IMPORT_TEST")
        from modules.reference.products.import_ukravit import AUDITED, GATE
        self.assertEqual(self.payload["quality"], AUDITED)
        self.assertEqual(GATE, "UKRAVIT_2026_SOURCE_AUDITED")


if __name__ == "__main__":
    unittest.main()
