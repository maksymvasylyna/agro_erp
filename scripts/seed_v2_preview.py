"""Seed only the explicitly isolated V2 preview SQLite with fictional data.

Never call from production wsgi.py. This guard checks both environment flags
and the exact disposable /tmp database pathname before any SQL write.
"""
from decimal import Decimal
import os

from extensions import db
from modules.reference.categories.models import Category
from modules.reference.clusters.models import Cluster
from modules.reference.companies.models import Company
from modules.reference.cultures.models import Culture
from modules.reference.fields.field_models import Field
from modules.reference.fields.season_models import FieldPlanting, FieldSeason, Season
from modules.reference.groups.models import Group
from modules.reference.manufacturers.models import Manufacturer
from modules.reference.products.models import Product
from modules.reference.seeds.models import Seed
from modules.reference.treatment_types.models import TreatmentType
from modules.reference.units.models import Unit

PREVIEW_DB = "/tmp/agro_erp_plan_v2_preview.sqlite"


def seed_demo():
    if os.environ.get("AGROERP_V2_PREVIEW") != "1" or (
        os.environ.get("AGROERP_TEST_INSTANCE") != "1"
    ):
        raise RuntimeError("V2 demo seeding requires explicit preview flags.")
    if os.environ.get("RENDER_DATABASE_URL"):
        raise RuntimeError("Never seed a Render PostgreSQL connection.")
    if db.engine.dialect.name != "sqlite" or db.engine.url.database != PREVIEW_DB:
        raise RuntimeError("V2 demo may only seed the dedicated disposable SQLite.")
    if Cluster.query.filter_by(name="DEMO V2 кластер").first():
        return

    season = Season.query.filter_by(year=2027).one()
    cluster = Cluster(name="DEMO V2 кластер")
    company = Company(name="DEMO V2 господарство", cluster=cluster)
    sunflower = Culture(name="Соняшник — тест")
    wheat = Culture(name="Пшениця озима — тест")
    unit_l = Unit(name="л")
    unit_kg = Unit(name="кг")
    unit_pack = Unit(name="п.о.")
    producer = Manufacturer(name="DEMO V2 виробник")
    seed_category = Category(name="Фунгіциди — тест")
    insect_category = Category(name="Інсектициди — тест")
    fertilizer_category = Category(name="Мікродобрива — тест")
    group = Group(name="DEMO V2 продукти")
    types = [
        TreatmentType(name="Посів"),
        TreatmentType(name="Внесення по вегетації"),
        TreatmentType(name="Підживлення по вегетації"),
        TreatmentType(name="Культивація"),
        TreatmentType(name="Пряме комбайнування"),
    ]
    products = [
        Product(name="DEMO Фунгіцид ALPHA-4014", category=seed_category,
                manufacturer=producer, group=group, unit=unit_l,
                formulation_code="ALPHA-4014", is_archived=False),
        Product(name="DEMO Інсектицид BETA-125", category=insect_category,
                manufacturer=producer, group=group, unit=unit_l,
                formulation_code="BETA-125", is_archived=False),
        Product(name="DEMO Мікродобриво NPK 12-52", category=fertilizer_category,
                manufacturer=producer, group=group, unit=unit_kg,
                formulation_code="12-52", is_archived=False),
    ]
    seeds = [
        Seed(name="DEMO LG SUN 4014", crop="Соняшник",
             culture=sunflower, manufacturer=producer, kind="Гібрид",
             packaging_unit=unit_pack, is_archived=False),
        Seed(name="DEMO LG WHEAT 250", crop="Пшениця озима",
             culture=wheat, manufacturer=producer, kind="Сорт",
             packaging_unit=unit_kg, is_archived=False),
        Seed(name="DEMO БЕЗ ОДИНИЦІ", crop="Соняшник",
             culture=sunflower, manufacturer=producer, kind="Гібрид",
             is_archived=False),
    ]
    db.session.add_all([
        cluster, company, sunflower, wheat, unit_l, unit_kg, unit_pack,
        producer, seed_category, insect_category, fertilizer_category,
        group, *types, *products, *seeds,
    ])
    db.session.flush()
    for index, (crop, area) in enumerate([
        (sunflower, Decimal("82.50")),
        (wheat, Decimal("110.00")),
        (sunflower, Decimal("34.70")),
    ], start=1):
        field = Field(
            name=f"DEMO V2 {index:03d}", company=company, cluster=cluster,
            culture=wheat if index == 1 else crop, area=999.0, is_active=True,
        )
        db.session.add(field)
        db.session.flush()
        field_season = FieldSeason(
            season_id=season.id, field_id=field.id,
            company_id=company.id, cluster_id=cluster.id, area=area,
        )
        db.session.add(field_season)
        db.session.flush()
        db.session.add(FieldPlanting(
            field_season_id=field_season.id,
            culture_id=crop.id, area=area,
        ))
    db.session.commit()
