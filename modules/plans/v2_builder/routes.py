"""Isolated phase-4 builder. NOT registered in production wsgi/app.

The blueprint is registered by wsgi_v2_preview.py only after an explicit
AGROERP_V2_PREVIEW flag, SQLite-only database guard and model import.
The old /new_plans and approved/ready screens are unchanged.
"""
import json
from decimal import Decimal

from flask import (
    Blueprint, abort, current_app, flash, redirect, render_template,
    request, url_for,
)
from flask_wtf import FlaskForm
from admin_auth import is_admin
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from modules.reference.fields.field_models import Field
from sqlalchemy.orm import selectinload, joinedload

from extensions import db
from modules.plans.models import Plan
from modules.plans.operation_models import PlanOperation, PlanMaterial
from modules.plans.operation_service import (
    OperationValidationError, replace_plan_operations, create_plans_from_template,
)
from modules.plans.season import (
    context, current, validate_posted_season, writable,
)
from modules.reference.fields.season_models import FieldSeason, FieldPlanting
from modules.reference.treatment_types.models import TreatmentType
from modules.reference.companies.models import Company
from modules.reference.cultures.models import Culture
from modules.plans.v2_builder.reporting import (
    DRAFT, READY, STAGE_OPTIONS, field_info, plan_rows, plan_stage, material_labels, format2, format_pack,
    plan_with_operations, season_plan_query, stage_label, summary_rows,
    summary_company_breakdown,
)
from modules.plans.v2_builder.pdf import plan_pdf, summary_pdf


v2_bp = Blueprint(
    "v2_builder", __name__, url_prefix="/v2/plans",
    template_folder="templates",
)


class SaveV2PlanForm(FlaskForm):
    """Flask-WTF CSRF for every write, including the test preview."""


@v2_bp.app_template_filter("v2_number")
def v2_number(value):
    return format2(value)


@v2_bp.app_template_filter("v2_pack")
def v2_pack(value):
    return format_pack(value)


@v2_bp.before_request
def require_v2_enabled():
    """No V2 routes without the matching explicitly gated entrypoint.

    The normal production WSGI never imports this blueprint; even if it did,
    an absent flag still returns 404. SQLite and PostgreSQL are mutually
    exclusive opt-in modes so a preview cannot write to production.
    """
    engine = db.engine.dialect.name
    if current_app.config.get("AGROERP_V2_PREVIEW") and engine == "sqlite":
        return None
    if current_app.config.get("AGROERP_V2_PRODUCTION_ENABLED") and engine == "postgresql":
        return None
    if (current_app.config.get("AGROERP_V2_PREVIEW") or
            current_app.config.get("AGROERP_V2_PRODUCTION_ENABLED")):
        abort(503, description="База даних планування не відповідає дозволеному режиму.")
    abort(404)


def _season_record(field_id, season):
    record = (
        FieldSeason.query
        .options(
            joinedload(FieldSeason.field),
            joinedload(FieldSeason.company),
            selectinload(FieldSeason.plantings).joinedload(FieldPlanting.culture),
        )
        .filter_by(field_id=field_id, season_id=season.id)
        .first_or_404()
    )
    if len(record.plantings) != 1:
        abort(409, description="Для планування поле має одну культуру в цьому сезоні.")
    return record


def _plan_to_payload(plan):
    return [
        {
            "id": operation.id,
            "treatment_type_id": operation.treatment_type_id,
            "materials": [
                {
                    "id": material.id,
                    "material_key": material.material_key,
                    "name": material.material_name_snapshot,
                    **material_labels(material),
                    "unit_name": material.unit_name_snapshot,
                    "unit_id": material.unit_id,
                    "rate": str(material.rate),
                    "application_area": str(material.application_area),
                    "quantity": str(material.quantity),
                }
                for material in operation.materials
            ],
        }
        for operation in plan.operations
    ]


def _parse_payload():
    raw = request.form.get("payload") or ""
    if len(raw) > 200000:
        raise OperationValidationError("Завеликий обсяг даних плану.")
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        raise OperationValidationError("Неможливо прочитати технологічні операції.") from None
    if not isinstance(payload, list) or not 1 <= len(payload) <= 300:
        raise OperationValidationError("Додайте щонайменше одну технологічну операцію.")
    # The domain layer will validate every source/type/rate again.
    return payload


def _eligible_rows(season):
    used = db.session.query(Plan.field_id).filter(Plan.season_id == season.id)
    single = (db.session.query(FieldPlanting.field_season_id)
              .group_by(FieldPlanting.field_season_id)
              .having(func.count(FieldPlanting.id) == 1))
    return (FieldSeason.query.join(Field, FieldSeason.field_id == Field.id)
            .options(joinedload(FieldSeason.field), joinedload(FieldSeason.company),
                     joinedload(FieldSeason.cluster),
                     selectinload(FieldSeason.plantings).joinedload(FieldPlanting.culture))
            .filter(FieldSeason.season_id == season.id, FieldSeason.id.in_(single),
                    ~FieldSeason.field_id.in_(used)))


