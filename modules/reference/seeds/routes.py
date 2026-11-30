"""Dedicated, source-aware and dynamically filterable seed directory."""
from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy import String, cast, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from extensions import db
from modules.reference.cultures.models import Culture
from modules.reference.manufacturers.models import Manufacturer
from modules.reference.units.models import Unit
from .forms import SeedActionForm, SeedForm
from .models import Seed
from .category_mapping import crop_for_category
from modules.reference.categories.models import Category


seeds_bp = Blueprint("seeds", __name__, template_folder="templates")


def _set_values(seed, form):
    """Update only the six planning fields; preserve imported source and traits."""
    crop = crop_for_category(form.category.data, seed.crop)
    seed.category = form.category.data
    if seed.manufacturer_id is None:
        # Manufacturer is internal metadata, not one of the six planning fields.
        # Limagrain is the pilot seed company; never overwrite an existing brand.
        manufacturer = Manufacturer.query.filter(
            func.lower(Manufacturer.name) == "limagrain"
        ).first()
        if manufacturer is None:
            manufacturer = Manufacturer(name="Limagrain")
            db.session.add(manufacturer)
            db.session.flush()
        seed.manufacturer_id = manufacturer.id
    seed.name = (form.name.data or "").strip()
    seed.crop = crop
    # Do not infer season (e.g. "Пшениця" does not mean winter wheat).
    culture = Culture.query.filter(func.lower(Culture.name) == crop.lower()).first()
    seed.culture_id = culture.id if culture else None
    seed.kind = form.kind.data
    seed.fao = form.fao.data
    seed.maturity = form.maturity.data or None
    # Store the unit FK, not arbitrary text. Other seed attributes remain intact.
    seed.packaging_unit = form.packaging_unit.data
    seed.packaging = None  # retire the free-text value when this field is edited
    # The rest of the original catalog stays in the DB, unmodified.


def _fao_valid(form):
    if form.fao.data is not None and not crop_for_category(form.category.data).casefold().startswith("кукурудза"):
        form.fao.errors.append("ФАО застосовується тільки для кукурудзи.")
        return False
    return True


@seeds_bp.route("/seeds")
def index():
    archived = (request.args.get("archived") or "active").strip()
    query = Seed.query.options(
        joinedload(Seed.manufacturer), joinedload(Seed.culture),
        joinedload(Seed.packaging_unit), joinedload(Seed.category),
    )
    if archived == "archived":
        query = query.filter(Seed.is_archived.is_(True))
    elif archived != "all":
        archived = "active"
        query = query.filter(Seed.is_archived.is_(False))

    # The browser receives all items from the selected tab for instant
    # faceted filters. The same route supports the explicit no-JS fallback.
    if request.args.get("server_filter") == "1":
        search = (request.args.get("q") or "").strip()
        if search:
            query = query.filter(or_(
                Seed.name.ilike(f"%{search}%"),
                Seed.crop.ilike(f"%{search}%"),
                Seed.category.has(Category.name.ilike(f"%{search}%")),
                Seed.kind.ilike(f"%{search}%"),
                cast(Seed.fao, String).ilike(f"%{search}%"),
                Seed.maturity.ilike(f"%{search}%"),
                Seed.packaging_unit.has(Unit.name.ilike(f"%{search}%")),
                Seed.packaging.ilike(f"%{search}%"),
            ))
        crop = (request.args.get("crop") or "").strip()
        kind = (request.args.get("kind") or "").strip()
        maturity = (request.args.get("maturity") or "").strip()
        if crop:
            query = query.filter(Seed.category.has(Category.name == crop))
        if kind:
            query = query.filter(Seed.kind == kind)
        if maturity:
            query = query.filter(Seed.maturity == maturity)

    items = query.order_by(Seed.crop, Seed.name, Seed.id).all()
    return render_template(
        "seeds/index.html",
        items=items,
        archive=archived,
        active_count=Seed.query.filter(Seed.is_archived.is_(False)).count(),
        archive_count=Seed.query.filter(Seed.is_archived.is_(True)).count(),
        crops=sorted({p.category.name for p in items if p.category}),
        kinds=sorted({p.kind for p in items}),
        maturities=sorted({p.maturity for p in items if p.maturity}),
        q=request.args.get("q") or "",
        selected_crop=request.args.get("crop") or "",
        selected_kind=request.args.get("kind") or "",
        selected_maturity=request.args.get("maturity") or "",
        action_form=SeedActionForm(),
        create_url=url_for("seeds.create"),
    )


@seeds_bp.route("/seeds/create", methods=["GET", "POST"])
def create():
    form = SeedForm()
    if form.validate_on_submit() and _fao_valid(form):
        seed = Seed()
        _set_values(seed, form)
        db.session.add(seed)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            form.name.errors.append("Цей сорт/гібрид уже є в довіднику або дані некоректні.")
        else:
            flash("Насіння додано до довідника.", "success")
            return redirect(url_for("seeds.index"))
    return render_template("seeds/form.html", form=form, action="Додати насіння")


@seeds_bp.route("/seeds/<int:id>/edit", methods=["GET", "POST"])
def edit(id):
    seed = Seed.query.get_or_404(id)
    form = SeedForm(obj=seed)
    if form.validate_on_submit() and _fao_valid(form):
        _set_values(seed, form)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            form.name.errors.append("Цей сорт/гібрид уже є або зміни некоректні.")
        else:
            flash("Картку насіння збережено.", "success")
            return redirect(url_for("seeds.index"))
    return render_template("seeds/form.html", form=form, action="Редагувати насіння")


@seeds_bp.route("/seeds/<int:id>/toggle", methods=["POST"])
def toggle(id):
    if not SeedActionForm().validate_on_submit():
        flash("Невірне або прострочене підтвердження дії.", "warning")
        return redirect(url_for("seeds.index"))
    seed = Seed.query.get_or_404(id)
    seed.is_archived = not seed.is_archived
    db.session.commit()
    flash("Статус насіння змінено.", "success")
    return redirect(url_for("seeds.index", archived="archived" if seed.is_archived else "active"))


@seeds_bp.route("/seeds/<int:id>/delete", methods=["POST"])
def delete(id):
    if not SeedActionForm().validate_on_submit():
        flash("Невірне або прострочене підтвердження видалення.", "warning")
        return redirect(url_for("seeds.index"))
    seed = Seed.query.get_or_404(id)
    try:
        db.session.delete(seed)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("Насіння використовується в інших даних і не може бути видалене.", "warning")
    else:
        flash("Запис насіння видалено.", "info")
    return redirect(url_for("seeds.index"))
