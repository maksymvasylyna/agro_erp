"""Bounded server-side search and cascading facets for the AgroERP TMC picker.

Reads existing Product/Seed tables through the phase-1 UNION ALL registry.
Does not add tables, alter products, or mutate plans. PostgreSQL ILIKE
can use pg_trgm indexes on the source columns after a separately-reviewed
index migration; production migrations do NOT run from this module.
"""
from dataclasses import dataclass
from sqlalchemy import and_, func, or_, select

from extensions import db
from modules.materials.registry import material_registry


MAX_PAGE_SIZE = 40
MAX_PAGE_NUMBER = 1000
MAX_FACET_OPTIONS = 200
SOURCES = frozenset({"all", "seed", "product", "fertilizer"})

NUMERIC_FILTERS = ("category_id", "group_id", "manufacturer_id", "unit_id", "fao")
TEXT_FILTERS = ("crop", "kind", "maturity")
FILTERS = NUMERIC_FILTERS + TEXT_FILTERS

FACETS = {
    "categories": ("category_id", "category_name"),
    "groups": ("group_id", "group_name"),
    "manufacturers": ("manufacturer_id", "manufacturer_name"),
    "units": ("unit_id", "unit_name"),
    "crops": ("crop", "crop"),
    "kinds": ("kind", "kind"),
    "maturities": ("maturity", "maturity"),
    "fao_values": ("fao", "fao"),
}

# Do not run irrelevant facet queries over the entire 20k-row catalog.
VISIBLE_FACETS = {
    "all": frozenset({"manufacturers", "units"}),
    "seed": frozenset({"manufacturers", "units", "crops", "kinds",
                       "maturities", "fao_values"}),
    "product": frozenset({"categories", "groups", "manufacturers", "units"}),
    "fertilizer": frozenset({"categories", "groups", "manufacturers", "units"}),
}


@dataclass(frozen=True)
class SearchParams:
    q: str
    source: str
    page: int
    filters: dict


def parse_search_params(args):
    q = (args.get("q") or "").strip()
    if len(q) > 120 or any(ord(ch) < 32 for ch in q):
        raise ValueError("Пошуковий запит повинен містити до 120 символів.")
    source = (args.get("source") or "all").strip()
    if source not in SOURCES:
        raise ValueError("Невідомий тип ТМЦ.")
    page_str = (args.get("page") or "1").strip()
    if not page_str.isascii() or not page_str.isdecimal():
        raise ValueError("Невірний номер сторінки.")
    page = int(page_str)
    if not 1 <= page <= MAX_PAGE_NUMBER:
        raise ValueError("Номер сторінки поза дозволеним діапазоном.")

    selected = {}
    for key in NUMERIC_FILTERS:
        raw = (args.get(key) or "").strip()
        if raw:
            if not raw.isascii() or not raw.isdecimal() or len(raw) > 10:
                raise ValueError(f"Невірний параметр {key}.")
            value = int(raw)
            if value < 1 or value > 2147483647:
                raise ValueError(f"Невірний параметр {key}.")
            selected[key] = value
    for key in TEXT_FILTERS:
        value = (args.get(key) or "").strip()
        if value:
            if len(value) > 120 or any(ord(ch) < 32 for ch in value):
                raise ValueError(f"Невірний параметр {key}.")
            selected[key] = value

    if source == "seed" and any(k in selected for k in ("category_id", "group_id")):
        raise ValueError("Фільтри препаратів недоступні для насіння.")
    if source in ("product", "fertilizer") and any(
        k in selected for k in ("crop", "kind", "maturity", "fao")
    ):
        raise ValueError("Фільтри насіння недоступні для продуктів.")
    return SearchParams(q=q, source=source, page=page, filters=selected)


def _contains(value):
    """Treat % and _ as literal user text, not SQL LIKE wildcards."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _filtered_query(registry, params, *, without=None):
    stmt = select(registry)
    if params.source == "seed":
        stmt = stmt.where(registry.c.source == "seed")
    elif params.source in ("product", "fertilizer"):
        stmt = stmt.where(registry.c.source == "product")
    if params.source == "fertilizer":
        # Virtual group, backed only by explicitly named product categories.
        # Do not infer fertilizer identity from application or other metadata.
        stmt = stmt.where(registry.c.category_name.ilike("%добрив%"))
    stmt = stmt.where(registry.c.is_archived.is_(False))
    if params.q:
        pattern = _contains(params.q)
        stmt = stmt.where(or_(
            registry.c.name.ilike(pattern, escape="\\"),
            registry.c.code.ilike(pattern, escape="\\"),
            registry.c.composition.ilike(pattern, escape="\\"),
        ))
    for key, value in params.filters.items():
        if key != without:
            stmt = stmt.where(getattr(registry.c, key) == value)
    return stmt


def search_materials(params):
    """Read one small page plus one lookahead; no full-table count."""
    registry = material_registry()
    stmt = (
        _filtered_query(registry, params)
        .order_by(func.lower(registry.c.name),
                  registry.c.source, registry.c.source_id)
        .limit(MAX_PAGE_SIZE + 1)
        .offset((params.page - 1) * MAX_PAGE_SIZE)
    )
    rows = [dict(row) for row in db.session.execute(stmt).mappings().all()]
    has_more = len(rows) > MAX_PAGE_SIZE
    rows = rows[:MAX_PAGE_SIZE]
    # The client displays these metadata fields only; no operational writes.
    return {
        "items": rows,
        "page": params.page,
        "page_size": MAX_PAGE_SIZE,
        "has_more": has_more,
        "has_previous": params.page > 1,
    }


def material_facets(params):
    """Cascading filter values: apply other filters, exclude self-filter.

    Each facet is fetched separately from the database; nothing uploads the
    full product/seed catalog to the browser. Option lists are bounded.
    """
    registry = material_registry()
    results = {}
    for label, (value_col, name_col) in FACETS.items():
        if label not in VISIBLE_FACETS[params.source]:
            continue
        stmt = (
            _filtered_query(registry, params, without=value_col)
            .with_only_columns(
                getattr(registry.c, value_col).label("value"),
                getattr(registry.c, name_col).label("label"),
                maintain_column_froms=True,
            )
            .where(getattr(registry.c, value_col).is_not(None))
            .distinct()
            .order_by(getattr(registry.c, name_col),
                      getattr(registry.c, value_col))
            .limit(MAX_FACET_OPTIONS + 1)
        )
        items = db.session.execute(stmt).mappings().all()
        results[label] = {
            "options": [{"value": str(item["value"]),
                         "label": str(item["label"])}
                        for item in items[:MAX_FACET_OPTIONS]],
            "truncated": len(items) > MAX_FACET_OPTIONS,
        }
    return results