def _selection_rows(season):
    return _eligible_rows(season).order_by(FieldSeason.cluster_id, FieldSeason.company_id, Field.name).all()


@v2_bp.get("/")
def index():
    return render_template("v2_builder/index.html", **context())


@v2_bp.get("/select/<mode>")
def select_fields(mode):
    if mode not in ("single", "bulk"):
        abort(404)
    season = current()
    template = ("v2_builder/select_single.html" if mode == "single"
                else "v2_builder/select_fields.html")
    return render_template(template, rows=_selection_rows(season),
                           mode=mode, form=SaveV2PlanForm(), **context())


def _bulk_ids(raw):
    try:
        ids = [int(x) for x in raw]
    except (TypeError, ValueError):
        abort(400, description="Некоректний перелік полів.")
    if not 1 <= len(ids) <= 1000 or len(ids) != len(set(ids)) or any(x < 1 for x in ids):
        abort(400, description="Оберіть від 1 до 1000 різних полів.")
    return ids


def _bulk_records(season, ids):
    rows = _eligible_rows(season).filter(FieldSeason.field_id.in_(ids)).order_by(FieldSeason.field_id).all()
    if {row.field_id for row in rows} != set(ids):
        abort(409, description="Деякі поля вже мають план або недоступні в цьому сезоні.")
    if len({row.plantings[0].culture_id for row in rows}) != 1:
        abort(400, description="Для одного шаблону оберіть поля однієї культури.")
    return rows


@v2_bp.post("/bulk/select")
def bulk_select():
    season = writable()
    validate_posted_season(season)
    form = SaveV2PlanForm()
    if not form.validate_on_submit():
        abort(400)
    ids = _bulk_ids(request.form.getlist("field_ids"))
    # POST keeps large selections out of the URL; the editor posts the same IDs.
    return _bulk_editor(season, ids, form)


def _bulk_editor(season, ids, form, submitted=None, error=None):
    rows = _bulk_records(season, ids)
    return render_template("v2_builder/editor.html", form=form, record=rows[0],
                           field=rows[0].field, plan=None, bulk_rows=rows,
                           total_area=sum((row.area for row in rows), Decimal("0")),
                           treatment_types=TreatmentType.query.order_by(TreatmentType.name).all(),
                           initial_payload=submitted or [], error_message=error, **context())


@v2_bp.post("/bulk/save")
def bulk_save():
    season = writable()
    validate_posted_season(season)
    form = SaveV2PlanForm()
    if not form.validate_on_submit():
        abort(400)
    ids = _bulk_ids(request.form.getlist("field_ids"))
    # Acquire locks in stable order, shared with the single-field editor.
    (db.session.query(FieldSeason.id).filter(FieldSeason.season_id == season.id,
        FieldSeason.field_id.in_(ids)).order_by(FieldSeason.id).with_for_update().all())
    rows = _bulk_records(season, ids)
    submitted = None
    try:
        submitted = _parse_payload()
        create_plans_from_template(season=season, records=rows,
                                   operations=submitted, ready_status=READY)
        db.session.commit()
    except (OperationValidationError, IntegrityError, ValueError) as error:
        db.session.rollback()
        message = str(error) if not isinstance(error, IntegrityError) else "Конфлікт даних. Оновіть вибір полів."
        return _bulk_editor(season, ids, form, submitted, message)
    flash(f"Створено {len(ids)} готових технологічних планів.", "success")
    return redirect(url_for("plans.hub"))


