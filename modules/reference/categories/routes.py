"""Reference directory for product categories.

Category IDs are shared with products. Never cascade category deletion into
products, plans, purchasing or operational records.
"""
from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from extensions import db
from modules.reference.products.models import Product
from .forms import CategoryDeleteForm, CategoryForm
from .models import Category
from modules.reference.seeds.models import Seed
from modules.reference.nutrition.models import Fertilizer, Biostimulant


bp = Blueprint(
    "categories", __name__,
    url_prefix="/categories", template_folder="templates",
)


def _duplicate(name, exclude_id=None):
    query = Category.query.filter(func.lower(Category.name) == name.lower())
    if exclude_id is not None:
        query = query.filter(Category.id != exclude_id)
    return query.first()


def _product_counts():
    return dict(
        db.session.query(Product.category_id, func.count(Product.id))
        .filter(Product.category_id.isnot(None))
        .group_by(Product.category_id)
        .all()
    )


@bp.route("/")
def index():
    search = (request.args.get("q") or "").strip()
    query = Category.query
    if search:
        query = query.filter(Category.name.ilike(f"%{search}%"))

    return render_template(
        "categories/index.html",
        categories=query.order_by(Category.name).all(),
        product_counts=_product_counts(),
        fertilizer_counts=dict(db.session.query(Fertilizer.category_id, func.count(Fertilizer.id)).group_by(Fertilizer.category_id).all()),
        biostimulant_counts=dict(db.session.query(Biostimulant.category_id, func.count(Biostimulant.id)).group_by(Biostimulant.category_id).all()),
        seed_counts=dict(db.session.query(Seed.category_id, func.count(Seed.id)).group_by(Seed.category_id).all()),
        delete_form=CategoryDeleteForm(),
        search=search,
        create_url=url_for("categories.create"),
    )


@bp.route("/create", methods=["GET", "POST"])
def create():
    form = CategoryForm()
    if form.validate_on_submit():
        if _duplicate(form.name.data):
            form.name.errors.append("Категорія з такою назвою вже існує.")
        else:
            try:
                db.session.add(Category(name=form.name.data, directory=form.directory.data))
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                form.name.errors.append("Не вдалося зберегти категорію. Перевірте назву.")
            else:
                flash("Категорію додано.", "success")
                return redirect(url_for("categories.index"))
    return render_template("categories/form.html", form=form, action="Створити")


@bp.route("/edit/<int:id>", methods=["GET", "POST"])
def edit(id):
    category = Category.query.get_or_404(id)
    form = CategoryForm(obj=category)
    if form.validate_on_submit():
        in_use = any((
            Product.query.filter_by(category_id=category.id).first(),
            Seed.query.filter_by(category_id=category.id).first(),
            Fertilizer.query.filter_by(category_id=category.id).first(),
            Biostimulant.query.filter_by(category_id=category.id).first(),
        ))
        if in_use and form.directory.data != category.directory:
            form.directory.errors.append(
                "Категорія використовується ТМЦ: змінювати її довідник не можна, спершу перенесіть товари."
            )
        elif _duplicate(form.name.data, exclude_id=category.id):
            form.name.errors.append("Категорія з такою назвою вже існує.")
        else:
            category.name = form.name.data
            category.directory = form.directory.data
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                form.name.errors.append("Не вдалося оновити категорію.")
            else:
                flash("Категорію оновлено.", "success")
                return redirect(url_for("categories.index"))
    return render_template("categories/form.html", form=form, action="Редагувати")


@bp.route("/delete/<int:id>", methods=["POST"])
def delete(id):
    if not CategoryDeleteForm().validate_on_submit():
        flash("Невірне або прострочене підтвердження видалення.", "warning")
        return redirect(url_for("categories.index"))

    category = Category.query.get_or_404(id)
    product_count = Product.query.filter_by(category_id=category.id).count()
    seed_count = Seed.query.filter_by(category_id=category.id).count()
    fertilizer_count = Fertilizer.query.filter_by(category_id=category.id).count()
    biostimulant_count = Biostimulant.query.filter_by(category_id=category.id).count()
    if product_count or seed_count or fertilizer_count or biostimulant_count:
        flash(
            f"Категорію «{category.name}» використовують: ЗЗР {product_count}, насіння {seed_count}, добрива {fertilizer_count}, біостимулятори {biostimulant_count}. "
            "Спочатку змініть їхню категорію; видалення заблоковано.",
            "warning",
        )
        return redirect(url_for("categories.index"))

    try:
        db.session.delete(category)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("Категорія має пов'язані записи та не може бути видалена.", "warning")
    else:
        flash("Категорію видалено.", "info")
    return redirect(url_for("categories.index"))
