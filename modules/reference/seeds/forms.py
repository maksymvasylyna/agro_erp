"""Compact seed form: only the six planning fields are editable."""
from flask_wtf import FlaskForm
from wtforms import StringField, IntegerField, SelectField, SubmitField
from wtforms.validators import DataRequired, Length, Optional, NumberRange

from modules.reference.shared_crud import normalize_reference_name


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
    packaging = StringField(
        "Фасування", validators=[Optional(), Length(max=120)],
    )
    submit = SubmitField("Зберегти")


class SeedActionForm(FlaskForm):
    """CSRF-protected archive, restore and delete."""
    pass
