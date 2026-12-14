"""Shared CSRF-protected forms for two independent nutrition dictionaries."""
import unicodedata

from flask_wtf import FlaskForm
from wtforms import StringField, TextAreaField, SelectMultipleField, SubmitField
from wtforms.validators import DataRequired, Length, Optional, ValidationError
from wtforms_sqlalchemy.fields import QuerySelectField

from modules.reference.categories.models import Category
from modules.reference.manufacturers.models import Manufacturer
from modules.reference.units.models import Unit
from modules.reference.shared_crud import normalize_reference_name

FUNCTIONS = [
    ("antistress", "Антистресова дія"),
    ("rooting", "Коренеутворення"),
    ("nutrition_uptake", "Покращення засвоєння живлення"),
    ("growth", "Стимуляція фізіологічних процесів"),
    ("recovery", "Відновлення після стресу"),
    ("soil", "Поліпшення властивостей ґрунту"),
]


def latin_name(form, field):
    name = (field.data or "").strip()
    has_latin = False
    for ch in name:
        if ch.isalpha():
            if not unicodedata.name(ch, "").startswith("LATIN "):
                raise ValidationError(
                    "Торгову назву вкажіть латиницею за офіційною етикеткою. "
                    "Не транслітеруйте самостійно."
                )
            has_latin = True
        elif ch not in "0123456789 .-_'()/+&%,:":
            raise ValidationError("У назві використайте латинські літери й звичайні роздільники.")
    if name and not has_latin:
        raise ValidationError("Назва повинна містити латинські літери.")


def _choices(model):
    return lambda: model.query.order_by(model.name).all()


class NutritionForm(FlaskForm):
    name = StringField("Торгова назва латиницею",
                       filters=[normalize_reference_name],
                       validators=[DataRequired(), Length(max=255), latin_name])
    category = QuerySelectField(
        "Категорія", query_factory=_choices(Category), get_label="name",
        allow_blank=True, blank_text="— Оберіть категорію —",
        validators=[DataRequired()],
    )
    manufacturer = QuerySelectField(
        "Виробник", query_factory=_choices(Manufacturer), get_label="name",
        allow_blank=True, blank_text="— Оберіть виробника —",
        validators=[DataRequired()],
    )
    unit = QuerySelectField(
        "Одиниця виміру", query_factory=_choices(Unit), get_label="name",
        allow_blank=True, blank_text="— Оберіть одиницю —",
        validators=[DataRequired()],
    )
    container = StringField("Фасування / тара", filters=[normalize_reference_name],
                            validators=[DataRequired(), Length(max=100)])
    formulation_name = StringField("Препаративна форма",
                                   validators=[Optional(), Length(max=160)])
    composition = TextAreaField(
        "Склад / концентрації за офіційною етикеткою",
        validators=[Optional(), Length(max=5000)])
    nutrient_formula = StringField(
        "Формула NPK / елементів (лише для добрив)",
        validators=[Optional(), Length(max=160)])
    active_basis = StringField(
        "Основа дії (лише для біостимуляторів)",
        validators=[Optional(), Length(max=255)])
    function_tags = SelectMultipleField(
        "Додаткові функції (не визначають категорію)",
        choices=FUNCTIONS, validators=[Optional()])
    source_url = StringField("Посилання на офіційне джерело",
                             validators=[Optional(), Length(max=2000)])
    source_note = TextAreaField("Примітка до джерела / перевірки",
                                validators=[Optional(), Length(max=5000)])
    submit = SubmitField("Зберегти")


class NutritionActionForm(FlaskForm):
    """Separate form ensures CSRF validation for archive and restore."""
    pass
