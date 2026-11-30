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
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload, joinedload

from extensions import db
from modules.plans.models import Plan
from modules.plans.operation_models import PlanOperation, PlanMaterial
from modules.plans.operation_service import (
    OperationValidationError, replace_plan_operations,
)
from modules.plans.season import (
    context, current, validate_posted_season, writable,
)
from modules.reference.fields.season_models import FieldSeason, FieldPlanting
from modules.reference.treatment_types.models import TreatmentType


v2_bp = Blueprint(
    "v2_builder", __name__, url_prefix="/v2/plans",
    template_folder="templates",
)


class SaveV2PlanForm(FlaskForm):
    """Flask-WTF CSRF for every write, including the test preview."""


@v2_bp.before_request
def require_isolated_preview():
    if not current_app.config.get("AGROERP_V2_PREVIEW"):
        abort(404)
    if db.engine.dialect.name != "sqlite":
        abort(503, description="V2 builder is enabled only on isolated SQLite preview.")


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
                    "unit_name": material.unit_name_snapshot,
                    "unit_id": material.unit_id,
                    "rate": str(material.rate),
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


@v2_bp.get("/")
def index():
    season = current()
    rows = (
        FieldSeason.query.options(
            joinedload(FieldSeason.field),
            joinedload(FieldSeason.company),
            selectinload(FieldSeason.plantings).joinedload(FieldPlanting.culture),
        ).filter_by(season_id=season.id)
        .order_by(FieldSeason.company_id, FieldSeason.field_id).all()
    )
    plans = {
        plan.field_id: plan
        for plan in Plan.query.filter_by(season_id=season.id).all()
    }
    return render_template(
        "v2_builder/index.html",
        rows=[row for row in rows if len(row.plantings) == 1],
        plans=plans, **context(),
    )


@v2_bp.route("/field/<int:field_id>", methods=["GET", "POST"])
def field_builder(field_id):
    season = writable() if request.method == "POST" else current()
    record = _season_record(field_id, season)
    plan = Plan.query.filter_by(
        field_id=field_id, season_id=season.id
    ).first()
    if plan is not None and plan.status != "чернетка_v2":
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
                    status="чернетка_v2", is_approved=False,
                )
                db.session.add(plan)
                db.session.flush()
            replace_plan_operations(plan_id=plan.id, operations=submitted)
            db.session.commit()
            flash("Технологічний план збережено.", "success")
            return redirect(url_for("v2_builder.field_builder", field_id=field_id))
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
