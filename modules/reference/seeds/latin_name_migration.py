"""Audited, atomic one-time normalisation of 126 LG seed names to Latin.

For the *existing* imported Limagrain seeds, preserve IDs, references, all
other fields, and any user-selected packaging units. No records are added.
"""
import hashlib
import json
import os
from pathlib import Path

from flask import current_app
from sqlalchemy import text

from extensions import db
from modules.reference.seeds.catalog_import import KEY as ORIGINAL_IMPORT_KEY
from modules.reference.seeds.catalog_import import SOURCE, validate_catalog

FLAG = "AGROERP_NORMALIZE_LIMAGRAIN_NAMES_LATIN_ONCE"
FLAG_VALUE = "APPLY_126_VERIFIED_LATIN_NAMES_2026_11_29"
KEY = "limagrain_126_original_latin_names_2026_11_29_v1"


def build_rename_plan(catalog):
    """Strict, reviewable old-to-new identity mapping by official product URL."""
    validate_catalog(catalog)
    if catalog.get("latin_names_verified") != 126:
        raise ValueError("Source does not confirm 126 original Latin names")
    mapped, unique_current, unique_previous = {}, set(), set()
    for entry in catalog["products"]:
        old = entry.get("name_original_uk")
        new = entry["name"]
        if not old or not new or not new.isascii() or not any(c.isalpha() for c in new):
            raise ValueError("Unverified Latin original name")
        if any(c not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 .-_'()/+&" for c in new):
            raise ValueError(f"Unexpected characters in Latin name: {new!r}")
        uri = entry["source_url"].rstrip("/") + "/"
        if uri in mapped:
            raise ValueError(f"Duplicate official URL: {uri}")
        old_key = (entry["crop"].casefold(), old.casefold())
        new_key = (entry["crop"].casefold(), new.casefold())
        if old_key in unique_previous or new_key in unique_current:
            raise ValueError("Duplicate cultivar names under same crop")
        unique_previous.add(old_key)
        unique_current.add(new_key)
        mapped[uri] = {
            "old": old,
            "new": new,
            "crop": entry["crop"],
            "source": entry.get("name_latin_evidence"),
        }
    if len(mapped) != 126:
        raise ValueError("Expected exactly 126 name mappings")
    return mapped


def run_once():
    if os.environ.get(FLAG) != FLAG_VALUE:
        return {"status": "not_requested"}
    if db.engine.dialect.name != "postgresql":
        return {"status": "unsupported_engine"}
    try:
        raw = Path(SOURCE).read_bytes()
        plan = build_rename_plan(json.loads(raw))
        source_hash = hashlib.sha256(raw).hexdigest()
        with db.engine.begin() as conn:
            conn.execute(text("SET LOCAL lock_timeout = '15s'"))
            conn.execute(text("SELECT pg_advisory_xact_lock(381554, 20261129)"))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS public.agroerp_seed_latin_name_audit (
                    operation_key text PRIMARY KEY,
                    executed_at timestamptz NOT NULL DEFAULT current_timestamp,
                    source_sha256 varchar(64) NOT NULL,
                    updated_count integer NOT NULL,
                    before_snapshot jsonb NOT NULL
                )
            """))
            if conn.execute(text("""
                SELECT EXISTS (
                    SELECT 1 FROM public.agroerp_seed_latin_name_audit
                    WHERE operation_key=:key
                )
            """), {"key": KEY}).scalar_one():
                return {"status": "already_applied"}

            # Lock only the previously imported Limagrain seed rows.
            seeds = conn.execute(text("""
                SELECT id, name, crop, source_url, manufacturer_id,
                       packaging_unit_id, origin_key
                  FROM public.seeds
                 WHERE origin_key=:import_key
                 ORDER BY id
                 FOR UPDATE
            """), {"import_key": ORIGINAL_IMPORT_KEY}).mappings().all()
            if len(seeds) != 126:
                raise ValueError(f"Expected 126 imported seeds; found {len(seeds)}")
            by_url = {row["source_url"].rstrip("/") + "/": row for row in seeds}
            if set(by_url) != set(plan):
                raise ValueError("Production URLs differ from verified catalog")
            for url, expected in plan.items():
                row = by_url[url]
                if row["name"] != expected["old"] or row["crop"] != expected["crop"]:
                    raise ValueError(
                        f"Seed {row['id']} was manually renamed or recategorised; "
                        "refusing to overwrite user changes"
                    )

            snapshot = conn.execute(text("""
                SELECT COALESCE(
                    jsonb_agg(to_jsonb(s) ORDER BY s.id), '[]'::jsonb
                )
                  FROM public.seeds s
                 WHERE s.origin_key=:import_key
            """), {"import_key": ORIGINAL_IMPORT_KEY}).scalar_one()

            changed = 0
            for url, expected in plan.items():
                row = by_url[url]
                updated = conn.execute(text("""
                    UPDATE public.seeds
                       SET name=:new_name
                     WHERE id=:id
                       AND name=:old_name
                       AND source_url=:source_url
                       AND origin_key=:import_key
                """), {
                    "id": row["id"],
                    "new_name": expected["new"],
                    "old_name": expected["old"],
                    "source_url": row["source_url"],
                    "import_key": ORIGINAL_IMPORT_KEY,
                }).rowcount
                if updated != 1:
                    raise RuntimeError(f"Unexpected update result for seed {row['id']}")
                changed += updated
            if changed != 126:
                raise RuntimeError(f"Updated {changed}, expected 126")

            post = conn.execute(text("""
                SELECT COUNT(*) AS n,
                       COUNT(*) FILTER(WHERE name ~ '[А-Яа-яІіЇїЄєҐґ]') AS cyrillic,
                       COUNT(DISTINCT source_url) AS urls
                  FROM public.seeds
                 WHERE origin_key=:import_key
            """), {"import_key": ORIGINAL_IMPORT_KEY}).mappings().one()
            if dict(post) != {"n": 126, "cyrillic": 0, "urls": 126}:
                raise ValueError(f"Final state mismatch: {dict(post)}")

            conn.execute(text("""
                INSERT INTO public.agroerp_seed_latin_name_audit
                    (operation_key, source_sha256, updated_count, before_snapshot)
                VALUES (:key, :hash, :count, CAST(:snapshot AS jsonb))
            """), {
                "key": KEY,
                "hash": source_hash,
                "count": changed,
                "snapshot": json.dumps(snapshot, ensure_ascii=False, default=str),
            })
            return {"status": "updated", "updated": changed}
    except Exception:
        current_app.logger.exception("Limagrain Latin name migration rolled back")
        return {"status": "failed_rolled_back"}
