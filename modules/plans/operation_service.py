"""Phase-3 domain layer for future technology plan operations.

Not routed to HTTP in phase 3. Callers must own the transaction and commit.
No updates to the legacy 'treatments' table. No guessed matches between
legacy rows and new grouped operations.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from extensions import db
from modules.materials.registry import resolve_material, resolve_materials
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


def _prepare_materials(items, hectares, *, lookup=resolve_material, allow_partial_area=False):
    if not isinstance(items, (list, tuple)) or len(items) > MAX_LINES:
        raise OperationValidationError(
            f"Для однієї операції можна задати до {MAX_LINES} ТМЦ."
        )
    prepared = []
    for index, raw in enumerate(items, start=1):
        if not isinstance(raw, dict):
            raise OperationValidationError("Некоректний рядок ТМЦ.")
        material = lookup(raw.get("material_key"))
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
        # Single-field editing may override the applied area per material.
        # Bulk templates always use the full area of each target field.
        if allow_partial_area:
            applied_area = _decimal(
                raw.get("application_area", hectares),
                max_value=Decimal("10000000000"),
                precision=Decimal("0.01"), label="площа застосування"
            )
            if applied_area > hectares:
                raise OperationValidationError(
                    "Площа застосування ТМЦ перевищує площу поля."
                )
        else:
            if raw.get("application_area") not in (None, ""):
                raise OperationValidationError(
                    "Площу застосування у шаблоні змінювати не можна."
                )
            applied_area = hectares
        quantity = (applied_area * rate).quantize(
            QUANTITY_PRECISION, rounding=ROUND_HALF_UP
        )
        if not 0 < quantity <= MAX_QUANTITY:
            raise OperationValidationError("Розрахована потреба виходить за межі.")
        source = material["source"]
        if source not in ("seed", "product", "fertilizer", "biostimulant"):
            raise OperationValidationError("Тип ТМЦ не підтримується.")
        prepared.append(PlanMaterial(
            position=index,
            seed_id=material["source_id"] if source == "seed" else None,
            product_id=material["source_id"] if source == "product" else None,
            fertilizer_id=material["source_id"] if source == "fertilizer" else None,
            biostimulant_id=material["source_id"] if source == "biostimulant" else None,
            unit_id=material["unit_id"],
            material_name_snapshot=material["name"],
            unit_name_snapshot=material["unit_name"],
            rate=rate,
            application_area=applied_area,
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
    lines = _prepare_materials(items if items is not None else [], hectares, allow_partial_area=True)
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
    """Validate and save a grouped plan, preserving stable operation/TMC IDs.

    IDs submitted by a client are NEVER trusted without checking membership
    in the plan and in their original operation. New entries omit `id`.
    Every source, rate, field area and unit is re-validated before any writes.
    All changes share caller's transaction: on error the route MUST rollback.

    Existing rows move to temporary unique positions before reordering, so
    SQLite and PostgreSQL unique constraints cannot clash mid-update.
    """
    plan = _editable_plan(plan_id)
    if not isinstance(operations, list) or not 1 <= len(operations) <= MAX_OPERATIONS:
        raise OperationValidationError(
            "План має містити від 1 до 300 технологічних операцій."
        )
    hectares = _hectares(plan)
    old_ops = list(plan.operations)
    by_id = {operation.id: operation for operation in old_ops}
    old_materials = {
        operation.id: {material.id: material for material in operation.materials}
        for operation in old_ops
    }

    prepared = []
    used_op_ids = set()
    for position, raw in enumerate(operations, start=1):
        if not isinstance(raw, dict):
            raise OperationValidationError("Некоректний опис технологічної операції.")
        type_id = raw.get("treatment_type_id")
        if type(type_id) is not int or type_id < 1:
            raise OperationValidationError("Оберіть вид обробітку з довідника.")
        if db.session.get(TreatmentType, type_id) is None:
            raise OperationValidationError("Невідомий вид обробітку.")

        op_id = raw.get("id")
        if op_id is not None:
            if type(op_id) is not int or op_id not in by_id or op_id in used_op_ids:
                raise OperationValidationError("Операція не належить цьому плану.")
            used_op_ids.add(op_id)
        material_payload = raw.get("materials")
        if not isinstance(material_payload, list):
            raise OperationValidationError("Некоректний перелік ТМЦ операції.")
        lines = _prepare_materials(material_payload, hectares, allow_partial_area=True)
        used_material_ids = set()
        material_pairs = []
        for info, line in zip(material_payload, lines):
            material_id = info.get("id")
            if material_id is not None:
                if (op_id is None or type(material_id) is not int
                        or material_id not in old_materials[op_id]
                        or material_id in used_material_ids):
                    raise OperationValidationError(
                        "Рядок ТМЦ не належить вибраній операції."
                    )
                used_material_ids.add(material_id)
            material_pairs.append((material_id, line))
        prepared.append((position, type_id, op_id, material_pairs))

    # Every business/authorization/source check has completed. From here
    # any failure is rolled back as one transaction by the caller.
    op_temp_start = max([0, len(old_ops), len(prepared)] +
                        [o.position for o in old_ops]) + 1
    for offset, operation in enumerate(old_ops):
        operation.position = op_temp_start + offset
        # Shift all original material positions out of the target 1..N range.
        rows = list(operation.materials)
        mat_temp_start = max([0, len(rows)] + [r.position for r in rows]) + 1
        for material_offset, material in enumerate(rows):
            material.position = mat_temp_start + material_offset
    db.session.flush()

    for operation in old_ops:
        if operation.id not in used_op_ids:
            db.session.delete(operation)
        else:
            keep_ids = {
                material_id
                for _, _, row_op_id, pairs in prepared
                if row_op_id == operation.id
                for material_id, _ in pairs
                if material_id is not None
            }
            for material in list(operation.materials):
                if material.id not in keep_ids:
                    db.session.delete(material)
    db.session.flush()

    result = []
    for position, type_id, op_id, pairs in prepared:
        if op_id is None:
            operation = PlanOperation(
                plan_id=plan.id, treatment_type_id=type_id, position=position
            )
            db.session.add(operation)
        else:
            operation = by_id[op_id]
            operation.position = position
            operation.treatment_type_id = type_id
        for material_position, (material_id, line) in enumerate(pairs, start=1):
            if material_id is None:
                line.position = material_position
                operation.materials.append(line)
            else:
                old = old_materials[op_id][material_id]
                old_source_key = old.material_key
                old.position = material_position
                old.seed_id = line.seed_id
                old.product_id = line.product_id
                old.fertilizer_id = line.fertilizer_id
                old.biostimulant_id = line.biostimulant_id
                old.unit_id = line.unit_id
                old.rate = line.rate
                old.application_area = line.application_area
                old.quantity = line.quantity
                # Retain original audit labels for unchanged source ID.
                if old_source_key != line.material_key:
                    old.material_name_snapshot = line.material_name_snapshot
                    old.unit_name_snapshot = line.unit_name_snapshot
        result.append(operation)
    db.session.flush()
    return result



def create_plans_from_template(*, season, records, operations, ready_status):
    """Create new plans from one validated template and locked seasonal rows.

    The route owns the transaction and must lock all selected FieldSeason rows,
    verify they are unplanned, and validate CSRF before calling. No existing
    operation/material ID can be accepted in a new template. Directory lookups
    are request-local, never cached across requests.
    """
    if season.is_closed or not records:
        raise OperationValidationError("Сезон закритий або поля не обрано.")
    if not isinstance(operations, list) or not 1 <= len(operations) <= MAX_OPERATIONS:
        raise OperationValidationError("План має містити від 1 до 300 технологічних операцій.")
    template = []
    keys = []
    types = set()
    for position, raw in enumerate(operations, start=1):
        if not isinstance(raw, dict) or raw.get("id") is not None:
            raise OperationValidationError("Некоректний опис нової операції.")
        type_id = raw.get("treatment_type_id")
        if type(type_id) is not int or type_id < 1:
            raise OperationValidationError("Оберіть вид обробітку з довідника.")
        items = raw.get("materials")
        if not isinstance(items, list) or len(items) > MAX_LINES:
            raise OperationValidationError("Некоректний перелік ТМЦ операції.")
        for item in items:
            if not isinstance(item, dict) or item.get("id") is not None:
                raise OperationValidationError("Некоректний новий рядок ТМЦ.")
            keys.append(item.get("material_key"))
        types.add(type_id)
        template.append((position, type_id, items))
    available_types = {row[0] for row in db.session.query(TreatmentType.id)
                       .filter(TreatmentType.id.in_(types)).all()}
    if types != available_types:
        raise OperationValidationError("Невідомий вид обробітку.")
    metadata = resolve_materials(keys)

    def lookup(key):
        return metadata.get(key) if isinstance(key, str) else None

    if (any(record.season_id != season.id or len(record.plantings) != 1
            for record in records) or
            len({record.plantings[0].culture_id for record in records}) != 1 or
            len({record.field_id for record in records}) != len(records)):
        raise OperationValidationError("Оберіть різні поля однієї культури поточного сезону.")
    areas = [_decimal(record.area, max_value=Decimal("10000000000"),
                      precision=Decimal("0.01"), label="площа поля")
             for record in records]
    # Bound the number of pending ORM objects. All flushes are in the
    # same transaction: any late validation/DB failure rolls everything back.
    pending = 0
    for record, hectares in zip(records, areas):
        plan = Plan(field_id=record.field_id, season_id=season.id,
                    status=ready_status, is_approved=False)
        for position, type_id, items in template:
            operation = PlanOperation(treatment_type_id=type_id, position=position)
            operation.materials.extend(_prepare_materials(items, hectares, lookup=lookup))
            plan.operations.append(operation)
            pending += 1 + len(items)
        db.session.add(plan)
        pending += 1
        if pending >= 2000:
            db.session.flush()
            pending = 0
