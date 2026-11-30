"""Seed hybrids and varieties, kept separate from crop-protection chemicals."""
from extensions import db


class Seed(db.Model):
    __tablename__ = "seeds"
    __table_args__ = (
        db.UniqueConstraint("manufacturer_id", "crop", "name", name="uq_seed_manufacturer_crop_name"),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(160), nullable=False)
    manufacturer_id = db.Column(db.Integer, db.ForeignKey("manufacturers.id"), nullable=False, index=True)
    culture_id = db.Column(db.Integer, db.ForeignKey("cultures.id"), nullable=True, index=True)
    category_id = db.Column(db.BigInteger().with_variant(db.Integer, "sqlite"), db.ForeignKey("categories.id", ondelete="RESTRICT"), nullable=True, index=True)
    crop = db.Column(db.String(80), nullable=False, index=True)
    kind = db.Column(db.String(20), nullable=False, default="Гібрид")
    crop_use = db.Column(db.String(80), nullable=True)
    fao = db.Column(db.Integer, nullable=True)
    technology = db.Column(db.String(120), nullable=True)
    maturity = db.Column(db.String(120), nullable=True)
    oil_type = db.Column(db.String(100), nullable=True)
    grain_type = db.Column(db.String(100), nullable=True)
    quality_group = db.Column(db.String(100), nullable=True)
    sowing_rate = db.Column(db.Text, nullable=True)
    description = db.Column(db.Text, nullable=True)
    # Canonical packaging unit comes from the Units master dictionary.
    # Retain the previous free-text column only for backwards compatibility.
    packaging_unit_id = db.Column(
        db.Integer, db.ForeignKey("units.id", ondelete="RESTRICT"), nullable=True, index=True,
    )
    packaging = db.Column(db.String(120), nullable=True)
    seed_unit = db.Column(db.String(80), nullable=True)
    source_url = db.Column(db.Text, nullable=True)
    source_listing = db.Column(db.Text, nullable=True)
    source_note = db.Column(db.Text, nullable=True)
    origin_key = db.Column(db.String(120), nullable=True, index=True)
    is_archived = db.Column(db.Boolean, nullable=False, default=False, server_default="false")

    manufacturer = db.relationship("Manufacturer", backref="seed_varieties")
    category = db.relationship("Category")
    culture = db.relationship("Culture", backref="seed_varieties")
    packaging_unit = db.relationship("Unit", backref="seed_packaging_entries")

    def __repr__(self):
        return f"<Seed {self.name} ({self.crop})>"
