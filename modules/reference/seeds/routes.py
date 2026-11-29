"""Dedicated, source-aware and dynamically filterable seed directory."""
from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from extensions import db
from modules.reference.cultures.models import Culture
from .forms import SeedActionForm, SeedForm
from .models import Seed


seeds_bp = Blueprint("seeds", __name__, template_folder="templates")


def _set_values(seed, form):
    crop = (form.crop.data or "").strip()
    seed.name = (form.name.data or "").strip()
    seed.manufacturer_id = form.manufacturer.data.id
    seed.crop = crop
    # Only link an EXACT existing crop name; never assume that 'Пшениця'
    # means winter wheat or 'Горох' means winter pea.
    culture = Culture.query.filter(func.lower(Culture.name) == crop.lower()).first()
    seed.culture_id = culture.id if culture else None
    seed.kind = form.kind.data
    seed.fao = form.fao.data
    seed.technology = form.technology.data or None
    seed.maturity = form.maturity.data or None
    seed.crop_use = form.crop_use.data or None
    seed.oil_type = form.oil_type.data or None
    seed.grain_type = form.grain_type.data or None
    seed.quality_group = form.quality_group.data or None
    seed.sowing_rate = form.sowing_rate.data or None
    seed.packaging = form.packaging.data or None
    seed.seed_unit = form.seed_unit.data or None
    seed.description = form.description.data or None
    seed.source_url = form.source_url.data or None


def _fao_valid(form):
    if form.fao.data is not None and not form.crop.data.strip().casefold().startswith("кукурудза"):
        form.fao.errors.append("ФАО застосовується тільки для кукурудзи.")
        return False
    return True


@seeds_bp.route("/seeds")
def index():
    archived = (request.args.get("archived") or "active").strip()
    query = Seed.query.options(joinedload(Seed.manufacturer), joinedload(Seed.culture))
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
                Seed.description.ilike(f"%{search}%"),
                Seed.sowing_rate.ilike(f"%{search}%"),
            ))
        crop = (request.args.get("crop") or "").strip()
        kind = (request.args.get("kind") or "").strip()
        technology = (request.args.get("technology") or "").strip()
        manufacturer_id = request.args.get("manufacturer", type=int)
        if crop:
            query = query.filter(Seed.crop == crop)
        if kind:
            query = query.filter(Seed.kind == kind)
        if technology:
            query = query.filter(Seed.technology == technology)
        if manufacturer_id:
            query = query.filter(Seed.manufacturer_id == manufacturer_id)

    items = query.order_by(Seed.crop, Seed.name, Seed.id).all()
    return render_template(
        "seeds/index.html",
        items=items,
        archive=archived,
        active_count=Seed.query.filter(Seed.is_archived.is_(False)).count(),
        archive_count=Seed.query.filter(Seed.is_archived.is_(True)).count(),
        crops=sorted({p.crop for p in items}),
        kinds=sorted({p.kind for p in items}),
        technologies=sorted({p.technology for p in items if p.technology}),
        manufacturers={p.manufacturer.id: p.manufacturer.name for p in items if p.manufacturer},
        q=request.args.get("q") or "",
        selected_crop=request.args.get("crop") or "",
        selected_kind=request.args.get("kind") or "",
        selected_technology=request.args.get("technology") or "",
        selected_manufacturer=request.args.get("manufacturer") or "",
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
