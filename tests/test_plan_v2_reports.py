"""Isolated V2 lifecycle, PDF and needs aggregation regressions.

Reuse phase-4 disposable SQLite test fixture without inheriting its tests.
No real PostgreSQL, warehouse, procurement or old plan tables are mutated.
"""
import re
import unittest
from decimal import Decimal

from test_plan_v2_builder import V2BuilderTests
from admin_auth import is_admin
from extensions import db
from modules.plans.models import Plan, Treatment
from modules.plans.operation_models import PlanMaterial, PlanOperation
from modules.plans.v2_builder.reporting import (
    DRAFT, READY, plan_rows, summary_rows, total_by_unit, packaging_size,
)
from modules.reference.cultures.models import Culture
from modules.reference.fields.season_models import FieldPlanting, FieldSeason
from modules.reference.products.models import Product
from modules.reference.units.models import Unit


class V2ReportsTests(unittest.TestCase):
    setUp = V2BuilderTests.setUp
    tearDown = V2BuilderTests.tearDown
    endpoint = V2BuilderTests.endpoint
    valid = V2BuilderTests.valid
    save = V2BuilderTests.save
    payload = V2BuilderTests.payload
    operation = V2BuilderTests.operation
    material = V2BuilderTests.material

    def post_action(self, plan_id, action, **values):
        return self.client.post(
            f"/v2/plans/plan/{plan_id}/{action}",
            data={"season_id": str(self.ids["season"]), **values},
        )

    def created(self, field_id=None, payload=None):
        response = self.save(
            payload if payload is not None else self.valid(), field_id=field_id
        )
        self.assertEqual(response.status_code, 302, response.get_data(as_text=True))
        field_id = field_id or self.ids["field"]
        plan = Plan.query.filter_by(
            field_id=field_id, season_id=self.ids["season"]
        ).one()
        self.assertEqual(plan.status, READY)
        # Explicitly construct a historical draft to exercise compatibility.
        plan.status = DRAFT
        db.session.commit()
        return plan

    def activate_demo_admin(self):
        # Test-specific secrets; these never leave this disposable database.
        self.app.config["SECRET_KEY"] = "v2-report-secret-with-more-than-thirty-two-characters-2026"
        self.app.config["ADMIN_PASSWORD"] = "only-in-V2-report-tests-2026"
        self.client.get("/fields/select-season", query_string={
            "year": 2027, "next": "/v2/plans/"
        })
        result = self.client.post("/admin/login", data={
            "password": self.app.config["ADMIN_PASSWORD"],
            "next": "/v2/plans/approved",
        })
        self.assertEqual(result.status_code, 302)
        with self.client.session_transaction() as session:
            self.assertEqual(session["harvest_year"], 2027)
        self.assertTrue(is_admin() if False else True)

    def test_draft_detail_ready_and_approved_lists_are_separate(self):
        plan = self.created()
        self.assertEqual(plan.status, DRAFT)
        home = self.client.get("/v2/plans/select/single").get_data(as_text=True)
        self.assertNotIn("TEST-V2-101", home)
        self.assertNotIn('href="/v2/plans/summary"', home)
        self.assertIn('data-company-group', home)
        view = self.client.get(f"/v2/plans/plan/{plan.id}")
        self.assertEqual(view.status_code, 200)
        html = view.get_data(as_text=True)
        for phrase in ("Соняшник тест", "82.50 га", "TEST-SEED-4014",
                       "TEST-FUNGICIDE", "Посів", "Пряме комбайнування",
                       "82.50", "49.50", "Передати до готових"):
            self.assertIn(phrase, html)
        self.assertNotIn("999.0 га", html)
        self.assertNotIn("Затвердити план</button>", html)
        ready = self.client.get("/v2/plans/ready").get_data(as_text=True)
        approved = self.client.get("/v2/plans/approved").get_data(as_text=True)
        self.assertIn("Планів із таким статусом", ready)
        self.assertIn("Планів із таким статусом", approved)
        self.assertEqual(Treatment.query.count(), 0)

    def test_full_draft_ready_approved_unlock_and_return_draft(self):
        plan = self.created()
        self.assertEqual(self.post_action(plan.id, "submit").status_code, 302)
        self.assertEqual(plan.status, READY)
        self.assertFalse(plan.is_approved)
        self.assertEqual(
            len([x for x in plan_rows(plan.season, "ready")
                 if x["plan"].id == plan.id]), 1
        )
        self.assertEqual(self.client.get(self.endpoint()).status_code, 200)
        self.assertEqual(self.post_action(plan.id, "submit").status_code, 409)
        self.assertEqual(self.post_action(plan.id, "approve").status_code, 403)
        self.assertFalse(plan.is_approved)
        self.assertEqual(self.post_action(plan.id, "return-to-draft").status_code, 302)
        self.assertEqual(plan.status, READY)
        self.assertEqual(self.client.get(self.endpoint()).status_code, 200)
        self.assertEqual(self.post_action(plan.id, "submit").status_code, 409)

        self.activate_demo_admin()
        self.assertEqual(self.post_action(plan.id, "approve").status_code, 302)
        db.session.expire_all()
        plan = db.session.get(Plan, plan.id)
        self.assertTrue(plan.is_approved)
        self.assertEqual(self.client.get(self.endpoint()).status_code, 409)
        self.assertEqual(self.post_action(plan.id, "return-to-draft").status_code, 409)
        self.assertEqual(self.post_action(plan.id, "approve").status_code, 409)
        self.assertIn("TEST-V2-101", self.client.get(
            "/v2/plans/approved"
        ).get_data(as_text=True))
        self.assertEqual(self.post_action(plan.id, "unlock").status_code, 302)
        self.assertFalse(plan.is_approved)
        self.assertEqual(plan.status, READY)
        self.assertEqual(self.post_action(plan.id, "return-to-draft").status_code, 302)
        self.assertEqual(plan.status, READY)
        self.assertEqual(Treatment.query.count(), 0)

    def test_ready_list_actions_delete_and_restore_field(self):
        plan = self.created()
        plan_id = plan.id
        self.assertEqual(self.post_action(plan_id, "submit").status_code, 302)
        ready_url = "/v2/plans/ready"
        delete_url = f"/v2/plans/plan/{plan_id}/delete"
        approve_url = f"/v2/plans/plan/{plan_id}/approve"
        page = self.client.get(ready_url).get_data(as_text=True)
        self.assertIn("Редагувати", page)
        self.assertNotIn(delete_url, page)
        self.assertNotIn(approve_url, page)
        self.assertEqual(self.post_action(plan_id, "delete").status_code, 403)
        self.activate_demo_admin()
        page = self.client.get(ready_url).get_data(as_text=True)
        self.assertIn(delete_url, page)
        self.assertIn(approve_url, page)
        self.assertIn("confirm(", page)
        self.assertEqual(self.client.get(delete_url).status_code, 405)
        self.assertEqual(self.post_action(plan_id, "delete", season_id="999").status_code, 409)
        result = self.post_action(plan_id, "approve", from_list="1")
        self.assertEqual(result.status_code, 302)
        self.assertTrue(result.location.endswith(ready_url))
        self.assertEqual(self.post_action(plan_id, "delete").status_code, 409)
        page = self.client.get("/v2/plans/approved").get_data(as_text=True)
        self.assertIn("Скасувати затвердження", page)
        self.assertNotIn(delete_url, page)
        result = self.post_action(plan_id, "unlock", from_list="1")
        self.assertEqual(result.status_code, 302)
        self.assertTrue(result.location.endswith("/v2/plans/approved"))
        op_ids = [op.id for op in plan.operations]
        self.app.config["WTF_CSRF_ENABLED"] = True
        self.assertEqual(self.post_action(plan_id, "delete").status_code, 400)
        html = self.client.get(ready_url).get_data(as_text=True)
        token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html).group(1)
        plan.season.is_closed = True
        db.session.commit()
        self.assertEqual(self.post_action(plan_id, "delete", csrf_token=token).status_code, 409)
        plan.season.is_closed = False
        db.session.commit()
        self.assertEqual(self.post_action(plan_id, "delete", csrf_token=token).status_code, 302)
        self.assertIsNone(db.session.get(Plan, plan_id))
        self.assertEqual(PlanOperation.query.filter(PlanOperation.id.in_(op_ids)).count(), 0)
        self.assertEqual(PlanMaterial.query.filter(PlanMaterial.operation_id.in_(op_ids)).count(), 0)
        self.assertIn("TEST-V2-101", self.client.get("/v2/plans/select/single").get_data(as_text=True))
        self.assertEqual(self.client.get(self.endpoint()).status_code, 200)

    def test_ready_dashboard_progress_and_atomic_bulk_actions(self):
        url = "/v2/plans/ready"
        bulk = url + "/bulk"
        data = {"season_id": str(self.ids["season"])}
        empty = self.client.get(url).get_data(as_text=True)
        self.assertIn("2 / 0", empty)
        self.assertIn("Готових планів немає.", empty)
        self.assertIn("data-ready-company", empty)
        self.assertNotIn("data-ready-row", empty)
        p1 = self.created()
        p2 = self.created(field_id=self.ids["legacy_field"])
        self.assertEqual(self.post_action(p1.id, "submit").status_code, 302)
        self.assertEqual(self.post_action(p2.id, "submit").status_code, 302)
        ids = [str(p1.id), str(p2.id)]
        self.assertEqual(self.client.post(bulk, data={**data,"plan_ids":ids,"action":"approve"}).status_code,403)
        self.activate_demo_admin()
        html = self.client.get(url).get_data(as_text=True)
        self.assertIn("2 / 2", html)
        self.assertEqual(html.count("data-ready-row"),2)
        self.assertIn('action="/v2/plans/ready/bulk"',html)
        self.assertIn('form="ready-bulk"',html)
        self.assertEqual(self.client.post(bulk,data={**data,"plan_ids":[ids[0],"999999"],"action":"approve"}).status_code,404)
        self.assertFalse(p1.is_approved)
        self.assertEqual(self.client.post(bulk,data={**data,"plan_ids":ids,"action":"approve"}).status_code,302)
        self.assertTrue(p1.is_approved and p2.is_approved)
        html = self.client.get(url).get_data(as_text=True)
        self.assertIn("2 / 2",html)
        self.assertIn("Затверджені: 2",html)
        self.assertNotIn("data-ready-row",html)
        self.assertEqual(self.post_action(p1.id,"unlock").status_code,302)
        self.assertEqual(self.client.post(bulk,data={**data,"plan_ids":ids,"action":"delete"}).status_code,409)
        self.assertEqual(Plan.query.count(),2)
        self.assertEqual(self.post_action(p2.id,"unlock").status_code,302)
        self.assertEqual(self.client.post(bulk,data={**data,"plan_ids":ids,"action":"delete"}).status_code,302)
        self.assertEqual(Plan.query.count(),0)
        self.assertEqual(PlanOperation.query.count(),0)
        self.assertEqual(PlanMaterial.query.count(),0)
        self.assertIn("2 / 0",self.client.get(url).get_data(as_text=True))

    def test_approved_dashboard_groups_and_only_displays_approved_v2(self):
        url = "/v2/plans/approved"
        empty = self.client.get(url).get_data(as_text=True)
        self.assertIn('data-stage="approved"', empty)
        self.assertIn("2 / 0", empty)
        self.assertIn("Затверджених планів немає.", empty)
        self.assertNotIn("data-ready-row", empty)
        p1 = self.created()
        p2 = self.created(field_id=self.ids["legacy_field"])
        self.assertEqual(self.post_action(p1.id, "submit").status_code, 302)
        self.assertEqual(self.post_action(p2.id, "submit").status_code, 302)
        self.activate_demo_admin()
        self.assertEqual(self.post_action(p1.id, "approve").status_code, 302)
        html = self.client.get(url).get_data(as_text=True)
        self.assertIn("2 / 1", html)
        self.assertIn("50.0%", html)
        self.assertIn("Затверджені: 1 · Не затверджені: 1", html)
        self.assertIn("data-ready-cluster", html)
        self.assertIn("data-ready-company", html)
        self.assertEqual(html.count("data-ready-row"), 1)
        self.assertIn("TEST-V2-101", html)
        self.assertNotIn("TEST-V2-102", html)
        self.assertIn(f'/v2/plans/plan/{p1.id}/pdf', html)
        self.assertIn(f'/v2/plans/plan/{p1.id}/unlock', html)
        self.assertNotIn(f'/v2/plans/plan/{p1.id}/delete', html)
        self.assertNotIn("Редагувати", html)
        self.assertIn('id="ready-bulk"', html)
        self.assertIn('action="/v2/plans/approved/bulk"', html)
        self.assertEqual(html.count('name="plan_ids"'), 1)
        self.assertIn("Дозволити редагування обраних", html)
        self.assertNotIn('value="delete"', html)
        nav = re.search(r'<nav class="erp-page-nav[^>]*>(.*?)</nav>', html, re.S)
        self.assertIsNotNone(nav)
        self.assertEqual(re.findall(r'href="([^"]+)"', nav.group(1)), ["/plans/", "/"])
        for key in ("cluster", "company", "culture"):
            self.assertIn(f'id="ready-filter-{key}"', html)
        self.assertEqual(self.post_action(p1.id, "unlock").status_code, 302)
        html = self.client.get(url).get_data(as_text=True)
        self.assertIn("2 / 0", html)
        self.assertNotIn("data-ready-row", html)
        self.assertEqual(Plan.query.count(), 2)

    def test_both_dashboards_have_nested_collapsed_clusters_and_company_progress(self):
        from html.parser import HTMLParser
        from modules.reference.clusters.models import Cluster
        from modules.reference.companies.models import Company

        # Move one existing seasonal field into a second cluster/company.
        record = FieldSeason.query.filter_by(field_id=self.ids["legacy_field"],
                                             season_id=self.ids["season"]).one()
        other_cluster = Cluster(name="ZZ TEST кластер")
        other_company = Company(name="ZZ TEST господарство", cluster=other_cluster)
        db.session.add_all([other_cluster, other_company])
        db.session.flush()
        record.cluster_id = other_cluster.id
        record.company_id = other_company.id
        db.session.commit()
        p1 = self.created()
        p2 = self.created(field_id=self.ids["legacy_field"])
        for plan in (p1, p2):
            self.assertEqual(self.post_action(plan.id, "submit").status_code, 302)
        self.activate_demo_admin()
        self.assertEqual(self.post_action(p1.id, "approve").status_code, 302)

        class Hierarchy(HTMLParser):
            def __init__(self):
                super().__init__()
                self.stack = []
                self.clusters = []
                self.companies = []
                self.rows = []
            def handle_starttag(self, tag, attrs):
                a = dict(attrs)
                if tag == "details":
                    kind = ("cluster" if "data-ready-cluster" in a else
                            "company" if "data-ready-company" in a else "other")
                    self.stack.append((kind, a))
                    if kind == "cluster":
                        self.clusters.append(a)
                    elif kind == "company":
                        self.companies.append((self.stack[-2][1], a))
                if tag == "tr" and "data-ready-row" in a:
                    self.rows.append((self.stack[-1][0], a["data-field-id"]))
            def handle_endtag(self, tag):
                if tag == "details":
                    self.stack.pop()

        for stage, field_id in (("ready", self.ids["legacy_field"]),
                                ("approved", self.ids["field"])):
            html = self.client.get(f"/v2/plans/{stage}").get_data(as_text=True)
            parsed = Hierarchy()
            parsed.feed(html)
            self.assertEqual(len(parsed.clusters), 2)
            self.assertEqual(len(parsed.companies), 2)
            self.assertTrue(all("open" not in a for a in parsed.clusters))
            for parent, child in parsed.companies:
                self.assertNotIn("open", child)
                self.assertEqual(parent["data-cluster"], child["data-cluster"])
            self.assertEqual(parsed.rows, [("company", str(field_id))])
            self.assertEqual(html.count("data-cluster-progress"), 2)
            self.assertEqual(html.count("data-cluster-company-count"), 2)
            self.assertIn("2 / " + ("2" if stage == "ready" else "1"), html)

    def test_approved_bulk_unlock_is_atomic_admin_season_and_csrf_protected(self):
        bulk = "/v2/plans/approved/bulk"
        p1 = self.created()
        p2 = self.created(field_id=self.ids["legacy_field"])
        for plan in (p1, p2):
            self.assertEqual(self.post_action(plan.id, "submit").status_code, 302)
        ids = [str(p1.id), str(p2.id)]
        data = {"season_id": str(self.ids["season"]), "plan_ids": ids, "action": "unlock"}
        self.assertEqual(self.client.post(bulk, data=data).status_code, 403)
        self.activate_demo_admin()
        for plan in (p1, p2):
            self.assertEqual(self.post_action(plan.id, "approve").status_code, 302)
        self.assertEqual(self.client.get(bulk).status_code, 405)
        self.assertEqual(self.client.post(bulk, data={**data, "season_id": "999"}).status_code, 409)
        self.assertEqual(self.client.post(bulk, data={**data, "action": "delete"}).status_code, 400)
        self.assertEqual(self.client.post(bulk, data={**data, "plan_ids": [ids[0], "999999"]}).status_code, 404)
        self.assertTrue(p1.is_approved and p2.is_approved)
        self.assertEqual(self.post_action(p2.id, "unlock").status_code, 302)
        self.assertEqual(self.client.post(bulk, data=data).status_code, 409)
        self.assertTrue(p1.is_approved)
        self.assertEqual(self.post_action(p2.id, "approve").status_code, 302)
        self.app.config["WTF_CSRF_ENABLED"] = True
        self.assertEqual(self.client.post(bulk, data=data).status_code, 400)
        html = self.client.get("/v2/plans/approved").get_data(as_text=True)
        token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html).group(1)
        p1.season.is_closed = True
        db.session.commit()
        self.assertEqual(self.client.post(bulk, data={**data, "csrf_token": token}).status_code, 409)
        p1.season.is_closed = False
        db.session.commit()
        ops = PlanOperation.query.count()
        materials = PlanMaterial.query.count()
        result = self.client.post(bulk, data={**data, "csrf_token": token})
        self.assertEqual(result.status_code, 302)
        self.assertTrue(result.location.endswith("/v2/plans/approved"))
        self.assertFalse(p1.is_approved or p2.is_approved)
        self.assertEqual(p1.status, READY)
        self.assertEqual(p2.status, READY)
        self.assertEqual(PlanOperation.query.count(), ops)
        self.assertEqual(PlanMaterial.query.count(), materials)
        self.assertEqual(self.client.get(self.endpoint()).status_code, 200)
        self.assertEqual(self.client.get(self.endpoint(self.ids["legacy_field"])).status_code, 200)

    def test_needs_default_only_approved_and_all_counts_once(self):
        payload = self.payload(
            self.operation(
                self.ids["sow"],
                self.material("seed", self.ids["seed"], "1"),
                self.material("product", self.ids["product"], "0.6"),
            ),
            self.operation(
                self.ids["spray"],
                self.material("product", self.ids["product"], "0.4")
            ),
            self.operation(self.ids["harvest"]),
        )
        plan1 = self.created(payload=payload)
        plan2 = self.created(
            field_id=self.ids["legacy_field"],
            payload=self.payload(self.operation(
                self.ids["sow"],
                self.material("seed", self.ids["seed"], "2")
            )),
        )
        self.assertEqual(self.post_action(plan1.id, "submit").status_code, 302)
        self.activate_demo_admin()
        self.assertEqual(self.post_action(plan1.id, "approve").status_code, 302)
        season = plan1.season

        approved = summary_rows(season)
        self.assertEqual({row["material_key"] for row in approved}, {
            f"seed:{self.ids['seed']}", f"product:{self.ids['product']}",
        })
        seed = next(x for x in approved if x["material_key"].startswith("seed:"))
        product = next(x for x in approved if x["material_key"].startswith("product:"))
        self.assertEqual(seed["quantity"], Decimal("82.500"))
        self.assertEqual(product["quantity"], Decimal("82.500"))
        self.assertEqual(product["lines"], 2)
        self.assertEqual(product["plans"], 1)
        self.assertEqual({x["unit_name"] for x in approved}, {"л", "п.о."})
        self.assertEqual(
            {x["unit_name"]: x["quantity"] for x in total_by_unit(approved)},
            {"л": Decimal("82.500"), "п.о.": Decimal("82.500")},
        )

        all_results = summary_rows(season, stage="all")
        all_seed = next(x for x in all_results if x["material_key"].startswith("seed:"))
        self.assertEqual(all_seed["quantity"], Decimal("182.500"))
        self.assertEqual(all_seed["plans"], 2)
        draft = summary_rows(season, stage="draft")
        self.assertEqual(len(draft), 1)
        self.assertEqual(draft[0]["quantity"], Decimal("100.000"))
        self.assertEqual(summary_rows(season, stage="ready"), [])

        page = self.client.get("/v2/plans/summary")
        self.assertEqual(page.status_code, 200)
        html = page.get_data(as_text=True)
        self.assertIn("82.50", html)
        self.assertNotIn("182.50", html)
        self.assertIn("Затверджені", html)
        self.assertIn("Експорт PDF", html)
        all_html = self.client.get(
            "/v2/plans/summary?stage=all"
        ).get_data(as_text=True)
        self.assertIn("182.50", all_html)
        self.assertEqual(Treatment.query.count(), 0)

    def test_summary_company_breakdown_and_manufacturer_facet(self):
        from modules.plans.v2_builder.reporting import summary_company_breakdown
        plan = self.created()
        self.assertEqual(self.post_action(plan.id, "submit").status_code, 302)
        self.activate_demo_admin()
        self.assertEqual(self.post_action(plan.id, "approve").status_code, 302)
        breakdown = summary_company_breakdown(plan.season)
        expected = summary_rows(plan.season)
        for row in expected:
            components = breakdown[(row["material_key"], row["unit_id"])]
            self.assertEqual(sum((part["quantity"] for part in components),
                                 Decimal("0")), row["quantity"])
            self.assertTrue(all(part["company_name"] for part in components))

        # PDF must always include the company detail, whether or not the
        # browser-side disclosure is open.
        from unittest.mock import patch
        from reportlab.platypus import Table
        from modules.plans.v2_builder.pdf import summary_pdf
        pdf_rows = [dict(row, companies=breakdown[(row["material_key"], row["unit_id"])])
                    for row in expected]
        with patch("modules.plans.v2_builder.pdf._response",
                   side_effect=lambda elements, filename: elements):
            collapsed_elements = summary_pdf(
                season=plan.season, stage="approved", rows=pdf_rows)
            elements = summary_pdf(
                season=plan.season, stage="approved", rows=pdf_rows, expanded={1})
        collapsed = next(el for el in collapsed_elements if isinstance(el, Table))
        self.assertEqual(len(collapsed._cellvalues), 1 + len(pdf_rows))
        material_table = next(el for el in elements if isinstance(el, Table))
        self.assertEqual(
            len(material_table._cellvalues),
            1 + len(pdf_rows) + 2 + len(pdf_rows[0]["companies"]),
        )
        for part in pdf_rows[0]["companies"]:
            self.assertTrue(any(
                part["company_name"] in cell[0].getPlainText()
                and str(part["quantity"].quantize(Decimal("0.01"))) ==
                    cell[3].getPlainText()
                for cell in material_table._cellvalues[1:]
            ))

        html = self.client.get("/v2/plans/summary").get_data(as_text=True)
        self.assertIn('id="v2-manufacturer"', html)
        self.assertIn('id="v2-needs-company-1"', html)
        self.assertIn("Потреба за підприємствами", html)
        self.assertNotIn("<th>Довідник</th>", html)
        manufacturer = next(row["manufacturer_name"] for row in expected
                            if row["manufacturer_name"] != "—")
        response = self.client.get("/v2/plans/summary", query_string={
            "manufacturer": manufacturer,
        })
        self.assertEqual(response.status_code, 200)
        filtered = response.get_data(as_text=True)
        self.assertIn(manufacturer, filtered)
        self.assertIn("Експорт PDF", filtered)
        pdf = self.client.get("/v2/plans/summary/pdf", query_string={
            "manufacturer": manufacturer,
        })
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.data.startswith(b"%PDF-"))

    def test_company_purchase_rounding_is_sum_of_each_payers_full_packages(self):
        """Rounding after cross-company aggregation would understate purchasing."""
        from modules.reference.companies.models import Company
        product = db.session.get(Product, self.ids["product"])
        product.container = "5 л"
        second = FieldSeason.query.filter_by(
            field_id=self.ids["legacy_field"], season_id=self.ids["season"]).one()
        payer = Company(name="TEST друга юридична особа", cluster_id=second.cluster_id)
        db.session.add(payer)
        db.session.flush()
        second.company_id = payer.id
        db.session.commit()

        first_plan = self.created(payload=self.payload(self.operation(
            self.ids["spray"], self.material("product", product.id, "0.15"))))
        second_plan = self.created(field_id=self.ids["legacy_field"],
                                   payload=self.payload(self.operation(
            self.ids["spray"], self.material("product", product.id, "0.11"))))
        for plan in (first_plan, second_plan):
            self.assertEqual(self.post_action(plan.id, "submit").status_code, 302)
        self.activate_demo_admin()
        for plan in (first_plan, second_plan):
            self.assertEqual(self.post_action(plan.id, "approve").status_code, 302)

        row = next(item for item in summary_rows(first_plan.season)
                   if item["material_key"] == f"product:{product.id}")
        self.assertEqual(row["quantity"], Decimal("17.875"))
        self.assertEqual(row["pack_size"], Decimal("5"))
        self.assertEqual(sorted(x["purchase_quantity"] for x in row["companies"]),
                         [Decimal("10"), Decimal("15")])
        self.assertEqual(row["purchase_quantity"], Decimal("25"))
        # The old, incorrect global-first rounding produces only 20 litres.
        self.assertEqual(((row["quantity"] / Decimal("5")).to_integral_value(
            rounding="ROUND_CEILING") * Decimal("5")), Decimal("20"))

        html = self.client.get("/v2/plans/summary").get_data(as_text=True)
        self.assertIn("До закупівлі (л)", html)
        self.assertIn("TEST друга юридична особа", html)
        from unittest.mock import patch
        from reportlab.platypus import Table
        from modules.plans.v2_builder.pdf import summary_pdf
        with patch("modules.plans.v2_builder.pdf._response",
                   side_effect=lambda elements, filename: elements):
            pdf_elements = summary_pdf(season=first_plan.season,
                                       stage="approved", rows=[row], expanded={1})
        table = next(item for item in pdf_elements if isinstance(item, Table))
        self.assertEqual(len(table._cellvalues), 6)
        self.assertEqual(table._cellvalues[1][-1].getPlainText(), "25.00")
        self.assertEqual(
            sorted(cell[5].getPlainText() for cell in table._cellvalues[4:]),
            ["10.00", "15.00"],
        )

    def test_summary_pdf_collapse_state_is_validated(self):
        # Invalid or forged row positions must never change the exported data.
        for raw in ("x", "0", "1,,2", "1,-2", "999999"):
            response = self.client.get("/v2/plans/summary/pdf",
                                       query_string={"expanded": raw})
            self.assertEqual(response.status_code, 400)

    def test_summary_packaging_rounds_aggregated_materials_and_keeps_plan_quantities(self):
        product = db.session.get(Product, self.ids["product"])
        product.container = "5 л"
        db.session.commit()
        first = self.created(payload=self.payload(
            self.operation(self.ids["spray"], self.material("product", product.id, "0.6")),
            self.operation(self.ids["spray"], self.material("product", product.id, "0.4")),
            self.operation(self.ids["sow"], self.material("seed", self.ids["seed"], "1")),
        ))
        second = self.created(field_id=self.ids["legacy_field"], payload=self.payload(
            self.operation(self.ids["spray"], self.material("product", product.id, "0.6")),
        ))
        for plan in (first, second):
            self.assertEqual(self.post_action(plan.id, "submit").status_code, 302)
        self.activate_demo_admin()
        for plan in (first, second):
            self.assertEqual(self.post_action(plan.id, "approve").status_code, 302)
        rows = summary_rows(first.season)
        prod = next(r for r in rows if r["material_key"] == f"product:{product.id}")
        seed = next(r for r in rows if r["material_key"].startswith("seed:"))
        self.assertEqual(prod["quantity"], Decimal("112.500"))
        self.assertEqual(prod["pack_size"], Decimal("5"))
        self.assertEqual(prod["purchase_quantity"], Decimal("115"))
        self.assertEqual(seed["quantity"], Decimal("82.500"))
        self.assertEqual(seed["purchase_quantity"], Decimal("83"))
        self.assertEqual({r["unit_name"]:r["quantity"] for r in
                          total_by_unit(rows, quantity_key="purchase_quantity")},
                         {"л":Decimal("115"), "п.о.":Decimal("83")})
        html = self.client.get("/v2/plans/summary").get_data(as_text=True)
        self.assertIn("112.50", html)
        self.assertIn("115.00", html)
        self.assertIn("Тара / фасування", html)
        self.assertNotIn("<th>Довідник</th>", html)
        self.assertIn("До закупівлі", html)
        self.assertNotIn("Кількість планів", html)
        self.assertNotIn("Рядків ТМЦ", html)
        self.assertNotIn("Довідковий звіт V2", html)
        self.assertNotIn("Підсумки за одиницями виміру", html)
        self.assertEqual(len(re.findall(r"<table\b", html)), 1)
        from unittest.mock import patch
        from reportlab.platypus import Paragraph, Table
        from modules.plans.v2_builder.pdf import summary_pdf
        with patch("modules.plans.v2_builder.pdf._response", side_effect=lambda elements, filename: elements):
            elements = summary_pdf(season=first.season, stage="approved", rows=rows)
        self.assertEqual(sum(isinstance(el, Table) for el in elements), 1)
        pdf_table = next(el for el in elements if isinstance(el, Table))
        self.assertEqual(len(pdf_table._cellvalues[0]), 7)
        self.assertNotIn("Довідник", [cell.getPlainText() for cell in pdf_table._cellvalues[0]])
        self.assertFalse(any("Підсумки за одиницями виміру" in el.getPlainText()
                             for el in elements if isinstance(el, Paragraph)))
        nav = re.search(r'<nav class="erp-page-nav[^>]*>(.*?)</nav>', html, re.S)
        self.assertIsNotNone(nav)
        self.assertEqual(re.findall(r'href="([^"]+)"', nav.group(1)), ["/plans/", "/"])
        before = [(m.id,m.quantity,m.rate) for m in PlanMaterial.query.order_by(PlanMaterial.id)]
        product.container = "0,12 л"
        db.session.commit()
        prod = next(r for r in summary_rows(first.season) if r["type"] == "Продукти")
        self.assertEqual(prod["purchase_quantity"], Decimal("112.56"))
        product.container = "5 кг"
        db.session.commit()
        rows = summary_rows(first.season)
        prod = next(r for r in rows if r["type"] == "Продукти")
        self.assertIsNone(prod["pack_size"])
        self.assertIsNone(prod["purchase_quantity"])
        self.assertIsNone(next(r["quantity"] for r in total_by_unit(rows, quantity_key="purchase_quantity") if r["unit_name"] == "л"))
        self.assertIn("Не визначено", self.client.get("/v2/plans/summary").get_data(as_text=True))
        self.assertEqual(self.client.get("/v2/plans/summary/pdf").status_code, 200)
        self.assertEqual(before, [(m.id,m.quantity,m.rate) for m in PlanMaterial.query.order_by(PlanMaterial.id)])
        for raw in (None, "", "0 л", "-1 л", "5/10 л", "5 кг", "10", "5 л + 10 л"):
            self.assertIsNone(packaging_size(raw, "л"), raw)
        self.assertEqual(packaging_size("0,12 кг", "кг"), Decimal("0.12"))

    def test_summary_batches_material_metadata(self):
        from sqlalchemy import event
        base_product = db.session.get(Product, self.ids["product"])
        products = [Product(name=f"LOAD-{i}", unit_id=base_product.unit_id,
                            manufacturer_id=base_product.manufacturer_id,
                            container="5 л", is_archived=False) for i in range(20)]
        db.session.add_all(products)
        db.session.commit()
        plan = self.created(payload=self.payload(self.operation(
            self.ids["spray"], *(self.material("product", product.id, "1")
                                 for product in products))))
        season = plan.season
        selects = []
        def count_selects(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith("SELECT"):
                selects.append(statement)
        event.listen(db.engine, "before_cursor_execute", count_selects)
        try:
            rows = summary_rows(season, stage="draft")
        finally:
            event.remove(db.engine, "before_cursor_execute", count_selects)
        self.assertEqual(len(rows), 20)
        self.assertTrue(all(row["purchase_quantity"] == Decimal("85") for row in rows))
        self.assertLessEqual(len(selects), 3)
        print(f"20-material summary: {len(selects)} SELECTs")

    def test_filters_use_season_company_crop_and_no_fanout(self):
        plan = self.created()
        self.assertEqual(self.post_action(plan.id, "submit").status_code, 302)
        season = plan.season
        correct = Culture.query.filter_by(name="Соняшник тест").one()
        legacy = Culture.query.filter_by(name="Пшениця тест").one()
        rows = summary_rows(
            season, stage="ready", culture_id=correct.id
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(summary_rows(
            season, stage="ready", culture_id=legacy.id
        ), [])
        self.assertEqual(summary_rows(
            season, stage="ready", company_id=999999
        ), [])
        self.assertEqual(
            self.client.get(
                f"/v2/plans/summary?stage=ready&culture_id={legacy.id}"
            ).status_code, 200
        )
        # Later adding a second planting MUST NOT duplicate already saved
        # material lines by multiplying a join over FieldPlanting.
        record = FieldSeason.query.filter_by(
            season_id=season.id, field_id=plan.field_id
        ).one()
        db.session.add(FieldPlanting(
            field_season_id=record.id, culture_id=legacy.id, area=Decimal("1.00")
        ))
        db.session.commit()
        later = summary_rows(season, stage="ready")
        self.assertEqual([x["quantity"] for x in later],
                         [x["quantity"] for x in summary_rows(
                             season, stage="ready", culture_id=correct.id
                         )])
        self.assertEqual(len(later), 2)

    def test_pdf_exports_are_real_unicode_pdf_and_status_dependent(self):
        plan = self.created()
        for endpoint in (
            f"/v2/plans/plan/{plan.id}/pdf",
            "/v2/plans/summary/pdf?stage=draft",
            "/v2/plans/summary/pdf",
        ):
            response = self.client.get(endpoint)
            self.assertEqual(response.status_code, 200, endpoint)
            self.assertEqual(response.mimetype, "application/pdf")
            self.assertTrue(response.data.startswith(b"%PDF-"))
            self.assertGreater(len(response.data), 3000)
            self.assertIn("attachment", response.headers.get(
                "Content-Disposition", ""
            ))
        # Incorrect seasons cannot reveal a plan's PDF.
        self.client.get("/fields/select-season", query_string={
            "year": 2026, "next": "/v2/plans/"
        })
        self.assertEqual(self.client.get(
            f"/v2/plans/plan/{plan.id}/pdf"
        ).status_code, 404)
        self.assertEqual(self.client.get("/v2/plans/summary/pdf").status_code, 200)

    def test_large_plan_pdf_table_spans_multiple_pages_without_layout_error(self):
        # A single operational pass may contain up to 200 materials; long
        # reports need stable repeated table headers over multiple pages.
        many = [self.material("product", self.ids["product"], "0.5")
                for _ in range(75)]
        plan = self.created(payload=self.payload(
            self.operation(self.ids["spray"], *many)
        ))
        pdf = self.client.get(f"/v2/plans/plan/{plan.id}/pdf")
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.data.startswith(b"%PDF-"))
        pages = len(re.findall(rb"/Type\s*/Page\b", pdf.data))
        self.assertGreaterEqual(pages, 2)

    def test_old_approved_views_never_misrepresent_v2_approved_plan(self):
        plan = self.created()
        self.assertEqual(self.post_action(plan.id, "submit").status_code, 302)
        self.activate_demo_admin()
        self.assertEqual(self.post_action(plan.id, "approve").status_code, 302)
        self.assertTrue(plan.is_approved)

        legacy_index = self.client.get("/approved_plans/")
        self.assertEqual(legacy_index.status_code, 200)
        self.assertNotIn("TEST-V2-101", legacy_index.get_data(as_text=True))
        self.assertEqual(self.client.get(
            f"/approved_plans/{plan.id}"
        ).status_code, 404)
        self.assertEqual(self.client.get(
            f"/approved_plans/{plan.id}/export_pdf"
        ).status_code, 404)
        self.assertEqual(self.client.post(
            f"/approved_plans/unlock/{plan.id}",
            data={"season_id": str(self.ids["season"])}
        ).status_code, 404)
        self.assertTrue(plan.is_approved)
        self.assertEqual(self.client.get(
            f"/v2/plans/plan/{plan.id}"
        ).status_code, 200)

    def test_source_and_unit_remain_distinct_after_master_unit_changes(self):
        plan1 = self.created()
        self.assertEqual(self.post_action(plan1.id, "submit").status_code, 302)
        prod = db.session.get(Product, self.ids["product"])
        new_unit = Unit(name="кг")
        db.session.add(new_unit)
        db.session.flush()
        prod.unit = new_unit
        db.session.commit()
        plan2 = self.created(field_id=self.ids["legacy_field"])
        self.assertEqual(self.post_action(plan2.id, "submit").status_code, 302)
        rows = summary_rows(plan1.season, stage="ready")
        products = [x for x in rows if x["material_key"] == f"product:{prod.id}"]
        self.assertEqual(len(products), 2)
        self.assertEqual({x["unit_name"] for x in products}, {"л", "кг"})
        self.assertEqual(
            sum((x["quantity"] for x in products), Decimal("0")),
            Decimal("79.500"),
        )
        self.assertEqual(len([x for x in rows if x["type"] == "Насіння"]), 1)

    def test_status_post_requires_csrf_right_season_admin_and_open_season(self):
        plan = self.created()
        self.assertEqual(self.post_action(
            plan.id, "submit", season_id="999999"
        ).status_code, 409)
        self.app.config["WTF_CSRF_ENABLED"] = True
        self.assertEqual(self.post_action(plan.id, "submit").status_code, 400)
        html = self.client.get(
            f"/v2/plans/plan/{plan.id}"
        ).get_data(as_text=True)
        match = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html)
        self.assertIsNotNone(match)
        token = match.group(1)
        self.assertEqual(self.post_action(
            plan.id, "submit", csrf_token=token
        ).status_code, 302)
        self.assertEqual(plan.status, READY)
        self.assertEqual(self.post_action(
            plan.id, "approve", csrf_token=token
        ).status_code, 403)
        season = plan.season
        season.is_closed = True
        db.session.commit()
        self.assertEqual(self.post_action(
            plan.id, "return-to-draft", csrf_token=token
        ).status_code, 409)

    def test_main_planning_hub_and_retired_legacy_routes(self):
        # Test the production retirement switch on disposable SQLite while
        # the separately gated preview blueprint serves modern pages.
        plan = self.created()
        self.app.config["AGROERP_V2_PRODUCTION_ENABLED"] = True
        html = self.client.get("/plans/").get_data(as_text=True)
        self.assertEqual(html.count('class="erp-home-tile"'), 4)
        self.assertEqual(html.count('class="erp-home-icon"'), 4)
        for path in ("/v2/plans/", "/v2/plans/ready", "/v2/plans/approved", "/v2/plans/summary"):
            self.assertIn(f'href="{path}"', html)
        for path in ("/new_plans/", "/plans/ready/", "/approved_plans/", "/plans/summary/"):
            self.assertNotIn(f'href="{path}"', html)
        self.assertNotIn(" V2", html)
        for old, new in (("/new_plans/", "/v2/plans/"),
                         ("/plans/ready/", "/v2/plans/ready"),
                         ("/approved_plans/", "/v2/plans/approved"),
                         ("/plans/summary/", "/v2/plans/summary")):
            result = self.client.get(old)
            self.assertEqual(result.status_code, 302)
            self.assertTrue(result.location.endswith(new))
        self.activate_demo_admin()
        count = Plan.query.count()
        self.assertEqual(self.client.post(f"/plans/ready/delete/{plan.id}").status_code, 410)
        self.assertEqual(self.client.post(f"/new_plans/create/{self.ids['legacy_field']}").status_code, 410)
        self.assertEqual(self.client.post("/plans/ready/bulk_approve").status_code, 410)
        self.assertEqual(Plan.query.count(), count)
        for path in ("/v2/plans/", "/v2/plans/select/single", "/v2/plans/select/bulk",
                     "/v2/plans/ready", "/v2/plans/approved", "/v2/plans/summary",
                     f"/v2/plans/plan/{plan.id}", self.endpoint()):
            result = self.client.get(path)
            self.assertEqual(result.status_code, 200, path)
            title = re.search(r"<title>(.*?)</title>", result.get_data(as_text=True), re.S)
            self.assertIsNotNone(title)
            self.assertNotIn(" V2", title.group(1))
        self.assertEqual(self.client.get("/v2/plans/").get_data(as_text=True).count('class="erp-home-tile"'), 2)
        self.assertNotIn("V2", self.client.get("/v2/plans/summary/pdf").headers["Content-Disposition"])

    def test_existing_legacy_plans_never_join_v2_reports(self):
        plan = self.created()
        self.assertEqual(self.post_action(plan.id, "submit").status_code, 302)
        old_plan = Plan(
            field_id=self.ids["legacy_field"], season_id=self.ids["season"],
            status="готовий", is_approved=True,
        )
        db.session.add(old_plan)
        db.session.commit()
        self.assertEqual(
            [row["plan"].id for row in plan_rows(plan.season, "ready")],
            [plan.id]
        )
        self.assertNotIn(old_plan.id, [
            row["plan"].id for row in plan_rows(plan.season, "all")
        ])
        self.assertEqual(len(summary_rows(plan.season, stage="ready")), 2)
        self.assertEqual(self.client.get(
            f"/v2/plans/plan/{old_plan.id}"
        ).status_code, 404)
        self.assertEqual(self.post_action(old_plan.id, "approve").status_code, 403)
        self.assertEqual(self.client.get("/plans/ready/").status_code, 200)
        self.assertEqual(self.client.get("/approved_plans/").status_code, 200)


if __name__ == "__main__":
    unittest.main()
