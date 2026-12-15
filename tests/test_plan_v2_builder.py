"""Phase-4 isolated V2 plan builder integration tests, never production.

The staged operation models are imported before create_app so the temporary
SQLite engine includes them; normal production wsgi.py does NOT import them.
"""
import json
import os
import re
import unittest
from decimal import Decimal

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
os.environ.pop("RENDER_DATABASE_URL", None)
os.environ["SECRET_KEY"] = "staged-v2-builder-test-only"

from modules.plans.operation_models import PlanMaterial, PlanOperation  # noqa: E402
from app import create_app
from extensions import db
from modules.plans.models import Plan, Treatment
from modules.plans.v2_builder.routes import v2_bp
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
from scripts.seed_v2_preview import seed_demo


class V2BuilderTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config.update(
            TESTING=True, AGROERP_V2_PREVIEW=True, WTF_CSRF_ENABLED=False
        )
        self.app.register_blueprint(v2_bp)
        self.ctx = self.app.app_context()
        self.ctx.push()
        cluster = Cluster(name="TEST V2 кластер")
        company = Company(name="TEST V2 господарство", cluster=cluster)
        sunflower = Culture(name="Соняшник тест")
        wheat = Culture(name="Пшениця тест")
        field = Field(
            name="TEST-V2-101", cluster=cluster, company=company,
            culture=wheat, area=999.0, is_active=True,
        )
        legacy_field = Field(
            name="TEST-V2-102", cluster=cluster, company=company,
            culture=wheat, area=999.0, is_active=True,
        )
        unit_l = Unit(name="л")
        unit_pack = Unit(name="п.о.")
        producer = Manufacturer(name="TEST-V2 виробник")
        sow = TreatmentType(name="Посів")
        spray = TreatmentType(name="Внесення по вегетації")
        harvest = TreatmentType(name="Пряме комбайнування")
        seed = Seed(
            name="TEST-SEED-4014", crop="Соняшник тест", kind="Гібрид",
            manufacturer=producer, packaging_unit=unit_pack,
            is_archived=False
        )
        no_unit_seed = Seed(
            name="TEST-NO-UNIT", crop="Соняшник тест", kind="Гібрид",
            manufacturer=producer, is_archived=False
        )
        fungicide = Product(
            name="TEST-FUNGICIDE", manufacturer=producer,
            unit=unit_l, is_archived=False
        )
        archived = Product(
            name="TEST-ARCHIVED", manufacturer=producer,
            unit=unit_l, is_archived=True
        )
        db.session.add_all([
            cluster, company, sunflower, wheat, field, legacy_field, unit_l,
            unit_pack, producer, sow, spray, harvest, seed, no_unit_seed,
            fungicide, archived,
        ])
        db.session.flush()
        season = Season.query.filter_by(year=2027).one()
        for f, area in [(field, Decimal("82.50")), (legacy_field, Decimal("50.00"))]:
            fs = FieldSeason(
                field_id=f.id, season_id=season.id,
                company_id=company.id, cluster_id=cluster.id, area=area
            )
            db.session.add(fs)
            db.session.flush()
            db.session.add(FieldPlanting(
                field_season_id=fs.id, culture_id=sunflower.id, area=area
            ))
        db.session.commit()
        self.ids = {
            "field": field.id, "legacy_field": legacy_field.id,
            "season": season.id, "seed": seed.id, "no_unit_seed": no_unit_seed.id,
            "product": fungicide.id, "archived": archived.id, "spray": spray.id,
            "sow": sow.id, "harvest": harvest.id,
        }
        self.client = self.app.test_client()
        self.client.get("/fields/select-season", query_string={
            "year": 2027, "next": "/v2/plans/"
        })

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def endpoint(self, field_id=None):
        return f"/v2/plans/field/{field_id or self.ids['field']}"

    def payload(self, *operations):
        return list(operations)

    def operation(self, treatment, *materials):
        return {"treatment_type_id": treatment, "materials": list(materials)}

    def material(self, source, source_id, rate):
        return {"material_key": f"{source}:{source_id}", "rate": str(rate)}

    def valid(self):
        return self.payload(
            self.operation(
                self.ids["sow"],
                self.material("seed", self.ids["seed"], "1"),
                self.material("product", self.ids["product"], "0.6"),
            ),
            self.operation(self.ids["harvest"]),
        )

    def save(self, operations, field_id=None, season_id=None, **extra):
        return self.client.post(self.endpoint(field_id), data={
            "season_id": str(season_id or self.ids["season"]),
            "payload": json.dumps(operations, ensure_ascii=False),
            **extra,
        })

    def test_constructor_has_only_standard_back_and_home_navigation(self):
        from flask import url_for
        with self.app.test_request_context():
            back = url_for("plans.hub")
            home = url_for("index")
            single = url_for("v2_builder.select_fields", mode="single")
            bulk = url_for("v2_builder.select_fields", mode="bulk")
        page = self.client.get("/v2/plans/")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        nav = re.search(r'<nav class="erp-page-nav[^>]*>(.*?)</nav>', html, re.S)
        self.assertIsNotNone(nav)
        self.assertEqual(re.findall(r'href="([^"]+)"', nav.group(1)), [back, home])
        self.assertIn("← Назад", nav.group(1))
        self.assertIn("До головного меню", nav.group(1))
        self.assertIn(f'href="{single}"', html)
        self.assertIn(f'href="{bulk}"', html)
        for path in ("/v2/plans/ready", "/v2/plans/approved", "/v2/plans/summary"):
            self.assertNotIn(f'href="{path}"', html)

    def test_constructor_clusters_are_collapsed_ordered_and_season_specific(self):
        from html.parser import HTMLParser
        record = FieldSeason.query.filter_by(field_id=self.ids["legacy_field"],
                                             season_id=self.ids["season"]).one()
        # New ID, but name sorts before the existing TEST V2 cluster.
        cluster = Cluster(name="AAA TEST кластер")
        company = Company(name="AAA TEST господарство", cluster=cluster)
        db.session.add_all([cluster, company])
        db.session.flush()
        record.cluster_id = cluster.id
        record.company_id = company.id
        db.session.commit()

        class Groups(HTMLParser):
            def __init__(self):
                super().__init__()
                self.stack = []
                self.clusters = []
                self.companies = []
                self.rows = []
            def handle_starttag(self, tag, attrs):
                a = dict(attrs)
                if tag == "details":
                    self.stack.append(a)
                    if "data-cluster-group" in a:
                        self.clusters.append(a)
                    elif "data-company-group" in a:
                        self.companies.append((self.stack[-2], a))
                if tag == "tr" and "data-select-row" in a:
                    self.rows.append((self.stack[-2]["data-cluster"], a["data-cluster"]))
            def handle_endtag(self, tag):
                if tag == "details":
                    self.stack.pop()

        for mode in ("single", "bulk"):
            html = self.client.get(f"/v2/plans/select/{mode}").get_data(as_text=True)
            parsed = Groups()
            parsed.feed(html)
            self.assertEqual(len(parsed.clusters), 2)
            self.assertEqual(parsed.clusters[0]["data-cluster"], str(cluster.id))
            self.assertEqual(len(parsed.companies), 2)
            self.assertTrue(all("open" not in a for a in parsed.clusters))
            self.assertTrue(all("open" not in a for _, a in parsed.companies))
            self.assertTrue(all(parent == child for parent, child in parsed.rows))
            self.assertEqual(len(parsed.rows), 2)
            self.assertEqual(html.count("data-cluster-count"), 2)
            self.assertEqual(html.count("1 полів · 1 підпр."), 2)
            self.assertLess(html.index("AAA TEST кластер"), html.index("TEST V2 кластер"))
        self.assertEqual(self.save(self.valid()).status_code, 302)
        for mode in ("single", "bulk"):
            html = self.client.get(f"/v2/plans/select/{mode}").get_data(as_text=True)
            self.assertNotIn("TEST-V2-101", html)
            self.assertEqual(html.count("data-cluster-group"), 1)

    def test_single_and_bulk_selection_group_fields_with_standard_navigation(self):
        page = self.client.get("/v2/plans/select/single")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        groups = re.findall(r'<details[^>]*data-company-group[^>]*>', html)
        self.assertEqual(len(groups), 1)
        self.assertNotIn(" open", groups[0])
        self.assertIn("TEST V2 господарство", html)
        self.assertIn("2 полів", html)
        self.assertEqual(html.count("data-select-row"), 2)
        nav = re.search(r'<nav class="erp-page-nav[^>]*>(.*?)</nav>', html, re.S)
        self.assertIsNotNone(nav)
        self.assertEqual(re.findall(r'href="([^"]+)"', nav.group(1)), ["/v2/plans/", "/"])
        self.assertNotIn('href="/v2/plans/summary"', html)
        for key in ("cluster", "company", "culture"):
            self.assertIn(f'id="v2-filter-{key}"', html)
        for field in (self.ids["field"], self.ids["legacy_field"]):
            self.assertIn(f'href="/v2/plans/field/{field}"', html)
        bulk = self.client.get("/v2/plans/select/bulk").get_data(as_text=True)
        bulk_groups = re.findall(r'<details[^>]*data-company-group[^>]*>', bulk)
        self.assertEqual(len(bulk_groups), 1)
        self.assertNotIn(" open", bulk_groups[0])
        self.assertIn("TEST V2 господарство", bulk)
        self.assertIn("2 полів", bulk)
        self.assertEqual(bulk.count('name="field_ids"'), 2)
        bulk_nav = re.search(r'<nav class="erp-page-nav[^>]*>(.*?)</nav>', bulk, re.S)
        self.assertIsNotNone(bulk_nav)
        self.assertEqual(re.findall(r'href="([^"]+)"', bulk_nav.group(1)), ["/v2/plans/", "/"])
        self.assertNotIn('href="/v2/plans/summary"', bulk)
        for key in ("cluster", "company", "culture"):
            self.assertIn(f'id="v2-filter-{key}"', bulk)
        self.assertIn('id="v2-select-all"', bulk)
        self.assertIn('id="v2-selection-total"', bulk)
        self.assertIn('action="/v2/plans/bulk/select"', bulk)

    def test_new_editor_lists_actual_season_crop_and_reuses_picker(self):
        home = self.client.get("/v2/plans/").get_data(as_text=True)
        self.assertIn("Створити кілька планів за шаблоном", home)
        page = self.client.get("/v2/plans/select/single")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn("TEST-V2-101", html)
        self.assertIn("Соняшник тест", html)
        self.assertIn("82.50", html)
        edit = self.client.get(self.endpoint())
        self.assertEqual(edit.status_code, 200)
        body = edit.get_data(as_text=True)
        self.assertIn("TEST V2 господарство", body)
        self.assertIn("82.50 га", body)
        self.assertIn("Соняшник тест", body)
        self.assertIn("Посів", body)
        self.assertIn("Внесення по вегетації", body)
        self.assertIn("Додати технологічну операцію", body)
        self.assertIn('id="v2-operation-template"', body)
        self.assertIn('id="v2-material-template"', body)
        self.assertIn("Каталог із фільтрами", body)
        self.assertIn("/materials/api/search", body)
        self.assertIn("js/plan_v2_builder.js", body)
        self.assertNotIn("999.0 га", body)
        self.assertEqual(TreatmentType.query.count(), 3)

    def test_create_two_operations_multiple_tmcs_and_zero_materials(self):
        response = self.save(self.valid())
        self.assertEqual(response.status_code, 302, response.get_data(as_text=True))
        plan = Plan.query.one()
        self.assertEqual(plan.status, "готовий_v2")
        self.assertTrue(response.location.endswith("/plans/"))
        self.assertNotIn("TEST-V2-101", self.client.get("/v2/plans/select/single").get_data(as_text=True))
        self.assertIn("TEST-V2-102", self.client.get("/v2/plans/select/single").get_data(as_text=True))
        self.assertIn("TEST-V2-101", self.client.get("/v2/plans/ready").get_data(as_text=True))
        self.assertEqual(plan.season_id, self.ids["season"])
        self.assertFalse(plan.is_approved)
        self.assertEqual(Treatment.query.count(), 0)
        self.assertEqual([(op.position, op.treatment_type.name) for op in plan.operations],
                         [(1, "Посів"), (2, "Пряме комбайнування")])
        first, second = plan.operations
        self.assertEqual(len(first.materials), 2)
        self.assertEqual(second.materials, [])
        self.assertEqual([line.material_key for line in first.materials], [
            f"seed:{self.ids['seed']}", f"product:{self.ids['product']}",
        ])
        self.assertEqual(first.materials[0].unit_name_snapshot, "п.о.")
        self.assertEqual(first.materials[1].unit_name_snapshot, "л")
        self.assertEqual(first.materials[0].quantity, Decimal("82.500"))
        self.assertEqual(first.materials[1].quantity, Decimal("49.500"))
        self.assertEqual(first.materials[1].rate, Decimal("0.600000"))
        self.assertEqual(first.materials[1].material_name_snapshot, "TEST-FUNGICIDE")
        view = self.client.get(self.endpoint()).get_data(as_text=True)
        self.assertIn("TEST-SEED-4014", view)
        self.assertIn("TEST-FUNGICIDE", view)
        self.assertIn("82.50", view)
        self.assertIn("49.50", view)

    def test_single_field_material_areas_can_differ_and_bulk_areas_cannot(self):
        # A 100% field material and a partial experimental material may coexist.
        payload = self.payload(self.operation(
            self.ids["spray"],
            {**self.material("product", self.ids["product"], "0.6"),
             "application_area": "25.00"},
            {**self.material("seed", self.ids["seed"], "1"),
             "application_area": "82.50"},
        ))
        response = self.save(payload)
        self.assertEqual(response.status_code, 302, response.get_data(as_text=True))
        plan = Plan.query.one()
        lines = plan.operations[0].materials
        self.assertEqual(lines[0].application_area, Decimal("25.00"))
        self.assertEqual(lines[0].quantity, Decimal("15.000"))
        self.assertEqual(lines[1].application_area, Decimal("82.50"))
        self.assertEqual(lines[1].quantity, Decimal("82.500"))

        # Editing preserves applied hectares and recomputes from the saved rate.
        page = self.client.get(self.endpoint()).get_data(as_text=True)
        self.assertIn("application_area", page)
        invalid = self.payload(self.operation(
            self.ids["spray"],
            {**self.material("product", self.ids["product"], "0.6"),
             "application_area": "82.51"},
        ))
        rejected = self.save(invalid)
        self.assertEqual(rejected.status_code, 200)
        db.session.expire_all()
        self.assertEqual(Plan.query.one().operations[0].materials[0].quantity,
                         Decimal("15.000"))

        # Templates never accept a custom applied area, even if forged client-side.
        from modules.plans.operation_service import OperationValidationError, _prepare_materials
        with self.assertRaises(OperationValidationError):
            _prepare_materials(
                [{**self.material("product", self.ids["product"], "0.6"),
                  "application_area": "25.00"}], Decimal("82.50"),
            )

    def test_bulk_template_creates_separate_plans_and_correct_quantities(self):
        ids = [str(self.ids["field"]), str(self.ids["legacy_field"])]
        data = {"field_ids": ids, "season_id": str(self.ids["season"])}
        preview = self.client.post("/v2/plans/bulk/select", data=data)
        self.assertEqual(preview.status_code, 200)
        self.assertIn("132.50", preview.get_data(as_text=True))
        bad = self.valid()
        bad[0]["materials"][0]["rate"] = "-1"
        result = self.client.post("/v2/plans/bulk/save", data={**data, "payload": json.dumps(bad)})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(Plan.query.count(), 0)
        result = self.client.post("/v2/plans/bulk/save", data={**data, "payload": json.dumps(self.valid())})
        self.assertEqual(result.status_code, 302)
        self.assertTrue(result.location.endswith("/plans/"))
        plans = Plan.query.order_by(Plan.field_id).all()
        self.assertEqual(len(plans), 2)
        self.assertEqual({p.operations[0].materials[0].quantity for p in plans}, {Decimal("82.500"), Decimal("50.000")})
        self.assertTrue(all(p.status == "готовий_v2" and not p.is_approved for p in plans))
        self.assertEqual(self.client.post("/v2/plans/bulk/save", data={**data, "payload": json.dumps(self.valid())}).status_code, 409)
        self.assertEqual(Plan.query.count(), 2)

    def test_bulk_template_100_fields_uses_bounded_selects(self):
        from sqlalchemy import event
        original = FieldSeason.query.filter_by(field_id=self.ids["field"],
                                                season_id=self.ids["season"]).one()
        records = [original]
        for i in range(99):
            field = Field(name=f"LOAD-{i:03}", cluster_id=original.cluster_id,
                          company_id=original.company_id,
                          culture_id=original.plantings[0].culture_id,
                          area=10.0, is_active=True)
            record = FieldSeason(field=field, season_id=original.season_id,
                                 company_id=original.company_id,
                                 cluster_id=original.cluster_id, area=Decimal("10.00"))
            record.plantings.append(FieldPlanting(culture_id=original.plantings[0].culture_id,
                                                  area=Decimal("10.00")))
            db.session.add_all([field, record])
            records.append(record)
        db.session.commit()
        ids = [str(record.field_id) for record in records]
        data = {"field_ids": ids, "season_id": str(self.ids["season"])}
        payload = self.valid()
        forged = self.valid()
        forged[0]["materials"][0]["id"] = 999
        bad = self.client.post("/v2/plans/bulk/save", data={**data, "payload": json.dumps(forged)})
        self.assertEqual(bad.status_code, 200)
        self.assertEqual(Plan.query.count(), 0)
        selects = []
        def count_selects(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith("SELECT"):
                selects.append(statement)
        event.listen(db.engine, "before_cursor_execute", count_selects)
        try:
            response = self.client.post("/v2/plans/bulk/save", data={**data, "payload": json.dumps(payload)})
        finally:
            event.remove(db.engine, "before_cursor_execute", count_selects)
        self.assertEqual(response.status_code, 302)
        self.assertLess(len(selects), 30, f"Unexpected per-field SELECTs: {len(selects)}")
        self.assertEqual(Plan.query.count(), 100)
        self.assertEqual(PlanOperation.query.count(), 200)
        self.assertEqual(PlanMaterial.query.count(), 200)
        self.assertEqual(Treatment.query.count(), 0)
        print(f"100-field template: {len(selects)} SELECTs")

    def test_edit_moves_operation_order_and_replaces_rows_without_duplicates(self):
        self.save(self.valid())
        plan = Plan.query.one()
        original_operation_ids = [x.id for x in plan.operations]
        original_seed_row_id = plan.operations[0].materials[0].id
        changed = self.payload(
            self.operation(self.ids["harvest"]),
            self.operation(
                self.ids["spray"],
                self.material("product", self.ids["product"], "1.25"),
            ),
            self.operation(
                self.ids["sow"],
                self.material("seed", self.ids["seed"], "1.5"),
            ),
        )
        # The browser round-trips IDs for unchanged operations/materials.
        changed[0]["id"] = original_operation_ids[1]
        changed[2]["id"] = original_operation_ids[0]
        changed[2]["materials"][0]["id"] = original_seed_row_id
        response = self.save(changed)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.endswith("/plans/"))
        db.session.expire_all()
        plan = Plan.query.one()
        self.assertEqual(len(plan.operations), 3)
        self.assertEqual([x.position for x in plan.operations], [1, 2, 3])
        self.assertEqual(
            [x.treatment_type_id for x in plan.operations],
            [self.ids["harvest"], self.ids["spray"], self.ids["sow"]],
        )
        # Reordering retains stable operation IDs for future machinery links.
        self.assertEqual(plan.operations[0].id, original_operation_ids[1])
        self.assertEqual(plan.operations[2].id, original_operation_ids[0])
        self.assertEqual(PlanMaterial.query.count(), 2)
        self.assertEqual(plan.operations[1].materials[0].quantity, Decimal("103.125"))
        self.assertEqual(plan.operations[2].materials[0].quantity, Decimal("123.750"))
        self.assertEqual(plan.operations[2].materials[0].id, original_seed_row_id)
        self.assertEqual(Treatment.query.count(), 0)

    def test_failed_edit_is_atomic_and_retains_saved_plan(self):
        self.assertEqual(self.save(self.valid()).status_code, 302)
        old = [(o.treatment_type_id, [(m.material_key, m.quantity)
                                     for m in o.materials])
               for o in Plan.query.one().operations]
        invalid = self.payload(
            self.operation(self.ids["harvest"]),
            self.operation(
                self.ids["spray"],
                self.material("product", self.ids["archived"], "1"),
            ),
        )
        result = self.save(invalid)
        self.assertEqual(result.status_code, 200)
        self.assertIn("ТМЦ не знайдена або архівована", result.get_data(as_text=True))
        db.session.expire_all()
        new = [(o.treatment_type_id, [(m.material_key, m.quantity)
                                     for m in o.materials])
               for o in Plan.query.one().operations]
        self.assertEqual(new, old)
        self.assertEqual(PlanMaterial.query.count(), 2)

    def test_invalid_input_and_missing_units_never_creates_half_plan(self):
        invalid_cases = [
            self.payload(),
            self.payload(self.operation(99999)),
            self.payload(self.operation(self.ids["spray"],
                                        self.material("seed", self.ids["no_unit_seed"], 1))),
            self.payload(self.operation(self.ids["spray"],
                                        self.material("product", self.ids["archived"], 1))),
            self.payload(self.operation(self.ids["spray"],
                                        self.material("product", self.ids["product"], -1))),
            self.payload(self.operation(self.ids["spray"],
                                        self.material("product", self.ids["product"], "NaN"))),
            self.payload(self.operation(self.ids["spray"],
                                        {"material_key": "fake:1", "rate": "1"})),
        ]
        for invalid in invalid_cases:
            with self.subTest(invalid=invalid):
                self.assertIn(self.save(invalid).status_code, (200, 400))
                self.assertEqual(Plan.query.count(), 0)
                self.assertEqual(PlanOperation.query.count(), 0)
                self.assertEqual(PlanMaterial.query.count(), 0)
        result = self.client.post(self.endpoint(), data={
            "season_id": str(self.ids["season"]),
            "payload": "{invalid-json",
        })
        self.assertEqual(result.status_code, 200)
        self.assertEqual(Plan.query.count(), 0)

    def test_season_mismatch_approved_and_legacy_plan_blocked(self):
        self.assertEqual(self.save(self.valid(), season_id=999999).status_code, 409)
        self.assertEqual(Plan.query.count(), 0)
        self.assertEqual(self.save(self.valid()).status_code, 302)
        plan = Plan.query.one()
        plan.is_approved = True
        db.session.commit()
        self.assertEqual(self.client.get(self.endpoint()).status_code, 409)
        self.assertEqual(self.save(self.valid()).status_code, 409)
        plan.is_approved = False
        db.session.commit()
        season = Season.query.filter_by(year=2027).one()
        season.is_closed = True
        db.session.commit()
        self.assertEqual(self.save(self.valid()).status_code, 409)
        season.is_closed = False
        db.session.add(Plan(field_id=self.ids["legacy_field"],
                            season_id=season.id, status="готовий"))
        db.session.commit()
        self.assertNotIn("TEST-V2-102", self.client.get("/v2/plans/select/single").get_data(as_text=True))
        self.assertEqual(
            self.client.get(self.endpoint(self.ids["legacy_field"])).status_code, 409
        )
        self.assertEqual(
            self.save(self.valid(), field_id=self.ids["legacy_field"]).status_code,
            409,
        )

    def test_real_csrf_blocks_write_and_accepts_valid_token(self):
        self.app.config["WTF_CSRF_ENABLED"] = True
        self.assertEqual(self.save(self.valid()).status_code, 400)
        self.assertEqual(Plan.query.count(), 0)
        html = self.client.get(self.endpoint()).get_data(as_text=True)
        match = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html)
        self.assertIsNotNone(match)
        response = self.save(self.valid(), csrf_token=match.group(1))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Plan.query.count(), 1)

    def test_demo_seed_guard_refuses_any_non_preview_database(self):
        with self.assertRaises(RuntimeError):
            seed_demo()
        self.assertEqual(Plan.query.count(), 0)
        self.assertEqual(TreatmentType.query.count(), 3)

    def test_disabled_preview_routes_produce_404(self):
        self.app.config["AGROERP_V2_PREVIEW"] = False
        self.assertEqual(self.client.get("/v2/plans/").status_code, 404)
        self.assertEqual(self.client.get(self.endpoint()).status_code, 404)
        self.assertEqual(self.save(self.valid()).status_code, 404)
        self.assertEqual(Plan.query.count(), 0)


if __name__ == "__main__":
    unittest.main()