@v2_bp.route("/field/<int:field_id>", methods=["GET", "POST"])
def field_builder(field_id):
    season = writable() if request.method == "POST" else current()
    record = _season_record(field_id, season)
    if request.method == "POST":
        # Serialize competing submissions for the same seasonal field.
        # A unique (season_id, field_id) constraint is installed during the
        # reviewed PG migration as a second layer of protection.
        db.session.query(FieldSeason.id).filter(
            FieldSeason.id == record.id
        ).with_for_update().one()
    query = Plan.query.filter_by(field_id=field_id, season_id=season.id)
    if request.method == "POST":
        query = query.with_for_update()
    plan = query.first()
    if plan is not None and plan.status not in (DRAFT, READY):
        abort(409, description="Для цього поля вже є план старого формату.")
    if plan is not None and plan.is_approved:
        abort(409, description="Затверджений план не можна редагувати.")
    form = SaveV2PlanForm()
    error_message = None
    submitted = None

    if request.method == "POST":
        validate_posted_season(season)
        if not form.validate_on_submit():
            abort(400, description="Не пройшла перевірка захисту форми. Оновіть сторінку.")
        try:
            submitted = _parse_payload()
            # Guard against creation race on the seasonal field. The normal
            # V2 preview uses SQLite; PostgreSQL activation requires separate
            # migration and concurrency review.
            if plan is None:
                plan = Plan(
                    field_id=record.field_id, season_id=season.id,
                    status=READY, is_approved=False,
                )
                db.session.add(plan)
                db.session.flush()
            replace_plan_operations(plan_id=plan.id, operations=submitted)
            plan.status = READY
            db.session.commit()
            flash("Технологічний план збережено в готових.", "success")
            return redirect(url_for("plans.hub"))
        except (OperationValidationError, IntegrityError, ValueError) as error:
            db.session.rollback()
            error_message = str(error) if not isinstance(error, IntegrityError) else (
                "Конфлікт даних. Оновіть сторінку і повторіть дію."
            )
            # Never expose raw SQL errors to the user.
            plan = Plan.query.filter_by(
                field_id=field_id, season_id=season.id
            ).first()

    types = TreatmentType.query.order_by(TreatmentType.name).all()
    return render_template(
        "v2_builder/editor.html", form=form, record=record,
        field=record.field, plan=plan,
        treatment_types=types,
        initial_payload=submitted if submitted is not None else (
            _plan_to_payload(plan) if plan is not None else []
        ),
        error_message=error_message,
        **context(),
    )


def _existing_v2_for_action(plan_id):
    """Lock and validate current-season V2 plan, excluding all legacy rows."""
    plan = Plan.query.filter_by(
        id=plan_id, season_id=current().id
    ).populate_existing().with_for_update().first_or_404()
    if plan.status not in (DRAFT, READY):
        abort(409, description="Це не план нового формату.")
    # No plan can be approved when a legacy treatment row is present.
    if plan.treatments:
        abort(409, description="План містить рядки старого формату.")
    return plan


def _existing_v2_batch_for_action(season, ids, *, load_operations=False):
    """Lock all requested plans in ID order before any mutation.

    Select-in loading avoids per-plan relationship queries while preserving
    legacy-row rejection and ORM cascades on deletion.
    """
    options = [selectinload(Plan.treatments)]
    if load_operations:
        options.append(selectinload(Plan.operations).selectinload(PlanOperation.materials))
    plans = (Plan.query.options(*options).filter(
        Plan.season_id == season.id, Plan.id.in_(ids)
    ).order_by(Plan.id).populate_existing().with_for_update().all())
    if len(plans) != len(ids):
        abort(404)
    if any(p.status not in (DRAFT, READY) for p in plans):
        abort(409, description="Це не план нового формату.")
    if any(p.treatments for p in plans):
        abort(409, description="План містить рядки старого формату.")
    return plans


def _verify_transition(*, admin=False):
    """POST, matching active open season, CSRF and admin when required."""
    from modules.plans.security import verify_plan_action
    return verify_plan_action(admin=admin)


def _render_status_dashboard(stage):
    season = current()
    records = (FieldSeason.query.options(
        joinedload(FieldSeason.field), joinedload(FieldSeason.company),
        joinedload(FieldSeason.cluster),
        selectinload(FieldSeason.plantings).joinedload(FieldPlanting.culture))
        .filter_by(season_id=season.id).all())
    plans = {p.field_id: p for p in season_plan_query(season, "all")
             .filter(Plan.status == READY).all()}
    groups = {}
    for record in sorted(records, key=lambda x: (
            x.cluster.name.casefold(), x.cluster_id,
            x.company.name.casefold(), x.company_id, x.field.name.casefold(), x.field_id)):
        group = groups.setdefault((record.cluster_id, record.company_id), {
            "id": f"{record.cluster_id}-{record.company_id}",
            "cluster_id": record.cluster_id, "cluster": record.cluster.name,
            "company_id": record.company_id, "company": record.company.name,
            "fields": [], "entries": []})
        plan = plans.get(record.field_id)
        cultures = sorted({(p.culture_id, p.culture.name) for p in record.plantings})
        state = ("approved" if plan.is_approved else "ready") if plan else "none"
        group["fields"].append({
            "id": record.field_id, "state": state,
            "cultures": [{"id": key, "name": name} for key, name in cultures],
        })
        if state == stage:
            group["entries"].append({"plan": plan, "record": record,
                                   "culture": ", ".join(name for _, name in cultures) or "—"})
    field_ids = {record.field_id for record in records}
    return render_template(
        "v2_builder/ready_dashboard.html", groups=list(groups.values()), stage=stage,
        orphan_rows=[{"plan": plan} for plan in sorted(
            plans.values(), key=lambda p: (p.created_at.isoformat() if p.created_at else "", p.id), reverse=True)
            if plan.field_id not in field_ids and plan_stage(plan) == stage],
        action_form=SaveV2PlanForm(), **context(),
    )


