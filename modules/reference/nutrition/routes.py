"""Standalone fertilizer and biostimulant directories. No implicit Product moves."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from admin_auth import is_admin
from extensions import db
from modules.reference.categories.models import Category
from .models import Fertilizer, Biostimulant
from .forms import NutritionForm, NutritionActionForm

fertilizers_bp = Blueprint("fertilizers", __name__, url_prefix="/fertilizers",
                           template_folder="templates")
biostimulants_bp = Blueprint("biostimulants", __name__, url_prefix="/biostimulants",
                             template_folder="templates")

KINDS = {
    "fertilizers": {
        "model": Fertilizer, "directory": "fertilizer",
        "title": "Добрива", "icon": "🧪",
        "extra": "nutrient_formula", "extra_title": "Формула NPK / елементів",
    },
    "biostimulants": {
        "model": Biostimulant, "directory": "biostimulant",
        "title": "Біостимулятори", "icon": "🌿",
        "extra": "active_basis", "extra_title": "Основа дії",
    },
}


def _kind():
    return KINDS[request.blueprint]


def _url(name, **kwargs):
    return url_for(request.blueprint + "." + name, **kwargs)


def _secure_write():
    if not is_admin():
        abort(403, description="Редагування довідників доступне адміністратору.")


def _duplicate(model, form, exclude_id=None):
    query = model.query.filter(
        func.lower(model.name) == form.name.data.lower(),
        model.manufacturer_id == form.manufacturer.data.id,
        model.category_id == form.category.data.id,
        func.lower(model.container) == form.container.data.lower(),
    )
    if exclude_id is not None:
        query = query.filter(model.id != exclude_id)
    return query.first()


def _form(model=None):
    kind = _kind()
    form = NutritionForm(obj=model)
    # WTForms validates against the exact scope's live category choices.
    form.category.query_factory = lambda: (
        Category.query.filter_by(directory=kind["directory"], is_deprecated=False)
        .order_by(Category.name).all()
    )
    if request.method == "GET" and model is not None:
        form.function_tags.data = (model.function_tags or "").split("|") if model.function_tags else []
    return form


def _apply(model, form):
    model.name = form.name.data.strip()
    model.category = form.category.data
    model.manufacturer = form.manufacturer.data
    model.unit = form.unit.data
    model.container = form.container.data.strip()
    model.formulation_name = form.formulation_name.data or None
    model.composition = form.composition.data or None
    model.function_tags = "|".join(form.function_tags.data or [])
    model.source_url = form.source_url.data or None
    model.source_note = form.source_note.data or None
    setattr(model, _kind()["extra"], getattr(form, _kind()["extra"]).data or None)


@fertilizers_bp.get("/")
@biostimulants_bp.get("/")
def index():
    kind = _kind()
    model = kind["model"]
    archive = request.args.get("archived", "active")
    if archive not in ("active", "archived", "all"):
        archive = "active"
    query = model.query.options(
        joinedload(model.category), joinedload(model.manufacturer),
        joinedload(model.unit))
    if archive == "active":
        query = query.filter(model.is_archived.is_(False))
    elif archive == "archived":
        query = query.filter(model.is_archived.is_(True))
    text = (request.args.get("q") or "").strip()[:120]
    if text:
        escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        term = "%" + escaped + "%"
        query = query.filter(or_(model.name.ilike(term, escape="\\"),
                                 model.composition.ilike(term, escape="\\")))
    category_id = request.args.get("category_id", type=int)
    manufacturer_id = request.args.get("manufacturer_id", type=int)
    if category_id and category_id > 0:
        query = query.filter(model.category_id == category_id)
    if manufacturer_id and manufacturer_id > 0:
        query = query.filter(model.manufacturer_id == manufacturer_id)
    items = query.order_by(model.name, model.container, model.id).all()
    # Facets contain only values actually present in the displayed table.
    categories = sorted({(x.category.id, x.category.name) for x in items
                         if x.category}, key=lambda x: x[1])
    manufacturers = sorted({(x.manufacturer.id, x.manufacturer.name)
                            for x in items if x.manufacturer}, key=lambda x: x[1])
    return render_template(
        "nutrition/index.html", kind=kind, items=items,
        namespace=request.blueprint, archive=archive, q=text,
        categories=categories, manufacturers=manufacturers,
        category_id=category_id, manufacturer_id=manufacturer_id,
        active_count=model.query.filter_by(is_archived=False).count(),
        archive_count=model.query.filter_by(is_archived=True).count(),
        action_form=NutritionActionForm(),
    )


@fertilizers_bp.route("/create", methods=["GET", "POST"])
@biostimulants_bp.route("/create", methods=["GET", "POST"])
def create():
    if request.method == "POST":
        _secure_write()
    kind = _kind()
    form = _form()
    if form.validate_on_submit():
        if form.category.data.directory != kind["directory"]:
            form.category.errors.append("Категорія не належить цьому довіднику.")
        elif _duplicate(kind["model"], form):
            form.name.errors.append("Такий товар із цим фасуванням у виробника вже існує.")
        else:
            item = kind["model"]()
            _apply(item, form)
            try:
                db.session.add(item)
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                form.name.errors.append("Не вдалося зберегти запис — перевірте назву та фасування.")
            else:
                flash("Запис додано до довідника «" + kind["title"] + "».", "success")
                return redirect(_url("index"))
    return render_template("nutrition/form.html", kind=kind,
                           namespace=request.blueprint, form=form,
                           action="Створити")


@fertilizers_bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
@biostimulants_bp.route("/<int:item_id>/edit", methods=["GET", "POST"])
def edit(item_id):
    if request.method == "POST":
        _secure_write()
    kind = _kind()
    item = kind["model"].query.get_or_404(item_id)
    form = _form(item)
    if form.validate_on_submit():
        if form.category.data.directory != kind["directory"]:
            form.category.errors.append("Категорія не належить цьому довіднику.")
        elif _duplicate(kind["model"], form, exclude_id=item.id):
            form.name.errors.append("Товар із такою назвою й фасуванням уже існує.")
        else:
            _apply(item, form)
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                form.name.errors.append("Не вдалося оновити запис.")
            else:
                flash("Зміни збережено.", "success")
                return redirect(_url("index"))
    return render_template("nutrition/form.html", kind=kind,
                           namespace=request.blueprint, form=form,
                           action="Редагувати")


@fertilizers_bp.post("/<int:item_id>/archive")
@biostimulants_bp.post("/<int:item_id>/archive")
def archive(item_id):
    _secure_write()
    if not NutritionActionForm().validate_on_submit():
        abort(400, description="Неправильний CSRF-токен.")
    kind = _kind()
    item = kind["model"].query.get_or_404(item_id)
    item.is_archived = True
    db.session.commit()
    flash("Запис переведено до архіву.", "info")
    return redirect(_url("index"))


@fertilizers_bp.post("/<int:item_id>/restore")
@biostimulants_bp.post("/<int:item_id>/restore")
def restore(item_id):
    _secure_write()
    if not NutritionActionForm().validate_on_submit():
        abort(400, description="Неправильний CSRF-токен.")
    kind = _kind()
    item = kind["model"].query.get_or_404(item_id)
    item.is_archived = False
    db.session.commit()
    flash("Запис повернуто в активний перелік.", "success")
    return redirect(_url("index"))
