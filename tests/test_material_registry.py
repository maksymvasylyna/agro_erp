"""Regression tests for the internal, automatically current unified TMC registry.

Run in its own process against disposable SQLite. No PostgreSQL writes.
"""
import os
import unittest

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.pop("RENDER_DATABASE_URL", None)
os.environ["SECRET_KEY"] = "material-registry-test-only-2026"

from app import create_app
from extensions import db
from modules.materials.registry import (
    MATERIAL_SOURCES, list_materials, material_registry, resolve_material, resolve_materials,
)
from modules.reference.categories.models import Category
from modules.reference.manufacturers.models import Manufacturer
from modules.reference.products.models import Product
from modules.reference.seeds.models import Seed
from modules.reference.treatment_types.models import TreatmentType
from modules.reference.units.models import Unit


class MaterialRegistryTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.units = [Unit(name="л"), Unit(name="п.о."), Unit(name="кг")]
        self.manufacturer = Manufacturer(name="Тестовий виробник")
        self.category = Category(name="Фунгіциди")
        db.session.add_all([*self.units, self.manufacturer, self.category])
        db.session.flush()
        self.product = Product(
            name="ЗЗР Альфа 4014", category=self.category,
            manufacturer=self.manufacturer, unit=self.units[0], is_archived=False,
        )
        self.seed = Seed(
            name="LG 4014", manufacturer=self.manufacturer, crop="Соняшник",
            kind="Гібрид", packaging_unit=self.units[1], is_archived=False,
        )
        self.no_unit_seed = Seed(
            name="LG WITHOUT UNIT", manufacturer=self.manufacturer,
            crop="Кукурудза", kind="Гібрид", packaging="Мішок 25 кг",
            is_archived=False,
        )
        self.archived_product = Product(
            name="ARCHIVED PRODUCT", category=self.category,
            manufacturer=self.manufacturer, unit=self.units[0], is_archived=True,
        )
        self.archived_seed = Seed(
            name="ARCHIVED SEED", manufacturer=self.manufacturer,
            crop="Соняшник", kind="Гібрид", is_archived=True,
        )
        db.session.add_all([
            self.product, self.seed, self.no_unit_seed,
            self.archived_product, self.archived_seed,
        ])
        db.session.commit()
        self.treatment_types_before = TreatmentType.query.count()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_typed_keys_avoid_id_collisions_across_directories(self):
        self.assertEqual(MATERIAL_SOURCES, {"seed", "product", "fertilizer", "biostimulant"})
        self.assertEqual(self.product.id, self.seed.id)  # separate source IDs
        product = resolve_material(f"product:{self.product.id}")
        seed = resolve_material(f"seed:{self.seed.id}")
        self.assertEqual(product["name"], "ЗЗР Альфа 4014")
        self.assertEqual(product["source"], "product")
        self.assertEqual(product["category_name"], "Фунгіциди")
        self.assertEqual(product["unit_name"], "л")
        self.assertEqual(seed["name"], "LG 4014")
        self.assertEqual(seed["source"], "seed")
        self.assertIsNone(seed["category_name"])
        self.assertEqual(seed["unit_name"], "п.о.")
        self.assertEqual(seed["manufacturer_name"], "Тестовий виробник")
        self.assertNotEqual(product["material_key"], seed["material_key"])
        self.assertIsNone(resolve_material("unknown:1"))
        self.assertIsNone(resolve_material("seed:0"))
        self.assertIsNone(resolve_material("seed:1 OR 1=1"))
        self.assertIsNone(resolve_material("seed:-1"))

    def test_batch_resolution_preserves_typed_identity_and_archive_rules(self):
        product = f"product:{self.product.id}"
        seed = f"seed:{self.seed.id}"
        archived = f"seed:{self.archived_seed.id}"
        keys = [product, seed, archived, seed, None, {}, "seed:0", "seed:999999"]
        rows = resolve_materials(keys)
        self.assertEqual(set(rows), {product, seed})
        self.assertEqual(rows[product], resolve_material(product))
        self.assertEqual(rows[seed], resolve_material(seed))
        self.assertEqual(set(resolve_materials(keys, include_archived=True)),
                         {product, seed, archived})
        self.assertEqual(resolve_materials([]), {})

    def test_live_changes_are_visible_without_copy_or_reindex(self):
        key = f"seed:{self.seed.id}"
        original = resolve_material(key)
        self.assertEqual(original["unit_name"], "п.о.")
        self.seed.name = "LG 4014 UPDATED"
        self.seed.packaging_unit = self.units[2]
        db.session.commit()
        updated = resolve_material(key)
        self.assertEqual(updated["name"], "LG 4014 UPDATED")
        self.assertEqual(updated["unit_name"], "кг")
        self.assertEqual(updated["unit_id"], self.units[2].id)
        self.assertEqual(updated["material_key"], original["material_key"])

        # Editing a canonical Unit also appears immediately in both sources.
        self.units[2].name = "кілограми"
        db.session.commit()
        self.assertEqual(resolve_material(key)["unit_name"], "кілограми")

        # Archive/restore is visible instantly and does not change key.
        self.seed.is_archived = True
        db.session.commit()
        self.assertIsNone(resolve_material(key))
        self.assertTrue(resolve_material(key, include_archived=True)["is_archived"])
        self.seed.is_archived = False
        db.session.commit()
        self.assertEqual(resolve_material(key)["material_key"], key)

        self.product.name = "ЗЗР Бета 999"
        self.product.unit = self.units[2]
        db.session.commit()
        self.assertEqual(resolve_material(f"product:{self.product.id}")["name"],
                         "ЗЗР Бета 999")
        self.assertEqual(resolve_material(f"product:{self.product.id}")["unit_name"],
                         "кілограми")

        db.session.delete(self.seed)
        db.session.commit()
        self.assertIsNone(resolve_material(key, include_archived=True))

    def test_missing_seed_unit_is_not_guessed_from_legacy_packaging(self):
        row = resolve_material(f"seed:{self.no_unit_seed.id}")
        self.assertEqual(row["name"], "LG WITHOUT UNIT")
        self.assertIsNone(row["unit_id"])
        self.assertIsNone(row["unit_name"])
        self.assertEqual(self.no_unit_seed.packaging, "Мішок 25 кг")

    def test_pagination_and_archives_are_bounded(self):
        active = list_materials(limit=50)
        self.assertEqual(3, len(active))
        self.assertEqual(2, len(list_materials(source="seed")))
        self.assertEqual(1, len(list_materials(source="product")))
        self.assertEqual(5, len(list_materials(include_archived=True)))
        self.assertEqual(2, len(list_materials(limit=2)))
        self.assertEqual(1, len(list_materials(limit=2, offset=2)))
        self.assertEqual(
            [row["material_key"] for row in active],
            [row["material_key"] for row in list_materials(limit=2)] +
            [row["material_key"] for row in list_materials(limit=2, offset=2)]
        )
        self.assertIsNone(resolve_material(f"seed:{self.archived_seed.id}"))
        self.assertIsNotNone(resolve_material(
            f"seed:{self.archived_seed.id}", include_archived=True
        ))
        for args in ({"limit": 0}, {"limit": 101}, {"offset": -1},
                     {"source": "not_a_source"}, {"limit": True}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                list_materials(**args)

    def test_registry_is_read_only_and_treatment_types_unchanged(self):
        # Calling the registry never migrates sources, creates source rows or
        # touches the user's existing "Види обробітку" directory.
        _ = material_registry()
        _ = list_materials()
        self.assertEqual(TreatmentType.query.count(), self.treatment_types_before)


if __name__ == "__main__":
    unittest.main()
