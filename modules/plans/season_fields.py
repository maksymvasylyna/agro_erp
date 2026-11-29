"""Read plan metadata from the planting structure of the plan's own season.

The legacy fields table is an identity/directory snapshot, NOT the source of
the culture, area or company of an historical/future harvest season.
Read-only helpers: never modify Field, FieldSeason or Plan records.
"""
from sqlalchemy import and_
from sqlalchemy.orm import joinedload, selectinload

from modules.plans.models import Plan
from modules.reference.fields.season_models import FieldSeason, FieldPlanting


def filter_plans_by_season_field(query, *, company_id=None, culture_id=None):
    """Filter Plan queries on current-season field allocation, not Field.culture."""
    query = query.outerjoin(
        FieldSeason,
        and_(FieldSeason.field_id == Plan.field_id,
             FieldSeason.season_id == Plan.season_id),
    )
    if company_id:
        query = query.filter(FieldSeason.company_id == company_id)
    if culture_id:
        query = query.filter(
            FieldSeason.plantings.any(FieldPlanting.culture_id == culture_id)
        )
    return query


def season_labels_for_plans(plans):
    """Batch-load season-specific area/culture/company for Plan list and PDFs.

    Return a dictionary keyed by plan.id, including an explicit blank label
    if legacy data lacks a corresponding season record. Never silently fall
    back to fields.culture, fields.area, or fields.company.
    """
    plans = list(plans)
    if not plans:
        return {}

    records = (
        FieldSeason.query
        .join(
            Plan, and_(FieldSeason.season_id == Plan.season_id,
                       FieldSeason.field_id == Plan.field_id),
        )
        .filter(Plan.id.in_([plan.id for plan in plans]))
        .options(
            selectinload(FieldSeason.plantings).joinedload(FieldPlanting.culture),
            joinedload(FieldSeason.company),
        )
        .all()
    )
    by_key = {(rec.season_id, rec.field_id): rec for rec in records}
    result = {}
    for plan in plans:
        record = by_key.get((plan.season_id, plan.field_id))
        if record is None:
            result[plan.id] = {
                "area": "—", "culture": "—", "company": "—",
                "culture_id": None, "company_id": None,
            }
            continue
        plantings = list(record.plantings)
        names = sorted(
            {p.culture.name for p in plantings if p.culture is not None}
        )
        result[plan.id] = {
            "area": record.area,
            "culture": ", ".join(names) or "—",
            "company": record.company.name if record.company else "—",
            "culture_id": plantings[0].culture_id if len(plantings) == 1 else None,
            "company_id": record.company_id,
        }
    return result
