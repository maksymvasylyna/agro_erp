"""Create/edit seed hybrid/variety forms; keep source and seed pack explicit."""
from flask_wtf import FlaskForm
from wtforms import StringField, TextAreaField, IntegerField, SelectField, SubmitField
from wtforms.validators import DataRequired, Length, Optional, NumberRange, URL
from wtforms_sqlalchemy.fields import QuerySelectField

from modules.reference.manufacturers.models import Manufacturer
from modules.reference.shared_crud import normalize_reference_name


def _manufacturers():
    return Manufacturer.query.order_by(Manufacturer.name).all()


class SeedForm(FlaskForm):
    name = StringField(
        "Назва гібрида / сорту", filters=[normalize_reference_name],
        validators=[DataRequired(), Length(max=160)],
    )
    manufacturer = QuerySelectField(
        "Виробник", query_factory=_manufacturers, get_label="name",
        allow_blank=True, blank_text="— Оберіть виробника —",
        validators=[DataRequired()],
    )
    crop = StringField(
        "Культура", filters=[normalize_reference_name],
        validators=[DataRequired(), Length(max=80)],
    )
    kind = SelectField(
        "Тип", choices=[("Гібрид", "Гібрид"), ("Сорт", "Сорт")],
        validators=[DataRequired()],
    )
    fao = IntegerField(
        "ФАО (тільки кукурудза)", validators=[Optional(), NumberRange(min=100, max=700)],
    )
    technology = StringField("Технологія вирощування", validators=[Optional(), Length(max=120)])
    maturity = StringField("Група стиглості", validators=[Optional(), Length(max=120)])
    crop_use = StringField("Призначення", validators=[Optional(), Length(max=80)])
    oil_type = StringField("Тип олії (для соняшнику)", validators=[Optional(), Length(max=100)])
    grain_type = StringField("Тип зерна", validators=[Optional(), Length(max=100)])
    quality_group = StringField("Група якості", validators=[Optional(), Length(max=100)])
    sowing_rate = TextAreaField("Рекомендована густота / норма висіву", validators=[Optional(), Length(max=2500)])
    packaging = StringField("Фасування (підтверджене)", validators=[Optional(), Length(max=120)])
    seed_unit = StringField("Посівна одиниця (підтверджена)", validators=[Optional(), Length(max=80)])
    description = TextAreaField("Агрономічна характеристика", validators=[Optional(), Length(max=5000)])
    source_url = StringField("Посилання на джерело", validators=[Optional(), URL(require_tld=True), Length(max=2048)])
    submit = SubmitField("Зберегти")


class SeedActionForm(FlaskForm):
    """CSRF-protected archive, restore and delete."""
    pass
