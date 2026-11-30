"""Phase-3 domain layer for future technology plan operations.

Not routed to HTTP in phase 3. Callers must own the transaction and commit.
No updates to the legacy 'treatments' table. No guessed matches between
legacy rows and new grouped operations.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from extensions import db
from modules.materials.registry import resolve_material
from modules.plans.models import Plan
from modules.plans.operation_models import PlanOperation, PlanMaterial
from modules.reference.fields.season_models import FieldSeason
from modules.reference.treatment_types.models import TreatmentType

RATE_PRECISION = Decimal("0.000001")
QUANTITY_PRECISION = Decimal("0.001")
MAX_RATE = Decimal("1000000")
MAX_QUANTITY = Decimal("1000000000000")
MAX_LINES = 200
MAX_OPERATIONS = 300


class OperationValidationError(ValueError):
    """A planning business rule failed; no new objects have been committed."""


def _decimal(value, *, max_value, precision, label):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or not 0 < number <= max_value:
            raise InvalidOperation()
        # Avoid silently rounding down rate inputs that require higher precision.
        rounded = number.quantize(precision, rounding=ROUND_HALF_UP)
        if rounded != number or rounded <= 0:
            raise InvalidOperation()
        return rounded
    except (ValueError, TypeError, InvalidOperation):
        raise OperationValidationError(f"Некоректне значення: {label}.") from None


def _editable_plan(plan_id):
    plan = Plan.query.filter_by(id=plan_id).with_for_update().first()
    if plan is None:
        raise OperationValidationError("План не знайдено.")
    if plan.is_approved:
        raise OperationValidationError("Затверджений план не можна редагувати.")
    if plan.season is None or plan.season.is_closed:
        raise OperationValidationError("План належить закритому або відсутньому сезону.")
    # Never mix legacy flat rows with the grouped model. Conversion is a
    # separate, audited migration after backup (not part of phase 3).
    if plan.treatments:
        raise OperationValidationError(
            "План містить старі обробітки. Спочатку потрібна перевірена міграція."
        )
    return plan


def _hectares(plan):
    field_season = FieldSeason.query.filter_by(
        season_id=plan.season_id, field_id=plan.field_id
    ).with_for_update().first()
    if field_season is None or len(field_season.plantings) != 1:
        raise OperationValidationError(
            "Поле повинно мати рівно одну культуру в структурі сезону."
        )
    return _decimal(
        field_season.area, max_value=Decimal("10000000000"),
        precision=Decimal("0.01"), label="площа поля"
    )


def _prepare_materials(items, hectares):
    if not isinstance(items, (list, tuple)) or len(items) > MAX_LINES:
        raise OperationValidationError(
            f"Для однієї операції можна задати до {MAX_LINES} ТМЦ."
        )
    prepared = []
    for index, raw in enumerate(items, start=1):
        if not isinstance(raw, dict):
            raise OperationValidationError("Некоректний рядок ТМЦ.")
        material = resolve_material(raw.get("material_key"))
        if not material:
            raise OperationValidationError("ТМЦ не знайдена або архівована.")
        if not material["unit_id"] or not material["unit_name"]:
            raise OperationValidationError(
                "Для ТМЦ необхідно заповнити одиницю виміру в її довіднику."
            )
        rate = _decimal(
            raw.get("rate"), max_value=MAX_RATE,
            precision=RATE_PRECISION, label="норма ТМЦ"
        )
        quantity = (hectares * rate).quantize(
            QUANTITY_PRECISION, rounding=ROUND_HALF_UP
        )
        if not 0 < quantity <= MAX_QUANTITY:
            raise OperationValidationError("Розрахована потреба виходить за межі.")
        source = material["source"]
        if source not in ("seed", "product"):
            raise OperationValidationError("Тип ТМЦ не підтримується.")
        prepared.append(PlanMaterial(
            position=index,
            seed_id=material["source_id"] if source == "seed" else None,
            product_id=material["source_id"] if source == "product" else None,
            unit_id=material["unit_id"],
            material_name_snapshot=material["name"],
            unit_name_snapshot=material["unit_name"],
            rate=rate,
            quantity=quantity,
        ))
    return prepared


def append_operation(*, plan_id, treatment_type_id, items=None):
    """Append one ordered execution; materials may be empty.

    Validates existing season/crop, active source IDs, units, and each decimal
    rate. Nothing is committed here. A future POST route must validate CSRF,
    the requested season and permissions BEFORE invoking this service.
    """
    plan = _editable_plan(plan_id)
    if db.session.get(TreatmentType, treatment_type_id) is None:
        raise OperationValidationError("Невідомий вид обробітку.")
    operations = (
        PlanOperation.query.filter_by(plan_id=plan.id)
        .order_by(PlanOperation.position).with_for_update().all()
    )
    if len(operations) >= MAX_OPERATIONS:
        raise OperationValidationError("Перевищено максимальну кількість операцій.")
    hectares = _hectares(plan)
    lines = _prepare_materials(items if items is not None else [], hectares)
    next_position = operations[-1].position + 1 if operations else 1
    operation = PlanOperation(
        plan_id=plan.id, treatment_type_id=treatment_type_id,
        position=next_position
    )
    operation.materials.extend(lines)
    db.session.add(operation)
    db.session.flush()
    return operation


def reorder_operations(*, plan_id, ordered_operation_ids):
    """Atomically reorder all operations of a plan without uniqueness clashes.

    Uses temporary positive positions and two flushes; caller commits.
    Only an exact permutation of a plan's own operation IDs is accepted.
    """
    plan = _editable_plan(plan_id)
    current = (
        PlanOperation.query.filter_by(plan_id=plan.id)
        .order_by(PlanOperation.position).with_for_update().all()
    )
    ids = [item.id for item in current]
    if (not isinstance(ordered_operation_ids, (list, tuple))
            or len(ordered_operation_ids) != len(ids)
            or len(set(ordered_operation_ids)) != len(ids)
            or set(ordered_operation_ids) != set(ids)):
        raise OperationValidationError("Необхідно передати всі операції плану без повторів.")
    by_id = {operation.id: operation for operation in current}
    # The table enforces uniqueness for every intermediate SQL UPDATE as well.
    temporary_start = max((item.position for item in current), default=0) + 1
    for offset, operation_id in enumerate(ordered_operation_ids):
        by_id[operation_id].position = temporary_start + offset
    db.session.flush()
    for position, operation_id in enumerate(ordered_operation_ids, start=1):
        by_id[operation_id].position = position
    db.session.flush()
    return [by_id[key] for key in ordered_operation_ids]


def replace_plan_operations(*, plan_id, operations):
    """Validate and replace all grouped operations atomically in caller's transaction.

    Only the V2 preview builder uses this in phase 4. All source lookup,
    seasonal area, type and quantity checks finish BEFORE old rows are touched.
    An exception from the final flush must be handled by db.session.rollback()
    at the route boundary. Legacy treatments are always preserved and cannot
    be silently converted or mixed.
    """
    plan = _editable_plan(plan_id)
    if (not isinstance(operations, list)
            or not 1 <= len(operations) <= MAX_OPERATIONS):
        raise OperationValidationError(
            "План має містити від 1 до 300 технологічних операцій."
        )
    hectares = _hectares(plan)
    prepared = []
    for position, raw in enumerate(operations, start=1):
        if not isinstance(raw, dict):
            raise OperationValidationError("Некоректний опис технологічної операції.")
        type_id = raw.get("treatment_type_id")
        if type(type_id) is not int or type_id < 1:
            raise OperationValidationError("Оберіть вид обробітку з довідника.")
        if db.session.get(TreatmentType, type_id) is None:
            raise OperationValidationError("Невідомий вид обробітку.")
        lines = raw.get("materials")
        if not isinstance(lines, list):
            raise OperationValidationError("Некоректний перелік ТМЦ операції.")
        prepared.append((position, type_id, _prepare_materials(lines, hectares)))

    # All business checks succeeded. Replace within one enclosing transaction.
    # A two-step delete/insert avoids temporary collisions of unique positions.
    for existing in list(plan.operations):
        db.session.delete(existing)
    db.session.flush()
    for position, type_id, lines in prepared:
        item = PlanOperation(
            plan_id=plan.id, position=position, treatment_type_id=type_id
        )
        item.materials.extend(lines)
        db.session.add(item)
    db.session.flush()
    return plan
