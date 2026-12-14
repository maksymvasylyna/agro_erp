"""Internal read-through TMC registry across existing AgroERP master directories.

Design:
- There is deliberately NO second, manually maintained catalog table.
  UNION ALL reads the source tables live: create, edit, archive, restore, unit
  rename and delete are reflected atomically without sync jobs or drift.
- Source records keep their own IDs. A cross-directory key is e.g. "seed:42"
  or "product:42": these MUST NEVER be treated as the same identity.
- Unit names are resolved from the canonical Units dictionary. Legacy seed
  `packaging` text is never treated as a trustworthy unit of measurement.
- A product's category is retained (fungicide, fertilizer, etc.); the new seed
  directory is a distinct material source. A future standalone fertilizer
  directory can be added as a third UNION branch without changing keys.
- This module does not expose HTTP endpoints, modify models or alter planning.
"""
from sqlalchemy import Integer, String, and_, or_, cast, literal, select, union_all

from extensions import db
from modules.reference.categories.models import Category
from modules.reference.manufacturers.models import Manufacturer
from modules.reference.groups.models import Group
from modules.reference.products.models import Product
from modules.reference.seeds.models import Seed
from modules.reference.nutrition.models import Fertilizer, Biostimulant
from modules.reference.units.models import Unit


MATERIAL_SOURCES = frozenset({"product", "seed", "fertilizer", "biostimulant"})


def material_registry():
    """Return a SQL subquery with unified fields and disjoint typed IDs.

    SQL runs in PostgreSQL/SQLite; no full catalog is loaded into Python.
    Consumers MUST supply a LIMIT and use query-time filters before rendering.
    """
    products = (
        select(
            literal("product").label("source"),
            Product.id.label("source_id"),
            (literal("product:") + cast(Product.id, String)).label("material_key"),
            Product.name.label("name"),
            Product.unit_id.label("unit_id"),
            Unit.name.label("unit_name"),
            Product.category_id.label("category_id"),
            Category.name.label("category_name"),
            Manufacturer.name.label("manufacturer_name"),
            Product.manufacturer_id.label("manufacturer_id"),
            Product.group_id.label("group_id"),
            Group.name.label("group_name"),
            cast(literal(None), String).label("crop"),
            cast(literal(None), String).label("kind"),
            cast(literal(None), String).label("maturity"),
            cast(literal(None), Integer).label("fao"),
            Product.formulation_code.label("code"),
            Product.composition.label("composition"),
            Product.container.label("container"),
            Product.is_archived.label("is_archived"),
        )
        .select_from(Product)
        .outerjoin(Unit, Product.unit_id == Unit.id)
        .outerjoin(Category, Product.category_id == Category.id)
        .outerjoin(Manufacturer, Product.manufacturer_id == Manufacturer.id)
        .outerjoin(Group, Product.group_id == Group.id)
    )
    seeds = (
        select(
            literal("seed").label("source"),
            Seed.id.label("source_id"),
            (literal("seed:") + cast(Seed.id, String)).label("material_key"),
            Seed.name.label("name"),
            Seed.packaging_unit_id.label("unit_id"),
            Unit.name.label("unit_name"),
            Seed.category_id.label("category_id"),
            Category.name.label("category_name"),
            Manufacturer.name.label("manufacturer_name"),
            Seed.manufacturer_id.label("manufacturer_id"),
            cast(literal(None), Integer).label("group_id"),
            cast(literal(None), String).label("group_name"),
            Seed.crop.label("crop"),
            Seed.kind.label("kind"),
            Seed.maturity.label("maturity"),
            Seed.fao.label("fao"),
            cast(Seed.fao, String).label("code"),
            cast(literal(None), String).label("composition"),
            cast(literal(None), String).label("container"),
            Seed.is_archived.label("is_archived"),
        )
        .select_from(Seed)
        .outerjoin(Unit, Seed.packaging_unit_id == Unit.id)
        .outerjoin(Category, Seed.category_id == Category.id)
        .outerjoin(Manufacturer, Seed.manufacturer_id == Manufacturer.id)
    )
    # Four independent catalog sources. Each retains its original typed ID;
    # commercial variants and archive status are read live, never copied.
    def nutrition_select(model, source_name, directory_label, code_column):
        return (
            select(
                literal(source_name).label("source"),
                model.id.label("source_id"),
                (literal(source_name + ":") + cast(model.id, String)).label("material_key"),
                model.name.label("name"),
                model.unit_id.label("unit_id"),
                Unit.name.label("unit_name"),
                model.category_id.label("category_id"),
                Category.name.label("category_name"),
                Manufacturer.name.label("manufacturer_name"),
                model.manufacturer_id.label("manufacturer_id"),
                cast(literal(None), Integer).label("group_id"),
                literal(directory_label).label("group_name"),
                cast(literal(None), String).label("crop"),
                cast(literal(None), String).label("kind"),
                cast(literal(None), String).label("maturity"),
                cast(literal(None), Integer).label("fao"),
                code_column.label("code"),
                model.composition.label("composition"),
                model.container.label("container"),
                model.is_archived.label("is_archived"),
            )
            .select_from(model)
            .outerjoin(Unit, model.unit_id == Unit.id)
            .outerjoin(Category, model.category_id == Category.id)
            .outerjoin(Manufacturer, model.manufacturer_id == Manufacturer.id)
        )
    fertilizers = nutrition_select(
        Fertilizer, "fertilizer", "Добрива", Fertilizer.nutrient_formula
    )
    biostimulants = nutrition_select(
        Biostimulant, "biostimulant", "Біостимулятори", Biostimulant.active_basis
    )
    return union_all(products, seeds, fertilizers, biostimulants).subquery("material_registry")