@v2_bp.get("/ready")
def ready_list():
    return _render_status_dashboard("ready")


@v2_bp.post("/ready/bulk")
def ready_bulk_action():
    season = _verify_transition(admin=True)
    action = request.form.get("action")
    if action not in ("approve", "delete"):
        abort(400, description="Невідома масова дія.")
    raw = request.form.getlist("plan_ids")
    try:
        ids = sorted({int(value) for value in raw})
    except (TypeError, ValueError):
        abort(400, description="Некоректний перелік планів.")
    if not ids or len(raw) > 5000 or ids[0] <= 0:
        abort(400, description="Оберіть готові плани.")
    # Lock in stable order and validate the complete selection before any write.
    plans = _existing_v2_batch_for_action(season, ids, load_operations=True)
    if any(p.status != READY or p.is_approved or
           (action == "approve" and not p.operations) for p in plans):
        abort(409, description="Один або декілька планів більше не доступні для цієї дії.")
    try:
        for plan in plans:
            if action == "approve":
                plan.is_approved = True
            else:
                db.session.delete(plan)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        abort(409, description="Не вдалося виконати масову дію. Жоден план не змінено.")
    flash(f"{'Затверджено' if action == 'approve' else 'Видалено'} планів: {len(ids)}.", "success")
    return redirect(url_for("v2_builder.ready_list"))


@v2_bp.get("/approved")
def approved_list():
    return _render_status_dashboard("approved")


@v2_bp.post("/approved/bulk")
def approved_bulk_action():
    season = _verify_transition(admin=True)
    if request.form.get("action") != "unlock":
        abort(400, description="Невідома масова дія.")
    raw = request.form.getlist("plan_ids")
    if not raw or len(raw) > 5000:
        abort(400, description="Оберіть затверджені плани.")
    try:
        ids = sorted({int(value) for value in raw})
    except (TypeError, ValueError):
        abort(400, description="Некоректний перелік планів.")
    if ids[0] <= 0:
        abort(400, description="Некоректний перелік планів.")
    # Lock in deterministic order; validate every plan before any mutation.
    plans = _existing_v2_batch_for_action(season, ids)
    if any(p.status != READY or not p.is_approved for p in plans):
        abort(409, description="Один або декілька планів не затверджені.")
    try:
        for plan in plans:
            plan.is_approved = False
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        abort(409, description="Не вдалося розблокувати плани. Жоден план не змінено.")
    flash(f"Дозволено редагування {len(ids)} планів. Плани повернено до готових.", "success")
    return redirect(url_for("v2_builder.approved_list"))


@v2_bp.get("/plan/<int:plan_id>")
def plan_view(plan_id):
    season = current()
    plan = plan_with_operations(season, plan_id)
    label = field_info(plan)
    if label is None:
        abort(409, description="Структура поля на вибраний сезон відсутня.")
    return render_template(
        "v2_builder/view.html",
        plan=plan, label=label, stage=plan_stage(plan),
        action_form=SaveV2PlanForm(), **context(),
    )


@v2_bp.post("/plan/<int:plan_id>/submit")
def submit_for_approval(plan_id):
    _verify_transition()
    plan = _existing_v2_for_action(plan_id)
    if plan.status != DRAFT or plan.is_approved or not plan.operations:
        abort(409, description="Лише заповнену чернетку можна передати до готових.")
    plan.status = READY
    db.session.commit()
    flash("План передано до готових.", "success")
    return redirect(url_for("v2_builder.plan_view", plan_id=plan.id))


@v2_bp.post("/plan/<int:plan_id>/return-to-draft")
def return_to_draft(plan_id):
    _verify_transition()
    plan = _existing_v2_for_action(plan_id)
    if plan.status != READY or plan.is_approved:
        abort(409, description="До чернеток можна повернути лише незатверджений план.")
    # Compatibility with older clients: open the editor without changing status.
    return redirect(url_for("v2_builder.field_builder", field_id=plan.field_id))


@v2_bp.post("/plan/<int:plan_id>/approve")
def approve(plan_id):
    _verify_transition(admin=True)
    plan = _existing_v2_for_action(plan_id)
    if plan.status != READY or plan.is_approved or not plan.operations:
        abort(409, description="Затверджувати можна лише готовий план.")
    plan.is_approved = True
    db.session.commit()
    flash("Технологічний план затверджено.", "success")
    if request.form.get("from_list") == "1":
        return redirect(url_for("v2_builder.ready_list"))
    return redirect(url_for("v2_builder.plan_view", plan_id=plan.id))


