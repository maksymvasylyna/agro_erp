"""Separate fertilizer and biostimulant catalogs; no changes to existing Product IDs."""
from extensions import db
from sqlalchemy.orm import declared_attr

BIG_ID = db.BigInteger().with_variant(db.Integer, "sqlite")


class _NutritionFields:
    name = db.Column(db.String(255), nullable=False)
    manufacturer_id = db.Column(BIG_ID, db.ForeignKey("manufacturers.id", ondelete="RESTRICT"), nullable=False, index=True)
    category_id = db.Column(BIG_ID, db.ForeignKey("categories.id", ondelete="RESTRICT"), nullable=False, index=True)
    unit_id = db.Column(BIG_ID, db.ForeignKey("units.id", ondelete="RESTRICT"), nullable=False)
    container = db.Column(db.String(100), nullable=False)
    formulation_name = db.Column(db.String(160), nullable=True)
    composition = db.Column(db.Text, nullable=True)
    # Delimited controlled function codes; not used for classification.
    function_tags = db.Column(db.String(500), nullable=False, default="", server_default="")
    source_url = db.Column(db.Text, nullable=True)
    source_note = db.Column(db.Text, nullable=True)
    is_archived = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    @declared_attr
    def manufacturer(cls):
        return db.relationship("Manufacturer")

    @declared_attr
    def category(cls):
        return db.relationship("Category")

    @declared_attr
    def unit(cls):
        return db.relationship("Unit")

    @property
    def functional_labels(self):
        from .forms import FUNCTIONS
        values = set((self.function_tags or "").split("|"))
        return [label for key, label in FUNCTIONS if key in values]


class Fertilizer(_NutritionFields, db.Model):
    __tablename__ = "fertilizers"
    id = db.Column(BIG_ID, primary_key=True)
    # Record declared nutrient composition as on the official product label.
    nutrient_formula = db.Column(db.String(160), nullable=True)
    __table_args__ = (
        db.UniqueConstraint("manufacturer_id", "name", "category_id", "container",
                            name="uq_fertilizers_commercial_variant"),
    )


class Biostimulant(_NutritionFields, db.Model):
    __tablename__ = "biostimulants"
    id = db.Column(BIG_ID, primary_key=True)
    # The biochemical/biological actives are kept separate from plant nutrients.
    active_basis = db.Column(db.String(255), nullable=True)
    __table_args__ = (
        db.UniqueConstraint("manufacturer_id", "name", "category_id", "container",
                            name="uq_biostimulants_commercial_variant"),
    )
