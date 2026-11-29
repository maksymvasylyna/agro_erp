"""Guarded one-time official Limagrain seed catalog import.

No changes to chemical products, plans, planted fields, or other manufacturers.
Only inserts a dedicated seed manufacturer if needed and 126 new seed records.
The operation is atomic, idempotent, audited, and disabled by default.
"""
import hashlib
import json
import os
from collections import Counter
from pathlib import Path

from flask import current_app
from sqlalchemy import text

from extensions import db

FLAG = "AGROERP_IMPORT_LIMAGRAIN_SEEDS_2026_ONCE"
FLAG_VALUE = "IMPORT_126_OFFICIAL_LIMAGRAIN_SEEDS_20261129"
KEY = "limagrain_ua_full_seed_index_2026_11_29_v1"
SOURCE = Path(__file__).with_name("limagrain_ua_official_catalog_2026.json")
EXPECTED = {
    "Кукурудза на зерно": 21,
    "Кукурудза на силос": 7,
    "Соняшник": 37,
    "Ріпак озимий": 34,
    "Пшениця": 17,
    "Ячмінь": 8,
    "Горох": 2,
}


def validate_catalog(payload):
    rows = payload["products"]
    if payload.get("manufacturer") != "Limagrain" or len(rows) != 126:
        raise ValueError("Expected exactly 126 Limagrain seeds")
    if payload.get("registration_verified") is not False or payload.get("availability_verified") is not False:
        raise ValueError("Unsupported registration or sales availability claim")
    if Counter(x["crop"] for x in rows) != Counter(EXPECTED):
        raise ValueError("Crop counts changed since source verification")
    if payload.get("detail_processed_count") != 126:
        raise ValueError("Not all official product pages have been inspected")
    urls = set()
    names = set()
    for row in rows:
        if not row.get("detail_verified") or not row.get("name") or not row.get("maturity"):
            raise ValueError("Missing verified cultivar identity and maturity")
        key = (row["crop"].casefold(), row["name"].strip().casefold())
        if key in names:
            raise ValueError(f"Duplicate seed name: {key}")
        names.add(key)
        url = row.get("source_url", "").rstrip("/")
        if not url.startswith("https://lgseeds.com.ua/product/") or url in urls:
            raise ValueError(f"Invalid or duplicate official page: {url}")
        urls.add(url)
        if row.get("container") is not None or row.get("seed_unit") is not None:
            raise ValueError("Seed packaging cannot be inferred without source confirmation")
        if row.get("fao") is not None:
            if not row["crop"].startswith("Кукурудза") or not (100 <= row["fao"] <= 700):
                raise ValueError("FAO is only valid for maize")
        elif row["crop"].startswith("Кукурудза"):
            raise ValueError("Missing sourced FAO for maize")
        expected_kind = "Сорт" if row["crop"] in {"Пшениця", "Ячмінь", "Горох"} else "Гібрид"
        if row["kind"] != expected_kind:
            raise ValueError("Seed type does not match source crop")
    return True


def run_once():
    if os.environ.get(FLAG) != FLAG_VALUE:
        return {"status": "not_requested"}
    if db.engine.dialect.name != "postgresql":
        return {"status": "unsupported_engine"}
    try:
        raw = SOURCE.read_bytes()
        payload = json.loads(raw)
        validate_catalog(payload)
        fingerprint = hashlib.sha256(raw).hexdigest()
        with db.engine.begin() as conn:
            conn.execute(text("SET LOCAL lock_timeout = '15s'"))
            conn.execute(text("SELECT pg_advisory_xact_lock(381550, 20261129)"))
            conn.execute(text("""
                CREATE TABLE IF NOT EXISTS public.agroerp_seed_catalog_imports (
                    operation_key text PRIMARY KEY,
                    executed_at timestamptz NOT NULL DEFAULT current_timestamp,
                    source_sha256 varchar(64) NOT NULL,
                    inserted_count integer NOT NULL,
                    source_snapshot jsonb NOT NULL
                )
            """))
            already = conn.execute(text("""
                SELECT EXISTS(SELECT 1 FROM public.agroerp_seed_catalog_imports
                    WHERE operation_key=:key)
            """), {"key": KEY}).scalar_one()
            if already:
                return {"status": "already_imported"}

            conn.execute(text("LOCK TABLE public.seeds IN SHARE ROW EXCLUSIVE MODE"))
            before = conn.execute(text("SELECT COUNT(*) FROM public.seeds")).scalar_one()
            if before != 0:
                raise ValueError(f"Seed directory is not empty (count={before}); refusing bulk insert")
            existing = conn.execute(text("""
                SELECT id FROM public.manufacturers
                WHERE lower(name)=lower('Limagrain') ORDER BY id LIMIT 1
            """)).scalar()
            manufacturer_id = existing or conn.execute(text("""
                INSERT INTO public.manufacturers(name)
                VALUES ('Limagrain') RETURNING id
            """)).scalar_one()
            culture_by_name = {
                r["name"].casefold(): r["id"] for r in conn.execute(text("""
                    SELECT id, name FROM public.cultures
                """)).mappings()
            }
            insert = text("""
                INSERT INTO public.seeds (
                    name, manufacturer_id, culture_id, crop, kind, crop_use,
                    fao, technology, maturity, oil_type, grain_type, quality_group,
                    sowing_rate, description, packaging, seed_unit,
                    source_url, source_listing, source_note, origin_key, is_archived
                ) VALUES (
                    :name, :manufacturer_id, :culture_id, :crop, :kind, :crop_use,
                    :fao, :technology, :maturity, :oil_type, :grain_type, :quality_group,
                    :sowing_rate, :description, NULL, NULL,
                    :source_url, :source_listing, :source_note, :origin_key, false
                )
            """)
            changed = 0
            for row in payload["products"]:
                values = {field: row.get(field) for field in (
                    "name", "crop", "kind", "crop_use", "fao", "technology",
                    "maturity", "oil_type", "grain_type", "quality_group",
                    "sowing_rate", "description", "source_url",
                    "source_listing", "source_note",
                )}
                values.update(
                    manufacturer_id=manufacturer_id,
                    culture_id=culture_by_name.get(row["crop"].casefold()),
                    origin_key=KEY,
                )
                changed += conn.execute(insert, values).rowcount
            if changed != 126:
                raise RuntimeError(f"Expected 126 inserts, got {changed}")
            post = conn.execute(text("""
                SELECT COUNT(*) AS n, COUNT(DISTINCT source_url) AS u,
                       COUNT(*) FILTER(WHERE is_archived) AS archived,
                       COUNT(*) FILTER(WHERE packaging IS NOT NULL) AS filled_packages
                FROM public.seeds
            """)).mappings().one()
            if dict(post) != {"n": 126, "u": 126, "archived": 0, "filled_packages": 0}:
                raise RuntimeError(f"Unexpected import state: {dict(post)}")
            conn.execute(text("""
                INSERT INTO public.agroerp_seed_catalog_imports
                    (operation_key, source_sha256, inserted_count, source_snapshot)
                VALUES (:key, :hash, 126, CAST(:snapshot AS jsonb))
            """), {
                "key": KEY, "hash": fingerprint,
                "snapshot": json.dumps(payload, ensure_ascii=False),
            })
            return {"status": "imported", "inserted": changed, "manufacturer_id": manufacturer_id}
    except Exception:
        current_app.logger.exception("Limagrain seed catalog import rolled back")
        return {"status": "failed_rolled_back"}
