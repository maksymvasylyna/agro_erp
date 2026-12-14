"""V2-only grouped plan reporting. Keep legacy summaries and purchases untouched.

Aggregations are one row per typed material + canonical unit, across exactly
one requested harvest season and optional seasonal company/crop filters. The
query never joins FieldPlanting directly to PlanMaterial, so multiple crop
allocations cannot multiply material quantities.
"""
from decimal import Decimal, ROUND_HALF_UP, ROUND_CEILING, InvalidOperation
import re
from modules.materials.registry import resolve_materials

from sqlalchemy import and_, case, func
from sqlalchemy.orm import joinedload, selectinload

from extensions import db
from modules.plans.models import Plan
from modules.plans.operation_models import PlanOperation, PlanMaterial
from modules.reference.fields.season_models import FieldSeason, FieldPlanting
from modules.reference.products.models import Product
from modules.reference.seeds.models import Seed
from modules.reference.nutrition.models import Fertilizer, Biostimulant
from modules.reference.units.models import Unit

DRAFT = "чернетка_v2"
READY = "готовий_v2"
V2_STATUSES = frozenset({DRAFT, READY})
STAGE_OPTIONS = frozenset({"draft", "ready", "approved", "all"})


def format2(value):
    if value is None:
        return "—"
    return str(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def material_labels(line):
    if line.seed_id is not None:
        source = line.seed
    elif line.product_id is not None:
        source = line.product
    elif line.fertilizer_id is not None:
        source = line.fertilizer
    else:
        source = line.biostimulant
    return {
        "category_name": source.category.name if source and source.category else "—",
        "manufacturer_name": source.manufacturer.name if source and source.manufacturer else "—",
    }


def plan_stage(plan):
    if plan.status != READY and plan.status != DRAFT:
        return None
    return "approved" if plan.is_approved else (
        "ready" if plan.status == READY else "draft"
    )


def stage_label(stage):
    return {
        "draft": "Чернетка", "ready": "Готовий",
        "approved": "Затверджений", "all": "Усі стани"
    }.get(stage, "—")


def stage_filter(query, stage):
    """One stage per plan; 'all' includes each plan exactly once."""
    if stage not in STAGE_OPTIONS:
        raise ValueError("Невідомий статус плану.")
    query = query.filter(Plan.status.in_((DRAFT, READY)))
    if stage == "approved":
        return query.filter(Plan.status == READY, Plan.is_approved.is_(True))
    if stage == "ready":
        return query.filter(Plan.status == READY, Plan.is_approved.is_(False))
    if stage == "draft":
        return query.filter(Plan.status == DRAFT, Plan.is_approved.is_(False))
    return query


def season_plan_query(season, stage="all"):
    return stage_filter(Plan.query.filter(Plan.season_id == season.id), stage)


def plan_with_operations(season, plan_id):
    return (
        Plan.query.options(
            joinedload(Plan.field),
            selectinload(Plan.operations)
            .joinedload(PlanOperation.treatment_type),
            selectinload(Plan.operations)
            .selectinload(PlanOperation.materials),
        )
        .filter(Plan.id == plan_id, Plan.season_id == season.id,
                Plan.status.in_((DRAFT, READY)))
        .first_or_404()
    )


def field_info(plan):
    record = (
        FieldSeason.query.options(
            joinedload(FieldSeason.field),
            joinedload(FieldSeason.company),
            selectinload(FieldSeason.plantings).joinedload(FieldPlanting.culture)
        )
        .filter_by(field_id=plan.field_id, season_id=plan.season_id)
        .first()
    )
    if record is None:
        return None
    names = sorted({p.culture.name for p in record.plantings})
    return {
        "area": record.area,
        "company": record.company.name if record.company else "—",
        "culture": ", ".join(names) or "—",
        "field": record.field.name if record.field else "—",
    }


def plan_rows(season, stage="all"):
    """Read V2 plan list with season-specific labels, not legacy Field columns."""
    plans = season_plan_query(season, stage).order_by(Plan.created_at.desc(),
                                                      Plan.id.desc()).all()
    if not plans:
        return []
    field_ids = [p.field_id for p in plans]
    records = (
        FieldSeason.query.options(
            joinedload(FieldSeason.company),
            joinedload(FieldSeason.field),
            selectinload(FieldSeason.plantings).joinedload(FieldPlanting.culture),
        )
        .filter(FieldSeason.season_id == season.id,
                FieldSeason.field_id.in_(field_ids))
        .all()
    )
    by_field = {}
    for record in records:
        by_field[record.field_id] = {
            "field": record.field.name if record.field else "—",
            "company": record.company.name if record.company else "—",
            "culture": ", ".join(sorted({p.culture.name for p in record.plantings})) or "—",
            "area": record.area,
        }
    return [{"plan": plan, "stage": plan_stage(plan),
             "label": by_field.get(plan.field_id, {
                "field": "—", "company": "—", "culture": "—", "area": None,
             })}
            for plan in plans]


def packaging_size(raw, unit_name):
    """Accept one positive explicit size in the row's canonical unit.

    Multiple alternatives, descriptive text and different units must not be
    guessed or converted. The existing product dictionary uses e.g. 0,12 кг.
    """
    if not raw or not unit_name:
        return None
    match = re.fullmatch(r"\s*([0-9]+(?:[.,][0-9]+)?)\s*(.*?)\s*", str(raw))
    if not match or match.group(2).casefold() != unit_name.strip().casefold():
        return None
    try:
        size = Decimal(match.group(1).replace(",", "."))
    except InvalidOperation:
        return None
    return size if size.is_finite() and size > 0 else None


def packaging_requirement(quantity, *, source, unit_id, unit_name, metadata, seed_packaging):
    """Round a supplied quantity up to whole packages in its canonical unit."""
    if metadata.get("unit_id") != unit_id:
        return {"pack_size": None, "purchase_quantity": None}
    raw = seed_packaging if source == "seed" else metadata.get("container")
    size = packaging_size(raw, unit_name)
    # A sowing unit is itself one indivisible commercial unit. Do not infer
    # a kilogram pack, or override an explicitly entered but ambiguous size.
    if source == "seed" and not (raw or "").strip() and unit_name.strip().casefold() in (
            "п.од.", "п.о.", "п. од.", "посівна одиниця"):
        size = Decimal("1")
    if size is None:
        return {"pack_size": None, "purchase_quantity": None}
    count = (quantity / size).to_integral_value(rounding=ROUND_CEILING)
    return {"pack_size": size, "purchase_quantity": count * size}


def format_pack(value):
    """Preserve sub-unit packaging precision rather than hiding small packs."""
    if value is None:
        return "—"
    value = Decimal(str(value))
    return format(value, "f") if value.as_tuple().exponent < -2 else format2(value)


def summary_rows(season, *, stage="approved", company_id=None, culture_id=None, company_breakdown=None):
    """Aggregate one material once per operation, without area/crop join fanout.

    Group by typed source FK (seed/product) and unit FK. Never sum quantities
    across unlike units; every returned row has precisely one unit.
    """
    if stage not in STAGE_OPTIONS:
        raise ValueError("Невідомий статус плану.")
    query = (
        db.session.query(
            PlanMaterial.seed_id.label("seed_id"),
            PlanMaterial.product_id.label("product_id"),
            PlanMaterial.fertilizer_id.label("fertilizer_id"),
            PlanMaterial.biostimulant_id.label("biostimulant_id"),
            PlanMaterial.unit_id.label("unit_id"),
            func.max(Seed.name).label("seed_name"),
            func.max(Seed.packaging).label("seed_packaging"),
            func.max(Product.name).label("product_name"),
            func.max(Fertilizer.name).label("fertilizer_name"),
            func.max(Biostimulant.name).label("biostimulant_name"),
            func.min(PlanMaterial.material_name_snapshot).label("snapshot_name"),
            func.max(Unit.name).label("unit_name"),
            func.sum(PlanMaterial.quantity).label("quantity"),
            func.count(PlanMaterial.id).label("lines"),
            func.count(func.distinct(Plan.id)).label("plans"),
        )
        .select_from(PlanMaterial)
        .join(PlanOperation, PlanMaterial.operation_id == PlanOperation.id)
        .join(Plan, PlanOperation.plan_id == Plan.id)
        .join(FieldSeason, and_(FieldSeason.field_id == Plan.field_id,
                                FieldSeason.season_id == Plan.season_id))
        .outerjoin(Seed, PlanMaterial.seed_id == Seed.id)
        .outerjoin(Product, PlanMaterial.product_id == Product.id)
        .outerjoin(Fertilizer, PlanMaterial.fertilizer_id == Fertilizer.id)
        .outerjoin(Biostimulant, PlanMaterial.biostimulant_id == Biostimulant.id)
        .join(Unit, PlanMaterial.unit_id == Unit.id)
        .filter(Plan.season_id == season.id)
    )
    if stage == "approved":
        query = query.filter(Plan.status == READY, Plan.is_approved.is_(True))
    elif stage == "ready":
        query = query.filter(Plan.status == READY, Plan.is_approved.is_(False))
    elif stage == "draft":
        query = query.filter(Plan.status == DRAFT, Plan.is_approved.is_(False))
    else:
        query = query.filter(Plan.status.in_((DRAFT, READY)))
    if company_id is not None:
        query = query.filter(FieldSeason.company_id == company_id)
    if culture_id is not None:
        query = query.filter(
            FieldSeason.plantings.any(FieldPlanting.culture_id == culture_id)
        )
    query = (
        query.group_by(
            PlanMaterial.seed_id, PlanMaterial.product_id,
            PlanMaterial.fertilizer_id, PlanMaterial.biostimulant_id,
            PlanMaterial.unit_id
        )
        .order_by(PlanMaterial.seed_id, PlanMaterial.product_id,
                  PlanMaterial.fertilizer_id, PlanMaterial.biostimulant_id,
                  PlanMaterial.unit_id)
    )
    aggregated = query.all()
    def typed_source(item):
        for source, source_id in (
            ("seed", item.seed_id), ("product", item.product_id),
            ("fertilizer", item.fertilizer_id),
            ("biostimulant", item.biostimulant_id),
        ):
            if source_id is not None:
                return source, source_id
        raise ValueError("Некоректний тип ТМЦ у зведеній потребі.")

    def material_key(item):
        source, source_id = typed_source(item)
        return f"{source}:{source_id}"
    metadata_by_key = resolve_materials(
        (material_key(item) for item in aggregated), include_archived=True
    )
    # Purchase quantities are rounded independently for each paying company.
    # The resulting procurement total is the sum of these rounded quantities.
    if company_breakdown is None:
        company_breakdown = summary_company_breakdown(
            season, stage=stage, culture_id=culture_id
        )
    results = []
    for item in aggregated:
        source, source_id = typed_source(item)
        metadata = metadata_by_key.get(material_key(item), {})
        quantity = Decimal(str(item.quantity))
        company_entries = [
            dict(company) for company in company_breakdown.get(
                (material_key(item), item.unit_id), []
            )
            if company_id is None or company["company_id"] == company_id
        ]
        packaging = packaging_requirement(
            quantity, source=source, unit_id=item.unit_id, unit_name=item.unit_name,
            metadata=metadata, seed_packaging=item.seed_packaging,
        )
        purchase_total = Decimal("0")
        for company in company_entries:
            company_packaging = packaging_requirement(
                company["quantity"], source=source, unit_id=item.unit_id,
                unit_name=item.unit_name, metadata=metadata,
                seed_packaging=item.seed_packaging,
            )
            company["purchase_quantity"] = company_packaging["purchase_quantity"]
            if company["purchase_quantity"] is None:
                purchase_total = None
            elif purchase_total is not None:
                purchase_total += company["purchase_quantity"]
        if sum((x["quantity"] for x in company_entries), Decimal("0")) != quantity:
            raise ValueError("Розбіжність потреби між підприємствами та зведенням.")
        packaging["purchase_quantity"] = purchase_total if company_entries else None
        results.append({
            "companies": company_entries,
            **packaging,
            "category_name": metadata.get("category_name") or "—",
            "manufacturer_name": metadata.get("manufacturer_name") or "—",
            "material_key": f"{source}:{source_id}",
            "type": {
                "seed": "Насіння",
                "product": "Продукти (ЗЗР)",
                "fertilizer": "Добрива",
                "biostimulant": "Біостимулятори",
            }[source],
            "name": {
                "seed": item.seed_name,
                "product": item.product_name,
                "fertilizer": item.fertilizer_name,
                "biostimulant": item.biostimulant_name,
            }[source] or item.snapshot_name,
            "unit_id": item.unit_id,
            "unit_name": item.unit_name,
            "quantity": quantity,
            "lines": item.lines,
            "plans": item.plans,
        })
    return sorted(results, key=lambda row: (row["type"], row["name"].casefold(),
                                            row["unit_name"], row["material_key"]))



def summary_company_breakdown(season, *, stage="approved", culture_id=None):
    """Company quantities for actual V2 plan materials; same stage/crop rules as summary_rows.

    Group directly by typed material, unit and seasonal company. Do not join
    plantings (which could multiply quantities for a multi-crop field).
    """
    from modules.reference.companies.models import Company

    if stage not in STAGE_OPTIONS:
        raise ValueError("Невідомий статус плану.")
    query = (
        db.session.query(
            PlanMaterial.seed_id, PlanMaterial.product_id,
            PlanMaterial.fertilizer_id, PlanMaterial.biostimulant_id,
            PlanMaterial.unit_id,
            Company.id.label("company_id"), Company.name.label("company_name"),
            func.sum(PlanMaterial.quantity).label("quantity"),
        )
        .select_from(PlanMaterial)
        .join(PlanOperation, PlanMaterial.operation_id == PlanOperation.id)
        .join(Plan, PlanOperation.plan_id == Plan.id)
        .join(FieldSeason, and_(FieldSeason.field_id == Plan.field_id,
                                FieldSeason.season_id == Plan.season_id))
        .join(Company, Company.id == FieldSeason.company_id)
        .filter(Plan.season_id == season.id)
    )
    if stage == "approved":
        query = query.filter(Plan.status == READY, Plan.is_approved.is_(True))
    elif stage == "ready":
        query = query.filter(Plan.status == READY, Plan.is_approved.is_(False))
    elif stage == "draft":
        query = query.filter(Plan.status == DRAFT, Plan.is_approved.is_(False))
    else:
        query = query.filter(Plan.status.in_((DRAFT, READY)))
    if culture_id is not None:
        query = query.filter(
            FieldSeason.plantings.any(FieldPlanting.culture_id == culture_id))
    query = query.group_by(
        PlanMaterial.seed_id, PlanMaterial.product_id,
        PlanMaterial.fertilizer_id, PlanMaterial.biostimulant_id,
        PlanMaterial.unit_id, Company.id, Company.name,
    )
    result = {}
    for item in query.all():
        source, source_id = next(
            (name, ident) for name, ident in (
                ("seed", item.seed_id), ("product", item.product_id),
                ("fertilizer", item.fertilizer_id),
                ("biostimulant", item.biostimulant_id)
            ) if ident is not None
        )
        key = (f"{source}:{source_id}", item.unit_id)
        result.setdefault(key, []).append({
            "company_id": item.company_id,
            "company_name": item.company_name,
            "quantity": Decimal(str(item.quantity)),
        })
    for companies in result.values():
        companies.sort(key=lambda x: (x["company_name"].casefold(), x["company_id"]))
    return result


def total_by_unit(rows, *, quantity_key="quantity"):
    """Do not present a partial purchase sum as complete when a pack is unknown."""
    totals = {}
    for row in rows:
        key = (row["unit_id"], row["unit_name"])
        previous = totals.get(key, Decimal("0"))
        quantity = row[quantity_key]
        totals[key] = None if previous is None or quantity is None else previous + quantity
    return [
        {"unit_id": key[0], "unit_name": key[1], "quantity": quantity}
        for key, quantity in sorted(totals.items(), key=lambda entry: entry[0][1])
    ]
