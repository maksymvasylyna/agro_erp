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