@v2_bp.post("/plan/<int:plan_id>/unlock")
def unlock(plan_id):
    _verify_transition(admin=True)
    plan = _existing_v2_for_action(plan_id)
    if plan.status != READY or not plan.is_approved:
        abort(409, description="План не затверджений.")
    plan.is_approved = False
    db.session.commit()
    flash("План розблоковано та повернено до готових.", "warning")
    if request.form.get("from_list") == "1":
        return redirect(url_for("v2_builder.approved_list"))
    return redirect(url_for("v2_builder.plan_view", plan_id=plan.id))


@v2_bp.post("/plan/<int:plan_id>/delete")
def delete_plan(plan_id):
    _verify_transition(admin=True)
    plan = _existing_v2_for_action(plan_id)
    if plan.status != READY or plan.is_approved:
        abort(409, description="Видаляти можна лише готовий незатверджений план.")
    # ORM delete-orphan cascades remove operations and materials atomically;
    # database FK constraints independently guard dependent records.
    try:
        db.session.delete(plan)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        abort(409, description="План має пов’язані записи і не може бути видалений.")
    flash("План видалено. Поле повернено до списку нових планів.", "success")
    return redirect(url_for("v2_builder.ready_list"))


@v2_bp.get("/plan/<int:plan_id>/pdf")
def export_plan_pdf(plan_id):
    season = current()
    plan = plan_with_operations(season, plan_id)
    label = field_info(plan)
    if label is None:
        abort(409, description="Структура поля на вибраний сезон відсутня.")
    return plan_pdf(plan, label)


def _summary_filters():
    stage = (request.args.get("stage") or "approved").strip()
    if stage not in STAGE_OPTIONS:
        abort(400, description="Невідомий стан плану.")
    company = request.args.get("company_id", type=int)
    culture = request.args.get("culture_id", type=int)
    for raw, value in (("company_id", company), ("culture_id", culture)):
        if request.args.get(raw) and (value is None or value < 1):
            abort(400, description=f"Некоректний параметр {raw}.")
    manufacturer = (request.args.get("manufacturer") or "").strip()
    if len(manufacturer) > 200:
        abort(400, description="Некоректний параметр виробника.")
    return stage, company, culture, manufacturer


def _v2_summary_content():
    season = current()
    stage, company_id, culture_id, manufacturer = _summary_filters()

    breakdown = summary_company_breakdown(
        season, stage=stage, culture_id=culture_id
    )
    # Show only companies with at least one planned material in this
    # season, stage and culture. Do not include empty field-season entries.
    company_names = {
        item["company_id"]: item["company_name"]
        for entries in breakdown.values() for item in entries
    }
    companies = [
        {"id": ident, "name": name}
        for ident, name in sorted(company_names.items(),
                                 key=lambda entry: (entry[1].casefold(), entry[0]))
    ]

    rows = summary_rows(
        season, stage=stage, company_id=company_id, culture_id=culture_id,
        company_breakdown=breakdown,
    )
    # Manufacturer facets are derived from real aggregated materials, not
    # every manufacturer in the reference dictionaries.
    manufacturers = sorted(
        {row["manufacturer_name"] for row in rows},
        key=str.casefold,
    )
    if manufacturer:
        rows = [row for row in rows if row["manufacturer_name"] == manufacturer]


    # Culture choices also depend on plans carrying materials (rather than
    # all field records). Preserve any explicitly selected culture.
    cultures = (
        Culture.query.filter(
            Culture.id.in_(
                db.session.query(FieldPlanting.culture_id)
                .join(FieldSeason, FieldPlanting.field_season_id == FieldSeason.id)
                .join(Plan, (Plan.field_id == FieldSeason.field_id) &
                            (Plan.season_id == FieldSeason.season_id))
                .join(PlanOperation, PlanOperation.plan_id == Plan.id)
                .join(PlanMaterial, PlanMaterial.operation_id == PlanOperation.id)
                .filter(Plan.season_id == season.id,
                        Plan.status.in_((DRAFT, READY)))
            )
        ).order_by(Culture.name).all()
    )
    return {
        "season": season, "stage": stage, "rows": rows,
        "company_id": company_id, "culture_id": culture_id,
        "manufacturer": manufacturer,
        "manufacturers": manufacturers,
        "companies": companies, "cultures": cultures,
    }


@v2_bp.get("/summary")
def summary():
    data = _v2_summary_content()
    return render_template(
        "v2_builder/summary.html", **data,
        **{key: value for key, value in context().items() if key not in data}
    )


