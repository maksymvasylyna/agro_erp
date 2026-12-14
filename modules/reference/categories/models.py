from extensions import db

class Category(db.Model):
    __tablename__ = 'categories'  # ✅ Додаєш правильну назву таблиці!

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False, unique=True)
    # Each category belongs to exactly one TMC dictionary. Existing IDs stay.
    directory = db.Column(db.String(32), nullable=False, default="product",
                          server_default="product", index=True)
    # Historical mixed-category IDs remain for old product audit, but can no
    # longer be assigned to newly created TMC records.
    is_deprecated = db.Column(db.Boolean, nullable=False, default=False,
                              server_default="false")

    def __repr__(self):
        return f"<Category {self.name}>"
