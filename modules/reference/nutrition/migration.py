"""Additive, idempotent directory scopes and starting taxonomy.

The original Product and Seed rows are deliberately never moved or deleted.
Mixed categories remain legacy/product until item-by-item review. Entries from
the product catalog are staged for a later explicit migration, not reclassified.
"""
from sqlalchemy import text
from extensions import db

SEED = (
    ("NPK", "fertilizer"),
    ("Азотні добрива", "fertilizer"),
    ("Мікродобрива", "fertilizer"),
    ("Фосфорні добрива", "fertilizer"),
    ("Калійні добрива", "fertilizer"),
    ("Комплексні добрива", "fertilizer"),
    ("Органічні добрива", "fertilizer"),
    ("Органо-мінеральні добрива", "fertilizer"),
    ("Кальцієві добрива", "fertilizer"),
    ("Магнієві добрива", "fertilizer"),
    ("Сірковмісні добрива", "fertilizer"),
    ("Інші спеціальні добрива", "fertilizer"),
    ("Амінокислотні біостимулятори", "biostimulant"),
    ("Гумінові та фульвові біостимулятори", "biostimulant"),
    ("Екстракти водоростей", "biostimulant"),
    ("Мікробні біостимулятори", "biostimulant"),
    ("Комплексні біостимулятори", "biostimulant"),
    ("Інші біостимулятори", "biostimulant"),
)
OPERATION = "anna_nutrition_directories_taxonomy_v1_20261214"


def ensure_schema():
    """Run before db.create_all() so existing categories gain a scope column."""
    if db.engine.dialect.name != "postgresql":
        # On a fresh SQLite test database db.create_all creates category.directory.
        return {"status": "create_all_on_fresh_database"}
    with db.engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(381529, 20261228)"))
        conn.execute(text("""
          ALTER TABLE public.categories
          ADD COLUMN IF NOT EXISTS directory varchar(32) NOT NULL DEFAULT 'product'
        """))
        conn.execute(text("""
          ALTER TABLE public.categories
          ADD COLUMN IF NOT EXISTS is_deprecated boolean NOT NULL DEFAULT false
        """))
        conn.execute(text("""
          CREATE TABLE IF NOT EXISTS public.anna_nutrition_schema_audit (
            operation_key text PRIMARY KEY,
            executed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            seeded_categories integer NOT NULL
          )
        """))
        prior = conn.execute(text("""
          SELECT seeded_categories FROM public.anna_nutrition_schema_audit
          WHERE operation_key=:key
        """), {"key": OPERATION}).scalar()
        if prior is not None:
            return {"status": "already_applied", "seeded": prior}
        total_before = conn.execute(text("SELECT count(*) FROM public.products")).scalar_one()
        seeds_before = conn.execute(text("SELECT count(*) FROM public.seeds")).scalar_one()
        # Unambiguously seed categories; do not change any category IDs.
        conn.execute(text("""
          UPDATE public.categories SET directory='seed'
          WHERE name LIKE 'Насіння %' AND directory='product'
        """))
        created = 0
        for name, scope in SEED:
            current = conn.execute(text("""
              SELECT id, directory FROM public.categories WHERE name=:name
            """), {"name": name}).mappings().first()
            if current is None:
                conn.execute(text("""
                  INSERT INTO public.categories (name,directory)
                  VALUES (:name,:scope)
                """), {"name": name, "scope": scope})
                created += 1
            elif current["directory"] == scope:
                pass
            elif (current["directory"] == "product"
                  and name in ("NPK", "Азотні добрива", "Мікродобрива")):
                conn.execute(text("""
                  UPDATE public.categories SET directory=:scope WHERE id=:id
                """), {"scope": scope, "id": current["id"]})
            else:
                raise RuntimeError(f"Category scope collision: {name}")
        # Record pending migrations without changing any products. These are
        # review candidates only, NOT decisions about final material type.
        conn.execute(text("""
          CREATE TABLE IF NOT EXISTS public.anna_nutrition_review_queue (
            product_id bigint PRIMARY KEY REFERENCES public.products(id),
            original_name text NOT NULL,
            original_category_id bigint,
            original_group_id bigint,
            review_status varchar(40) NOT NULL DEFAULT 'pending',
            proposed_directory varchar(32),
            reviewer_note text,
            created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (review_status IN ('pending','approved','rejected'))
          )
        """))
        conn.execute(text("""
          INSERT INTO public.anna_nutrition_review_queue
            (product_id, original_name, original_category_id, original_group_id)
          SELECT p.id, p.name, p.category_id, p.group_id
          FROM public.products p
          JOIN public.groups g ON g.id = p.group_id
          WHERE p.is_archived IS FALSE
            AND g.name IN ('Добрива','Коректори живлення','Стимулятори росту')
          ON CONFLICT (product_id) DO NOTHING
        """))
        after_products=conn.execute(text("SELECT count(*) FROM public.products")).scalar_one()
        after_seeds=conn.execute(text("SELECT count(*) FROM public.seeds")).scalar_one()
        if (total_before, seeds_before) != (after_products, after_seeds):
            raise RuntimeError("Existing product/seed counts changed unexpectedly")
        conn.execute(text("""
          INSERT INTO public.anna_nutrition_schema_audit(operation_key,seeded_categories)
          VALUES (:key,:created)
        """), {"key": OPERATION, "created": created})
        return {"status": "applied", "seeded": created}