@v2_bp.get("/summary/pdf")
def export_summary_pdf():
    data = _v2_summary_content()
    company = next((x["name"] for x in data["companies"]
                    if x["id"] == data["company_id"]), None)
    culture = next((x.name for x in data["cultures"]
                    if x.id == data["culture_id"]), None)
    # One-based indexes reflect the server-rendered order of filtered rows.
    # When omitted, PDF shows the collapsed table exactly as the initial UI.
    import re
    expanded_raw = request.args.get("expanded", "")
    if len(expanded_raw) > 5000 or (expanded_raw and not re.fullmatch(r"[1-9][0-9]*(?:,[1-9][0-9]*)*", expanded_raw)):
        abort(400, description="Некоректний перелік розгорнутих ТМЦ.")
    expanded = set(int(index) for index in expanded_raw.split(",") if index)
    if any(index > len(data["rows"]) for index in expanded):
        abort(400, description="Вибраної позиції ТМЦ у зведенні немає.")
    return summary_pdf(
        season=data["season"], stage=data["stage"],
        rows=data["rows"], company=company, culture=culture,
        manufacturer=data["manufacturer"] or None,
        expanded=expanded,
    )


# Group corrections of ready plans: preview first, then signed, stale-checked
# transactional application. Only the matched material row is changed.
def _correction_load(season, ids, lock=False):
    plans_query = Plan.query.filter(Plan.season_id == season.id, Plan.id.in_(ids))
    field_ids = [row[0] for row in plans_query.with_entities(Plan.field_id).all()]
    if len(field_ids) != len(ids):
        abort(409, description="Деякі плани вже недоступні в цьому сезоні.")
    records_query = FieldSeason.query.filter(
        FieldSeason.season_id == season.id, FieldSeason.field_id.in_(field_ids))
    if lock:
        records_query.order_by(FieldSeason.id).with_for_update().all()
        plans = _existing_v2_batch_for_action(season, ids, load_operations=True)
    else:
        plans = plans_query.options(
            selectinload(Plan.treatments),
            selectinload(Plan.operations).selectinload(PlanOperation.materials),
        ).order_by(Plan.id).all()
    records = records_query.options(
        joinedload(FieldSeason.field), joinedload(FieldSeason.company),
        selectinload(FieldSeason.plantings).joinedload(FieldPlanting.culture),
    ).populate_existing().all()
    if len(plans) != len(ids) or any(p.status != READY or p.is_approved or p.treatments for p in plans):
        abort(409, description="Обрані плани повинні бути готовими, незатвердженими та нового формату.")
    by_field = {r.field_id: r for r in records}
    if any(p.field_id not in by_field or len(by_field[p.field_id].plantings) != 1 for p in plans):
        abort(409, description="Для кожного плану потрібне поле з однією культурою поточного сезону.")
    return [(p, by_field[p.field_id]) for p in plans]


def _correction_params():
    action = request.form.get("correction_action")
    if action not in ("replace", "rate", "add", "delete"):
        raise OperationValidationError("Оберіть дію.")
    old = (request.form.get("old_key") or "").strip() if action != "add" else ""
    new = (request.form.get("new_key") or "").strip() if action in ("replace", "add") else ""
    raw_type = request.form.get("operation_type") or ""
    try:
        op_type = int(raw_type) if raw_type else None
    except ValueError:
        raise OperationValidationError("Некоректний вид обробітку.") from None
    if op_type is not None and (op_type < 1 or db.session.get(TreatmentType, op_type) is None):
        raise OperationValidationError("Невідомий вид обробітку.")
    rate = (request.form.get("new_rate") or "").strip().replace(",", ".")
    if action == "delete":
        rate = ""
    if (action != "add" and not old) or (action in ("replace", "add") and not new):
        raise OperationValidationError("Оберіть потрібні ТМЦ.")
    if action == "replace" and old == new:
        raise OperationValidationError("Для зміни норми використайте окрему дію.")
    if action == "add" and op_type is None:
        raise OperationValidationError("Для додавання оберіть вид обробітку.")
    if action in ("add", "rate") and not rate:
        raise OperationValidationError("Вкажіть нову норму.")
    if len(old) > 64 or len(new) > 64 or len(rate) > 40:
        raise OperationValidationError("Некоректні параметри коригування.")
    return {"action": action, "old": old, "new": new, "op_type": op_type, "rate": rate}


