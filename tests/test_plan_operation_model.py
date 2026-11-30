"""Phase-3 grouped-operations tests: disposable SQLite only, never production.

Import the staged ORM models BEFORE create_app(); production intentionally
does not import them before app startup until a reviewed migration exists.
"""
import os
import unittest
from decimal import Decimal

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.pop("RENDER_DATABASE_URL", None)
os.environ["SECRET_KEY"] = "plan-operation-model-test-only"

from sqlalchemy.exc import IntegrityError

from modules.plans.operation_models import PlanMaterial, PlanOperation
from modules.plans.operation_service import (
    OperationValidationError, append_operation, reorder_operations,
)
from app import create_app
from extensions import db
from modules.plans.models import Plan, Treatment
from modules.reference.clusters.models import Cluster
from modules.reference.companies.models import Company
from modules.reference.cultures.models import Culture
from modules.reference.fields.field_models import Field
from modules.reference.fields.season_models import FieldPlanting, FieldSeason, Season
from modules.reference.manufacturers.models import Manufacturer
from modules.reference.products.models import Product
from modules.reference.seeds.models import Seed
from modules.reference.treatment_types.models import TreatmentType
from modules.reference.units.models import Unit


class GroupedPlanOperationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.client = self.app.test_client()
        self.cluster = Cluster(name="Кластер Тест")
        self.company = Company(name="Підприємство Тест", cluster=self.cluster)
        self.culture = Culture(name="Соняшник")
        self.field = Field(
            name="TEST-2027-101", cluster=self.cluster, company=self.company,
            culture=self.culture, area=999, is_active=True,
        )
        self.liter = Unit(name="л")
        self.pack = Unit(name="п.о.")
        self.manufacturer = Manufacturer(name="TEST-MANUFACTURER")
        self.veg = TreatmentType(name="Внесення по вегетації")
        self.sow = TreatmentType(name="Посів")
        self.product = Product(
            name="TEST-FUNGICIDE-1", manufacturer=self.manufacturer,
            unit=self.liter, is_archived=False
        )
        self.seed = Seed(
            name="TEST-SEED-1", crop="Соняшник", kind="Гібрид",
            manufacturer=self.manufacturer, packaging_unit=self.pack,
            is_archived=False,
        )
        self.no_unit_seed = Seed(
            name="TEST-SEED-NO-UNIT", crop="Соняшник", kind="Гібрид",
            manufacturer=self.manufacturer, packaging="Мішок",
            is_archived=False,
        )
        self.archived = Product(
            name="TEST-ARCHIVED", manufacturer=self.manufacturer,
            unit=self.liter, is_archived=True
        )
        db.session.add_all([
            self.cluster, self.company, self.culture, self.field,
            self.liter, self.pack, self.manufacturer, self.veg, self.sow,
            self.product, self.seed, self.no_unit_seed, self.archived,
        ])
        db.session.flush()
        self.season = Season.query.filter_by(year=2027).one()
        self.season_record = FieldSeason(
            field_id=self.field.id, season_id=self.season.id,
            company_id=self.company.id, cluster_id=self.cluster.id,
            area=Decimal("100.00")
        )
        db.session.add(self.season_record)
        db.session.flush()
        db.session.add(FieldPlanting(
            field_season_id=self.season_record.id,
            culture_id=self.culture.id,
            area=Decimal("100.00"),
        ))
        self.plan = Plan(field_id=self.field.id, season_id=self.season.id)
        db.session.add(self.plan)
        db.session.commit()
        self.ids = {
            "plan": self.plan.id, "product": self.product.id,
            "seed": self.seed.id, "no_unit": self.no_unit_seed.id,
            "archived": self.archived.id,
            "veg": self.veg.id, "sow": self.sow.id,
        }

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def append(self, treatment_type=None, items=None):
        return append_operation(
            plan_id=self.ids["plan"],
            treatment_type_id=treatment_type or self.ids["veg"],
            items=items
        )

    def test_repeated_treatment_type_is_an_ordered_operation_not_a_new_directory_entry(self):
        count_before = TreatmentType.query.count()
        first = self.append(items=[
            {"material_key": f"product:{self.ids['product']}", "rate": "0.6"},
            {"material_key": f"seed:{self.ids['seed']}", "rate": "1.000000"},
        ])
        second = self.append(items=[
            {"material_key": f"product:{self.ids['product']}", "rate": "0.15"}
        ])
        third = self.append(treatment_type=self.ids["sow"], items=[])
        db.session.commit()
        db.session.expire_all()

        self.assertEqual(TreatmentType.query.count(), count_before)
        ordered = PlanOperation.query.filter_by(plan_id=self.plan.id).order_by(
            PlanOperation.position
        ).all()
        self.assertEqual([(x.position, x.treatment_type.name) for x in ordered],
                         [(1, "Внесення по вегетації"),
                          (2, "Внесення по вегетації"),
                          (3, "Посів")])
        self.assertEqual([len(x.materials) for x in ordered], [2, 1, 0])
        self.assertEqual(first.materials[0].material_key,
                         f"product:{self.ids['product']}")
        self.assertEqual(first.materials[1].material_key,
                         f"seed:{self.ids['seed']}")
        self.assertEqual([x.position for x in first.materials], [1, 2])
        self.assertEqual(first.materials[0].rate, Decimal("0.600000"))
        self.assertEqual(first.materials[0].quantity, Decimal("60.000"))
        self.assertEqual(first.materials[1].quantity, Decimal("100.000"))
        self.assertEqual(second.materials[0].quantity, Decimal("15.000"))
        self.assertEqual(Plan.query.get(self.ids["plan"]).treatments, [])
        self.assertEqual(Plan.query.get(self.ids["plan"]).operations[0].id,
                         first.id)
        self.assertEqual(third.materials, [])

    def test_area_and_units_come_only_from_season_and_source_not_browser(self):
        row = self.append(items=[
            {"material_key": f"product:{self.ids['product']}", "rate": "0.75",
             "unit_id": self.pack.id, "quantity": 999999, "name": "FORGED"}
        ])
        db.session.commit()
        material = row.materials[0]
        self.assertEqual(material.unit_id, self.liter.id)
        self.assertEqual(material.unit_name_snapshot, "л")
        self.assertEqual(material.material_name_snapshot, "TEST-FUNGICIDE-1")
        self.assertEqual(material.quantity, Decimal("75.000"))
        self.field.area = 44  # legacy snapshot MUST NOT affect the next line
        db.session.commit()
        another = self.append(items=[
            {"material_key": f"seed:{self.ids['seed']}", "rate": "1"}
        ])
        db.session.commit()
        self.assertEqual(another.materials[0].quantity, Decimal("100.000"))
        self.pack.name = "посівна одиниця"
        self.seed.name = "NEW-SEED-NAME"
        db.session.commit()
        self.assertEqual(another.materials[0].unit_name_snapshot, "п.о.")
        self.assertEqual(another.materials[0].material_name_snapshot,
                         "TEST-SEED-1")

    def test_no_unit_archived_invalid_rates_and_unknown_keys_rejected(self):
        invalid = [
            {"material_key": f"seed:{self.ids['no_unit']}", "rate": 1},
            {"material_key": f"product:{self.ids['archived']}", "rate": 1},
            {"material_key": "seed:9999999", "rate": 1},
            {"material_key": f"product:{self.ids['product']}", "rate": 0},
            {"material_key": f"product:{self.ids['product']}", "rate": -1},
            {"material_key": f"product:{self.ids['product']}", "rate": "NaN"},
            {"material_key": f"product:{self.ids['product']}", "rate": "1.1234567"},
            {"material_key": f"product:{self.ids['product']}", "rate": "1000001"},
            {"material_key": f"product:{self.ids['product']}", "rate": None},
        ]
        for item in invalid:
            with self.subTest(item=item):
                with self.assertRaises(OperationValidationError):
                    self.append(items=[item])
                self.assertEqual(PlanOperation.query.count(), 0)
        with self.assertRaises(OperationValidationError):
            self.append(items=[invalid[0], invalid[2]])
        with self.assertRaises(OperationValidationError):
            self.append(items=[{"material_key": "product:1"}])
        with self.assertRaises(OperationValidationError):
            self.append(items=201 * [{"material_key": f"product:{self.ids['product']}",
                                      "rate": 1}])
        with self.assertRaises(OperationValidationError):
            self.append(treatment_type=999999, items=[])
        self.assertEqual(PlanOperation.query.count(), 0)

    def test_approved_closed_and_legacy_plans_do_not_mix(self):
        self.plan.is_approved = True
        db.session.commit()
        with self.assertRaises(OperationValidationError):
            self.append(items=[])
        self.plan.is_approved = False
        self.season.is_closed = True
        db.session.commit()
        with self.assertRaises(OperationValidationError):
            self.append(items=[])
        self.season.is_closed = False
        db.session.add(Treatment(
            plan_id=self.plan.id, treatment_type_id=self.veg.id,
            product_id=self.product.id, rate=1.0, unit="л", quantity=100.0
        ))
        db.session.commit()
        with self.assertRaises(OperationValidationError):
            self.append(items=[])
        self.assertEqual(Treatment.query.count(), 1)
        self.assertEqual(PlanOperation.query.count(), 0)

    def test_reorder_is_unique_and_rejects_missing_duplicate_or_foreign_ids(self):
        first = self.append(items=[])
        second = self.append(items=[])
        third = self.append(treatment_type=self.ids["sow"], items=[])
        db.session.commit()
        order = [third.id, first.id, second.id]
        result = reorder_operations(plan_id=self.plan.id,
                                    ordered_operation_ids=order)
        db.session.commit()
        self.assertEqual([op.id for op in result], order)
        self.assertEqual([op.id for op in
                          PlanOperation.query.filter_by(plan_id=self.plan.id)
                          .order_by(PlanOperation.position).all()], order)
        self.assertEqual([op.position for op in result], [1, 2, 3])
        for bad in ([first.id, third.id], [first.id, first.id, second.id],
                    [first.id, second.id, 999999]):
            with self.assertRaises(OperationValidationError):
                reorder_operations(plan_id=self.plan.id,
                                   ordered_operation_ids=bad)
        self.assertEqual(PlanOperation.query.count(), 3)

    def test_database_checks_ensure_exactly_one_material_source(self):
        op = self.append(items=[])
        db.session.commit()
        for source in ({}, {"seed_id": self.seed.id, "product_id": self.product.id}):
            with self.subTest(source=source):
                db.session.add(PlanMaterial(
                    operation_id=op.id, position=1,
                    unit_id=self.pack.id, rate=Decimal("1"),
                    quantity=Decimal("100"), material_name_snapshot="T",
                    unit_name_snapshot="п.о.", **source
                ))
                with self.assertRaises(IntegrityError):
                    db.session.commit()
                db.session.rollback()
                self.assertEqual(PlanMaterial.query.count(), 0)

        db.session.add(PlanOperation(
            plan_id=self.plan.id, position=1,
            treatment_type_id=self.veg.id
        ))
        with self.assertRaises(IntegrityError):
            db.session.commit()
        db.session.rollback()
        self.assertEqual(PlanOperation.query.count(), 1)

    def test_plan_delete_cascades_new_grouped_operations_only(self):
        self.append(items=[
            {"material_key": f"seed:{self.seed.id}", "rate": "1"}
        ])
        db.session.commit()
        db.session.delete(self.plan)
        db.session.commit()
        self.assertEqual(PlanOperation.query.count(), 0)
        self.assertEqual(PlanMaterial.query.count(), 0)
        self.assertIsNotNone(db.session.get(Seed, self.seed.id))
        self.assertIsNotNone(db.session.get(Product, self.product.id))

    def test_old_plan_editor_still_works_independently(self):
        self.client.get(
            "/fields/select-season",
            query_string={"year": 2027, "next": "/new_plans/"},
        )
        response = self.client.get("/new_plans/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/plans/ready/").status_code, 200)
        self.assertEqual(self.client.get("/materials/picker").status_code, 200)
        self.assertEqual(PlanOperation.query.count(), 0)
        self.assertEqual(Treatment.query.count(), 0)


if __name__ == "__main__":
    unittest.main()
