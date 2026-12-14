"""Ukravit Latin trade name revision: audited, isolated, no database writes."""
import json
import unittest
from pathlib import Path
from modules.reference.products.normalize_ukravit_latin_review import validate
ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/"modules/reference/products/ukravit_latin_corrections_20261214.review.json"

class UkravitLatinReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=json.loads(SOURCE.read_text(encoding="utf-8"))
        cls.corrections=cls.data["corrections"]
    def test_quality_and_cardinality(self):
        self.assertEqual(validate(self.data),[])
        self.assertEqual(len(self.corrections),22)
        self.assertEqual(sum(r["confidence"]=="reviewed" for r in self.corrections),19)
        self.assertEqual(sum(r["confidence"]=="provisional" for r in self.corrections),3)
    def test_canonical_corrections(self):
        m={x["original_uk"]:x for x in self.corrections}
        for uk,value in {
            "Гарт":"Gart","Генезис":"Genesis","Варяг":"Varyag",
            "Гліфовіт":"Gliphovit","Флагман":"Flagman",
            "Квін Стар Макс":"Quin Star Max","Антигусінь":"Antigusin",
            "Клайнер":"Kleiner","Голдікс":"Goldix",
            "Ультрасил Дуо":"Ultrasil Duo"
        }.items(): self.assertEqual(m[uk]["new_name"],value)
    def test_no_provisional_production_changes(self):
        s=(ROOT/"modules/reference/products/normalize_ukravit_latin_review.py").read_text(encoding="utf-8")
        self.assertIn('if x["confidence"]=="reviewed"',s)
        self.assertIn("len(changes)!=27",s)
        self.assertIn("product_name_latin_audit",s)
        self.assertIn("ukravit_latin_spelling_audit",s)
        self.assertIn("FOR UPDATE OF p",s)
        self.assertIn("UPDATE products SET name=:new WHERE id=:id",s)

if __name__=="__main__": unittest.main()
