"""Compact seed form: only the six planning fields are editable."""
from flask_wtf import FlaskForm
from wtforms import StringField, IntegerField, SelectField, SubmitField
from wtforms.validators import DataRequired, Length, Optional, NumberRange, ValidationError

from modules.reference.shared_crud import normalize_reference_name
from modules.reference.units.models import Unit
from modules.reference.categories.models import Category
from wtforms_sqlalchemy.fields import QuerySelectField
import unicodedata


def _units():
    """Always load unit options from the canonical Units dictionary."""
    return Unit.query.order_by(Unit.name).all()


def latin_cultivar_name(form, field):
    """Allow manufacturer Latin lettering, numbers and conventional punctuation.

    Do not silently transliterate user input: official cultivar names sometimes
    differ substantially from phonetic Ukrainian renderings.
    """
    value = (field.data or "").strip()
    if not value:
        return  # Required validator reports an empty name.
    has_latin = False
    for char in value:
        if char.isalpha():
            if not unicodedata.name(char, "").startswith("LATIN "):
                raise ValidationError("Назву сорту або гібрида вводьте латиницею.")
            has_latin = True
        elif char in "0123456789 .-_'()/+&":
            continue
        else:
            raise ValidationError("Використовуйте латинські літери, цифри та звичайні роздільники.")
    if not has_latin:
        raise ValidationError("Назва має містити хоча б одну латинську літеру.")


class SeedForm(FlaskForm):
    name = StringField(
        "Сорт / гібрид",
        filters=[normalize_reference_name],
        validators=[DataRequired(), Length(max=160), latin_cultivar_name],
    )
    category = QuerySelectField(
        "Категорія", query_factory=lambda: Category.query.filter(Category.name.ilike("Насіння %")).order_by(Category.name).all(),
        get_label="name", allow_blank=True, blank_text="— Оберіть категорію —",
        validators=[DataRequired()],
    )
    kind = SelectField(
        "Тип",
        choices=[("Гібрид", "Гібрид"), ("Сорт", "Сорт")],
        validators=[DataRequired()],
    )
    fao = IntegerField(
        "ФАО", validators=[Optional(), NumberRange(min=100, max=700)],
    )
    maturity = StringField(
        "Стиглість", validators=[Optional(), Length(max=120)],
    )
    packaging_unit = QuerySelectField(
        "Одиниці виміру",
        query_factory=_units,
        get_label="name",
        allow_blank=True,
        blank_text="— Оберіть одиницю виміру —",
    )
    submit = SubmitField("Зберегти")


class SeedActionForm(FlaskForm):
    """CSRF-protected archive, restore and delete."""
    pass