def _correction_calculate(pairs, params):
    import hashlib
    from modules.materials.registry import resolve_materials
    from modules.plans.operation_service import (
        _decimal, _prepare_materials, MAX_RATE, RATE_PRECISION, MAX_LINES,
    )
    action, old, new, op_type, raw_rate = (
        params[k] for k in ("action", "old", "new", "op_type", "rate"))
    keys = [k for k in (old, new) if k]
    catalog = resolve_materials(keys, include_archived=True)
    target = catalog.get(new) if new else None
    if action in ("replace", "add") and (
            not target or target["is_archived"] or not target["unit_id"] or not target["unit_name"]):
        raise OperationValidationError("Нова ТМЦ відсутня, архівована або без одиниці виміру.")
    if action != "add" and old not in catalog:
        raise OperationValidationError("Поточну ТМЦ не знайдено.")
    if action == "replace" and old.split(":")[0] != new.split(":")[0]:
        raise OperationValidationError("Замінюйте ТМЦ лише в межах одного довідника.")
    chosen_rate = _decimal(raw_rate, max_value=MAX_RATE, precision=RATE_PRECISION,
                           label="нова норма") if raw_rate else None
    if action in ("add", "rate") and chosen_rate is None:
        raise OperationValidationError("Вкажіть нову норму.")
    changes, preview, fingerprint = [], [], []
    for plan, record in pairs:
        row = {"plan_id": plan.id, "field": record.field.name,
               "company": record.company.name, "area": str(record.area),
               "culture": record.plantings[0].culture.name,
               "reason": "", "before": "", "after": "", "operation": ""}
        fingerprint.append([plan.id, record.id, str(record.area),
                            record.plantings[0].culture_id, plan.status, plan.is_approved,
                            [[o.id, o.position, o.treatment_type_id,
                              [[m.id, m.position, m.material_key, m.unit_id,
                                m.material_name_snapshot, m.unit_name_snapshot,
                                str(m.rate), str(m.application_area), str(m.quantity)]
                               for m in o.materials]] for o in plan.operations]])
        operations = [o for o in plan.operations if op_type is None or o.treatment_type_id == op_type]
        matches = [(o, m) for o in operations for m in o.materials if m.material_key == old]
        operation, existing, prepared = None, None, None
        try:
            if action == "add":
                if len(operations) != 1:
                    raise OperationValidationError("Вид обробітку відсутній або повторюється.")
                operation = operations[0]
                if any(m.material_key == new for m in operation.materials):
                    raise OperationValidationError("ТМЦ вже є в операції.")
                if len(operation.materials) >= MAX_LINES:
                    raise OperationValidationError("Досягнуто ліміт рядків операції.")
            else:
                if len(matches) != 1:
                    raise OperationValidationError("ТМЦ не знайдено." if not matches else
                                                   "Кілька збігів — уточніть вид обробітку.")
                operation, existing = matches[0]
                row["before"] = f"{existing.material_name_snapshot}: {format(existing.rate, 'f')} {existing.unit_name_snapshot}/га; {existing.quantity} {existing.unit_name_snapshot}"
            row["operation"] = operation.treatment_type.name
            if action == "replace":
                if any(m.id != existing.id and m.material_key == new for m in operation.materials):
                    raise OperationValidationError("Нова ТМЦ уже є в цій операції.")
                if target["unit_id"] != existing.unit_id and chosen_rate is None:
                    raise OperationValidationError("Інша одиниця виміру — вкажіть нову норму.")
            if action != "delete":
                key = new if action in ("add", "replace") else old
                rate = chosen_rate if chosen_rate is not None else existing.rate
                applied_area = existing.application_area if existing else record.area
                metadata = catalog.get(key)
                if not metadata or metadata["is_archived"]:
                    raise OperationValidationError("ТМЦ архівована.")
                if action == "rate" and metadata["unit_id"] != existing.unit_id:
                    raise OperationValidationError("Одиницю ТМЦ змінено в довіднику — потрібне індивідуальне редагування.")
                prepared = _prepare_materials(
                    [{"material_key": key, "rate": rate, "application_area": applied_area}],
                    Decimal(str(record.area)), lookup=lambda k: catalog.get(k),
                    allow_partial_area=True)[0]
                if action == "rate" and prepared.rate == existing.rate:
                    raise OperationValidationError("Норма вже має таке значення.")
                row["after"] = f"{prepared.material_name_snapshot}: {format(prepared.rate, 'f')} {prepared.unit_name_snapshot}/га; {prepared.quantity} {prepared.unit_name_snapshot}"
            else:
                row["after"] = "Видалити тільки цей рядок ТМЦ"
            changes.append((operation, existing, prepared))
        except OperationValidationError as error:
            row["reason"] = str(error)
        preview.append(row)
    # Include the calculated outcomes and current catalog metadata in the signed
    # preview so a changed rate, area, name, unit, or catalog state invalidates it.
    catalog_snapshot = {key: [meta.get(k) for k in ("source_id", "name", "unit_id", "unit_name", "is_archived")]
                        for key, meta in catalog.items()}
    encoded = json.dumps([params, fingerprint, preview, catalog_snapshot], ensure_ascii=False,
                         sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(encoded.encode("utf-8")).hexdigest()
    return changes, preview, digest


def _correction_serializer():
    from itsdangerous import URLSafeTimedSerializer
    return URLSafeTimedSerializer(current_app.secret_key, salt="anna-ready-correction-v1")


def _correction_form(season, pairs, error=None):
    from modules.materials.registry import resolve_materials
    choices = {}
    rows = []
    types = {}
    for plan, record in pairs:
        keys = set()
        for operation in plan.operations:
            types[operation.treatment_type_id] = operation.treatment_type.name
            for material in operation.materials:
                keys.add(material.material_key)
                choices[material.material_key] = material.material_name_snapshot
        rows.append({"id": plan.id, "field": record.field.name, "company": record.company.name,
                     "culture": record.plantings[0].culture.name, "area": record.area,
                     "keys": sorted(keys)})
    meta = resolve_materials(choices, include_archived=True)
    options = [{"key": key, "label": " · ".join(filter(None, [
        name, meta.get(key, {}).get("manufacturer_name"),
        meta.get(key, {}).get("unit_name"), key]))} for key, name in choices.items()]
    return render_template("v2_builder/bulk_correction.html", form=SaveV2PlanForm(),
                           rows=rows, choices=sorted(options, key=lambda x: x["label"].casefold()),
                           types=sorted(types.items(), key=lambda x: x[1].casefold()),
                           error=error, **context())


@v2_bp.post("/ready/correct/select")
def correction_select():
    season = _verify_transition(admin=True)
    ids = _bulk_ids(request.form.getlist("plan_ids"))
    return _correction_form(season, _correction_load(season, ids))


@v2_bp.post("/ready/correct/preview")
def correction_preview():
    season = _verify_transition(admin=True)
    ids = _bulk_ids(request.form.getlist("plan_ids"))
    pairs = _correction_load(season, ids)
    try:
        params = _correction_params()
        changes, preview, digest = _correction_calculate(pairs, params)
    except OperationValidationError as error:
        return _correction_form(season, pairs, str(error)), 400
    token = _correction_serializer().dumps(
        {"season": season.id, "ids": ids, "params": params, "digest": digest})
    return render_template("v2_builder/bulk_correction.html", form=SaveV2PlanForm(),
                           preview=preview, token=token, change_count=len(changes),
                           changed_area=sum((Decimal(r["area"]) for r in preview if not r["reason"]), Decimal("0")),
                           **context())


@v2_bp.post("/ready/correct/apply")
def correction_apply():
    import hmac
    from itsdangerous import BadSignature
    season = _verify_transition(admin=True)
    if request.form.get("confirmed") != "yes":
        abort(400, description="Підтвердьте попередній перегляд.")
    token = request.form.get("preview_token", "")
    if len(token) > 50000:
        abort(400)
    try:
        data = _correction_serializer().loads(token, max_age=900)
    except BadSignature:
        abort(409, description="Попередній перегляд застарів. Створіть його заново.")
    if data["season"] != season.id:
        abort(409, description="Сезон змінився.")
    ids = _bulk_ids(data["ids"])
    pairs = _correction_load(season, ids, lock=True)
    try:
        changes, preview, digest = _correction_calculate(pairs, data["params"])
        if not hmac.compare_digest(digest, data["digest"]):
            db.session.rollback()
            abort(409, description="Плани або довідники змінилися після перегляду. Повторіть перегляд.")
        if not changes:
            raise OperationValidationError("Немає рядків для коригування.")
        action = data["params"]["action"]
        for operation, old, new in changes:
            if action == "delete":
                db.session.delete(old)
            elif action == "add":
                new.position = max((m.position for m in operation.materials), default=0) + 1
                operation.materials.append(new)
            else:
                if action == "replace":
                    for attr in ("seed_id", "product_id", "fertilizer_id", "biostimulant_id",
                                 "unit_id", "material_name_snapshot", "unit_name_snapshot"):
                        setattr(old, attr, getattr(new, attr))
                old.rate = new.rate
                old.quantity = new.quantity
        db.session.commit()
    except (OperationValidationError, IntegrityError) as error:
        db.session.rollback()
        message = str(error) if isinstance(error, OperationValidationError) else "Конфлікт даних."
        abort(409, description=message)
    current_app.logger.warning("Bulk correction season=%s action=%s plans=%s changed=%s skipped=%s",
                               season.id, action, [r["plan_id"] for r in preview if not r["reason"]],
                               len(changes), len(preview)-len(changes))
    flash(f"Скориговано {len(changes)} планів. Пропущено: {len(preview)-len(changes)}.", "success")
    return redirect(url_for("v2_builder.ready_list"))
