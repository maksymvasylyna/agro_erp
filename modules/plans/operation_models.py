"""Phase 3: ordered plan operations and source-verified material lines.

THIS MODULE IS INTENTIONALLY NOT IMPORTED BY create_app() YET.
The live PostgreSQL has neither of these new tables. The model is tested
against disposable SQLite until an explicitly reviewed migration is executed
after a verified PostgreSQL backup/restore. Import it deliberately in phase 3
tests; do not register it with production's automatic db.create_all().

Existing plans/treatments and treatment_types are left unchanged.
"""
from datetime import datetime

from extensions import db

# Production keys: plans/products/treatment_types/units are BIGINT while
# seeds are INTEGER. SQLite needs INTEGER for generated PK test fixtures.
BIG_ID = db.BigInteger().with_variant(db.Integer, "sqlite")


class PlanOperation(db.Model):
    """One numbered *execution* in a plan; zero or many distinct TMC lines."""

    __tablename__ = "plan_operations"

    id = db.Column(BIG_ID, primary_key=True)
    plan_id = db.Column(
        BIG_ID,
        db.ForeignKey("plans.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    treatment_type_id = db.Column(
        BIG_ID,
        db.ForeignKey("treatment_types.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    position = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    # Current "Види обробітку" is the ONLY source of the operation name.
    treatment_type = db.relationship("TreatmentType")
    plan = db.relationship(
        "Plan",
        backref=db.backref(
            "operations",
            cascade="all, delete-orphan",
            order_by="PlanOperation.position",
        ),
    )
    materials = db.relationship(
        "PlanMaterial",
        back_populates="operation",
        cascade="all, delete-orphan",
        order_by="PlanMaterial.position",
    )

    __table_args__ = (
        db.UniqueConstraint("plan_id", "position", name="uq_plan_operation_position"),
        db.CheckConstraint("position > 0", name="ck_plan_operation_position_positive"),
    )


class PlanMaterial(db.Model):
    """One TMC on one operation, exactly one source FK (seed OR product)."""

    __tablename__ = "plan_operation_materials"

    id = db.Column(BIG_ID, primary_key=True)
    operation_id = db.Column(
        BIG_ID,
        db.ForeignKey("plan_operations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    position = db.Column(db.Integer, nullable=False)
    # Two real FKs prevent wrong typed keys and dangling material references.
    # Additional sources can be introduced by an explicit schema change.
    seed_id = db.Column(
        db.Integer, db.ForeignKey("seeds.id", ondelete="RESTRICT"),
        nullable=True, index=True,
    )
    product_id = db.Column(
        BIG_ID, db.ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=True, index=True,
    )
    unit_id = db.Column(
        BIG_ID, db.ForeignKey("units.id", ondelete="RESTRICT"),
        nullable=False,
    )
    # Decimal avoids float rounding and no conversion between units is inferred.
    rate = db.Column(db.Numeric(18, 6), nullable=False)
    quantity = db.Column(db.Numeric(22, 3), nullable=False)
    # Audit snapshots: later directory renames do not rewrite historical lines.
    material_name_snapshot = db.Column(db.String(255), nullable=False)
    unit_name_snapshot = db.Column(db.String(100), nullable=False)

    operation = db.relationship("PlanOperation", back_populates="materials")
    seed = db.relationship("Seed")
    product = db.relationship("Product")
    unit = db.relationship("Unit")

    __table_args__ = (
        db.UniqueConstraint(
            "operation_id", "position", name="uq_plan_material_position"
        ),
        db.CheckConstraint(
            "position > 0", name="ck_plan_material_position_positive"
        ),
        db.CheckConstraint("rate > 0", name="ck_plan_material_rate_positive"),
        db.CheckConstraint(
            "quantity > 0", name="ck_plan_material_quantity_positive"
        ),
        db.CheckConstraint(
            "(seed_id IS NOT NULL AND product_id IS NULL) OR "
            "(seed_id IS NULL AND product_id IS NOT NULL)",
            name="ck_plan_material_one_source",
        ),
    )

    @property
    def material_key(self):
        if self.seed_id is not None and self.product_id is None:
            return f"seed:{self.seed_id}"
        if self.product_id is not None and self.seed_id is None:
            return f"product:{self.product_id}"
        raise ValueError("Некоректне джерело матеріалу.")