def list_materials(*, source=None, include_archived=False, limit=50, offset=0):
    """Fetch a bounded, live slice for internal use; no browser API yet.

    The search endpoint applies SQL filters and pagination to this same registry.
    """
    if source is not None and source not in MATERIAL_SOURCES:
        raise ValueError("Unknown material source.")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
        raise ValueError("Page size must be between 1 and 100.")
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise ValueError("Offset must be a nonnegative integer.")

    registry = material_registry()
    stmt = select(registry)
    if source is not None:
        stmt = stmt.where(registry.c.source == source)
    if not include_archived:
        stmt = stmt.where(registry.c.is_archived.is_(False))
    stmt = (
        stmt.order_by(registry.c.name, registry.c.source, registry.c.source_id)
        .limit(limit)
        .offset(offset)
    )
    return [dict(row._mapping) for row in db.session.execute(stmt)]


def _parse_material_key(material_key):
    if not isinstance(material_key, str):
        return None
    source, separator, raw_id = material_key.partition(":")
    if (not separator or source not in MATERIAL_SOURCES or
            not raw_id.isascii() or not raw_id.isdecimal() or
            raw_id.startswith("0") or len(raw_id) > 18):
        return None
    return source, int(raw_id)


def resolve_materials(material_keys, *, include_archived=False):
    """Resolve distinct typed keys in bounded batches, without a persistent cache.

    All entries are read from the current directory. Invalid/unknown keys
    are absent, archived rows are excluded unless explicitly requested.
    """
    parsed = sorted({key for raw in material_keys
                     if (key := _parse_material_key(raw)) is not None})
    if not parsed:
        return {}
    registry = material_registry()
    result = {}
    # Stay below SQLite/PG parameter limits even for large caller payloads.
    for offset in range(0, len(parsed), 400):
        batch = parsed[offset:offset + 400]
        conditions = []
        for source in sorted(MATERIAL_SOURCES):
            ids = [source_id for kind, source_id in batch if kind == source]
            if ids:
                conditions.append(and_(registry.c.source == source,
                                       registry.c.source_id.in_(ids)))
        stmt = select(registry).where(or_(*conditions))
        if not include_archived:
            stmt = stmt.where(registry.c.is_archived.is_(False))
        for row in db.session.execute(stmt).mappings():
            result[row["material_key"]] = dict(row)
    return result


def resolve_material(material_key, *, include_archived=False):
    """Resolve one typed TMC key to its current source record (or None)."""
    if _parse_material_key(material_key) is None:
        return None
    return resolve_materials([material_key], include_archived=include_archived).get(material_key)
