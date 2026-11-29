"""Compact seed form: only the six planning fields are editable."""
from flask_wtf import FlaskForm
from wtforms import StringField, IntegerField, SelectField, SubmitField
from wtforms.validators import DataRequired, Length, Optional, NumberRange

from modules.reference.shared_crud import normalize_reference_name
from modules.reference.units.models import Unit
from wtforms_sqlalchemy.fields import QuerySelectField


def _units():
    """Always load unit options from the canonical Units dictionary."""
    return Unit.query.order_by(Unit.name).all()


class SeedForm(FlaskForm):
    name = StringField(
        "Сорт / гібрид",
        filters=[normalize_reference_name],
        validators=[DataRequired(), Length(max=160)],
    )
    crop = StringField(
        "Культура",
        filters=[normalize_reference_name],
        validators=[DataRequired(), Length(max=80)],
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
        "Фасування",
        query_factory=_units,
        get_label="name",
        allow_blank=True,
        blank_text="— Оберіть одиницю виміру —",
    )
    submit = SubmitField("Зберегти")


class SeedActionForm(FlaskForm):
    """CSRF-protected archive, restore and delete."""
    pass
