"""Idempotent additive migration: seeds.packaging_unit_id -> units.id.

Run after db.create_all() so it also works for new SQLite test databases.
Preserves every existing seed, including legacy free-text packaging.
"""
from sqlalchemy import text
from extensions import db


def ensure_schema():
    if db.engine.dialect.name != "postgresql":
        # Fresh SQLite databases create the FK from the Seed model.
        return
    with db.engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(381552, 20261129)"))
        conn.execute(text("""
            ALTER TABLE public.seeds
            ADD COLUMN IF NOT EXISTS packaging_unit_id INTEGER
        """))
        exists = conn.execute(text("""
            SELECT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname='seeds_packaging_unit_id_fkey'
                  AND conrelid='public.seeds'::regclass
            )
        """)).scalar_one()
        if not exists:
            conn.execute(text("""
                ALTER TABLE public.seeds
                ADD CONSTRAINT seeds_packaging_unit_id_fkey
                FOREIGN KEY (packaging_unit_id)
                REFERENCES public.units(id) ON DELETE RESTRICT
            """))
        conn.execute(text("""
            CREATE INDEX IF NOT EXISTS ix_seeds_packaging_unit_id
            ON public.seeds(packaging_unit_id)
        """))
        # Only convert old text that EXACTLY matches a real unit name.
        # All other old packaging values remain intact, never guessed.
        conn.execute(text("""
            UPDATE public.seeds AS s
               SET packaging_unit_id = u.id
              FROM public.units AS u
             WHERE s.packaging_unit_id IS NULL
               AND s.packaging = u.name
        """))

        # Shared dictionary: BIGINT matches the existing PostgreSQL categories PK.
        from .category_mapping import CROP_TO_CATEGORY
        conn.execute(text("ALTER TABLE public.seeds ADD COLUMN IF NOT EXISTS category_id BIGINT"))
        if not conn.execute(text("""SELECT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='seeds_category_id_fkey' AND conrelid='public.seeds'::regclass)""")).scalar_one():
            conn.execute(text("ALTER TABLE public.seeds ADD CONSTRAINT seeds_category_id_fkey FOREIGN KEY (category_id) REFERENCES public.categories(id) ON DELETE RESTRICT"))
        conn.execute(text("CREATE INDEX IF NOT EXISTS ix_seeds_category_id ON public.seeds(category_id)"))
        for crop, category in CROP_TO_CATEGORY.items():
            conn.execute(text("""INSERT INTO public.categories (name) SELECT :category WHERE NOT EXISTS (SELECT 1 FROM public.categories WHERE lower(name)=lower(:category)) AND EXISTS (SELECT 1 FROM public.seeds WHERE crop=:crop AND category_id IS NULL)"""), {"crop": crop, "category": category})
            conn.execute(text("""UPDATE public.seeds SET category_id=(SELECT min(id) FROM public.categories WHERE lower(name)=lower(:category)) WHERE crop=:crop AND category_id IS NULL"""), {"crop": crop, "category": category})
