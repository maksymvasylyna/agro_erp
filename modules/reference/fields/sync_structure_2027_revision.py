"""Guarded one-shot reconciliation of the 2027 field structure (18 Nov 2026).

The full previous and revised snapshots are retained in Git for audit.
Mutate only eight changed 2027 crop areas and remove the three absent
2027 seasonal records. Permanent dictionary fields and other years stay.
"""
import json
import os
from decimal import Decimal
from pathlib import Path

from sqlalchemy import text
from extensions import db
from modules.reference.fields.import_structure_2027 import _source, CULTURE_ALIASES

ENV_NAME = "AGROERP_SYNC_2027_REVISION_ONCE"
ENV_TOKEN = "APPLY_VERIFIED_2027_REVISION_2026_11_18"
OPERATION = "structure_2027_revision_2026_11_18"
EXPECTED_REMOVED = {"ПЧ1 025/2", "ППО 026", "ЧК1 011/2"}
EXPECTED_UPDATED = {
    "ГЗО 018": ("41.72", "32.64"),
    "ЧК1 007": ("67.50", "65.50"),
    "ЧК1 008": ("33.45", "30.85"),
    "ЧК1 009": ("66.05", "68.75"),
    "ЧК1 010": ("56.00", "61.00"),
    "ЧК1 012": ("7.00", "10.20"),
    "ЧК2 009": ("53.13", "50.18"),
    "ЧК3 006": ("7.00", "7.70"),
}
OLD_TOTAL = Decimal("34238.87")
NEW_TOTAL = Decimal("34142.59")


def _row_map(rows):
    result = {}
    for item in rows:
        key = item["field"]
        if key in result or not item["company"] or not item["culture"]:
            raise ValueError("Invalid/duplicate source field: " + key)
        area = Decimal(item["area"])
        if area <= 0 or area != area.quantize(Decimal("0.01")):
            raise ValueError("Invalid source area for field: " + key)
        result[key] = item
    return result


def _revision():
    filename = Path(__file__).parent / "import_data" / "structure_2027_revision_2026_11_18.json"
    payload = json.loads(filename.read_text(encoding="utf-8"))
    if payload["season"] != 2027 or payload["row_count"] != 544:
        raise RuntimeError("2027 revision header/row count changed")
    old = _row_map(_source())
    new = _row_map(payload["rows"])
    if len(old) != 547 or len(new) != 544:
        raise RuntimeError("Unexpected number of revision records")

    total_old = sum((Decimal(x["area"]) for x in old.values()), Decimal("0.00"))
    total_new = sum((Decimal(x["area"]) for x in new.values()), Decimal("0.00"))
    if total_old != OLD_TOTAL or total_new != NEW_TOTAL:
        raise RuntimeError("2027 revision control totals do not match the source")

    removed = set(old) - set(new)
    added = set(new) - set(old)
    updated = {
        field for field in set(old) & set(new)
        if old[field]["area"] != new[field]["area"]
        or old[field]["company"] != new[field]["company"]
        or old[field]["culture"] != new[field]["culture"]
    }
    if removed != EXPECTED_REMOVED or added or updated != set(EXPECTED_UPDATED):
        raise RuntimeError("Unexpected field changes in 2027 revision")
    for field, (before, after) in EXPECTED_UPDATED.items():
        if old[field]["area"] != before or new[field]["area"] != after:
            raise RuntimeError("Unexpected revised area for " + field)
        if (old[field]["company"] != new[field]["company"]
                or old[field]["culture"] != new[field]["culture"]):
            raise RuntimeError("Unexpected ownership/crop change for " + field)
    return old, new


def apply_revision():
    """All-or-nothing year-specific sync, verified before and after writes."""
    old, new = _revision()
    with db.engine.begin() as conn:
        if db.engine.dialect.name == "postgresql":
            conn.execute(text("SELECT pg_advisory_xact_lock(2027, 547)"))

        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS agroerp_structure_revisions (
                operation_key text PRIMARY KEY,
                season_year integer NOT NULL,
                before_count integer NOT NULL,
                after_count integer NOT NULL,
                before_area text NOT NULL,
                after_area text NOT NULL,
                details text NOT NULL,
                created_at timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """))
        if conn.execute(text("""
            SELECT 1 FROM agroerp_structure_revisions WHERE operation_key=:key
        """), {"key": OPERATION}).first():
            return {"already_applied": True}

        season = conn.execute(text("""
            SELECT id, is_closed FROM seasons WHERE year=2027
        """)).mappings().one_or_none()
        if not season or season["is_closed"]:
            raise RuntimeError("Cannot reconcile missing/closed 2027 season")

        if not conn.execute(text("""
            SELECT 1 FROM agroerp_structure_corrections
            WHERE operation_key='correct_2027_MT0_002_MT1_002_2026_11_17'
        """)).first():
            raise RuntimeError("The previous full 2027 correction is not installed")

        def existing_records():
            return conn.execute(text("""
                SELECT fs.id AS record_id,fs.field_id,fs.area AS field_area,
                       f.name AS field,c.name AS company,
                       fp.id AS planting_id,fp.area AS planted_area,
                       cu.name AS culture
                FROM field_seasons fs
                JOIN fields f ON f.id=fs.field_id
                JOIN companies c ON c.id=fs.company_id
                LEFT JOIN field_plantings fp ON fp.field_season_id=fs.id
                LEFT JOIN cultures cu ON cu.id=fp.culture_id
                WHERE fs.season_id=:season ORDER BY f.name,fp.id
            """), {"season": season["id"]}).mappings().all()

        before = existing_records()
        if len(before) != 547 or len({r["field"] for r in before}) != 547:
            raise RuntimeError("2027 database has changed field/planting cardinality")

        by_field = {r["field"]: r for r in before}
        if set(by_field) != set(old):
            raise RuntimeError("2027 database field list differs from baseline source")

        def check_record(record, source):
            return (
                record["planting_id"] is not None
                and record["company"] == source["company"]
                and record["culture"] == CULTURE_ALIASES.get(
                    source["culture"], source["culture"]
                )
                and Decimal(str(record["field_area"])) == Decimal(source["area"])
                and Decimal(str(record["planted_area"])) == Decimal(source["area"])
            )

        for name, entry in old.items():
            if not check_record(by_field[name], entry):
                raise RuntimeError("2027 database diverged from prior snapshot at " + name)

        actions = []
        for field in sorted(EXPECTED_UPDATED):
            entry = new[field]
            record = by_field[field]
            area = entry["area"]
            first = conn.execute(text("""
                UPDATE field_seasons SET area=:area
                WHERE id=:id AND season_id=:season
            """), {"area": area, "id": record["record_id"], "season": season["id"]})
            second = conn.execute(text("""
                UPDATE field_plantings SET area=:area
                WHERE id=:id AND field_season_id=:record
            """), {"area": area, "id": record["planting_id"], "record": record["record_id"]})
            if first.rowcount != 1 or second.rowcount != 1:
                raise RuntimeError("Unexpected area update count for " + field)
            actions.append({
                "action": "area", "field": field,
                "before": old[field]["area"], "after": area,
            })

        for field in sorted(EXPECTED_REMOVED):
            record = by_field[field]
            # A field is removed only from the 2027 season, never the directory.
            dependent_plans = conn.execute(text("""
                SELECT COUNT(*) FROM plans WHERE season_id=:season AND field_id=:field
            """), {"season": season["id"], "field": record["field_id"]}).scalar_one()
            if dependent_plans:
                raise RuntimeError("Cannot remove 2027 field referenced by a plan: " + field)
            deleted_planting = conn.execute(text("""
                DELETE FROM field_plantings
                WHERE id=:id AND field_season_id=:record
            """), {"id": record["planting_id"], "record": record["record_id"]})
            deleted_season = conn.execute(text("""
                DELETE FROM field_seasons
                WHERE id=:record AND season_id=:season
            """), {"record": record["record_id"], "season": season["id"]})
            if deleted_planting.rowcount != 1 or deleted_season.rowcount != 1:
                raise RuntimeError("Unexpected row count while removing " + field)
            actions.append({
                "action": "remove_from_2027", "field": field,
                "before": old[field]["area"],
            })

        after = existing_records()
        if len(after) != 544 or len({r["field"] for r in after}) != 544:
            raise RuntimeError("2027 reconciliation failed row-count control")
        after_by_field = {r["field"]: r for r in after}
        if set(after_by_field) != set(new):
            raise RuntimeError("2027 reconciliation failed field membership control")
        for field, source in new.items():
            if not check_record(after_by_field[field], source):
                raise RuntimeError("2027 post-import field mismatch: " + field)
        after_area = sum(
            (Decimal(str(row["planted_area"])) for row in after),
            Decimal("0.00"),
        )
        if after_area != NEW_TOTAL:
            raise RuntimeError("2027 post-import area total failed")

        conn.execute(text("""
            INSERT INTO agroerp_structure_revisions
              (operation_key,season_year,before_count,after_count,
               before_area,after_area,details)
            VALUES (:key,2027,547,544,:before,:after,:details)
        """), {
            "key": OPERATION, "before": str(OLD_TOTAL), "after": str(NEW_TOTAL),
            "details": json.dumps(actions, ensure_ascii=False),
        })
        return {
            "updated": len(EXPECTED_UPDATED),
            "removed_from_2027": len(EXPECTED_REMOVED),
            "fields": len(after),
            "area_ha": str(after_area),
        }


def apply_if_requested():
    if os.getenv(ENV_NAME) == ENV_TOKEN:
        result = apply_revision()
        print("AgroERP 2027 revision:", result, flush=True)
    result = apply_area_patch_20261202()
    if result is not None:
        print("AgroERP 2027 December area revision:", result, flush=True)
    # A failed reconciliation rolls back; keep the existing application available.
    try:
        result = apply_crop_patch_20261208()
        if result is not None:
            print("AgroERP 2027 December crop revision:", result, flush=True)
    except Exception as exc:
        print("AgroERP 2027 December crop revision rolled back:", repr(exc), flush=True)



# Second source revision: exact delta is supplied only by the production
# service environment, not committed to the repository.
def apply_area_patch_20261202():
    raw = os.getenv("AGROERP_2027_AREA_PATCH_20261202")
    if not raw or raw == "0":
        return
    if db.engine.dialect.name != "postgresql" or db.engine.url.database != "agro_erp_db":
        raise RuntimeError("2027 area patch is restricted to the main PostgreSQL database")
    patch = json.loads(raw)
    key = "structure_2027_revision_2026_12_02"
    expected_count = 544
    expected_before, expected_after = Decimal("34142.59"), Decimal("34120.20")
    if not isinstance(patch, list) or len(patch) != 9:
        raise RuntimeError("Incorrect area patch cardinality")
    delta = {}
    for item in patch:
        name, old, new = item
        old, new = Decimal(old), Decimal(new)
        if name in delta or not old.is_finite() or not new.is_finite() or min(old, new) <= 0 or old == new or old != old.quantize(Decimal("0.01")) or new != new.quantize(Decimal("0.01")):
            raise RuntimeError("Invalid area patch")
        delta[name] = (old, new)
    if sum((new-old for old, new in delta.values()), Decimal("0")) != expected_after-expected_before:
        raise RuntimeError("Incorrect total patch delta")
    _, baseline = _revision()
    if not set(delta).issubset(baseline):
        raise RuntimeError("Unknown field in patch")
    for name, (old, new) in delta.items():
        if Decimal(baseline[name]["area"]) != old:
            raise RuntimeError("Source baseline differs from patch")

    with db.engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(2027, 547)"))
        if conn.execute(text("SELECT 1 FROM agroerp_structure_revisions WHERE operation_key=:key"), {"key":key}).first():
            return {"already_applied": True}
        if not conn.execute(text("SELECT 1 FROM agroerp_structure_revisions WHERE operation_key=:key"), {"key":OPERATION}).first():
            raise RuntimeError("Prior revision not recorded")
        season = conn.execute(text("SELECT id,is_closed FROM seasons WHERE year=2027 FOR UPDATE")).mappings().one()
        if season["is_closed"]:
            raise RuntimeError("2027 season closed")
        sid = season["id"]
        def records():
            rows = conn.execute(text("""
                SELECT fs.id AS record_id, fs.field_id, fs.area AS field_area,
                       f.name AS field, c.name AS company, fp.id AS planting_id,
                       fp.area AS planted_area, cu.name AS culture
                FROM field_seasons fs JOIN fields f ON f.id=fs.field_id
                JOIN companies c ON c.id=fs.company_id
                JOIN field_plantings fp ON fp.field_season_id=fs.id
                JOIN cultures cu ON cu.id=fp.culture_id
                WHERE fs.season_id=:sid ORDER BY fs.id
                FOR UPDATE OF fs, fp
            """), {"sid":sid}).mappings().all()
            result = {r["field"]:r for r in rows}
            season_count = conn.execute(text("SELECT count(*) FROM field_seasons WHERE season_id=:sid"), {"sid":sid}).scalar_one()
            if len(rows) != expected_count or len(result) != expected_count or season_count != expected_count or set(result) != set(baseline):
                raise RuntimeError("2027 membership/planting count changed")
            return result
        def verify(rows, revised):
            total = Decimal("0")
            for name, source in baseline.items():
                r = rows[name]
                area = delta[name][1] if revised and name in delta else Decimal(source["area"])
                if (r["company"] != source["company"] or
                    r["culture"] != CULTURE_ALIASES.get(source["culture"],source["culture"]) or
                    Decimal(str(r["field_area"])) != area or
                    Decimal(str(r["planted_area"])) != area):
                    raise RuntimeError("2027 source mismatch: "+name)
                total += area
            if total != (expected_after if revised else expected_before):
                raise RuntimeError("2027 total mismatch")
        before = records()
        verify(before, False)
        for name, (old, new) in delta.items():
            r = before[name]
            if conn.execute(text("SELECT count(*) FROM plans WHERE season_id=:sid AND field_id=:fid"), {"sid":sid,"fid":r["field_id"]}).scalar_one():
                raise RuntimeError("Dependent plan exists: "+name)
            a = conn.execute(text("UPDATE field_seasons SET area=:new WHERE id=:id AND season_id=:sid AND area=:old"), {"new":str(new),"old":str(old),"id":r["record_id"],"sid":sid})
            b = conn.execute(text("UPDATE field_plantings SET area=:new WHERE id=:id AND field_season_id=:fs AND area=:old"), {"new":str(new),"old":str(old),"id":r["planting_id"],"fs":r["record_id"]})
            if a.rowcount != 1 or b.rowcount != 1:
                raise RuntimeError("Unexpected update cardinality")
        verify(records(), True)
        conn.execute(text("""
            INSERT INTO agroerp_structure_revisions
            (operation_key,season_year,before_count,after_count,before_area,after_area,details)
            VALUES (:key,2027,544,544,:before,:after,:details)
        """), {"key":key,"before":str(expected_before),"after":str(expected_after),"details":json.dumps([{"action":"area","field":name,"before":str(old),"after":str(new)} for name,(old,new) in sorted(delta.items())],ensure_ascii=False)})
        return {"updated":9,"fields":544,"area_ha":str(expected_after)}


def apply_crop_patch_20261208():
    """One-shot 2027 crop-only reconciliation from verified source delta."""
    raw = os.getenv("AGROERP_2027_CROP_PATCH_20261208")
    if not raw or raw == "0":
        return None
    if db.engine.dialect.name != "postgresql" or db.engine.url.database != "agro_erp_db":
        raise RuntimeError("Restricted to main PostgreSQL database")
    patch = json.loads(raw)
    key = "structure_2027_revision_2026_12_08"
    expected_total = Decimal("34120.20")
    expected_changed = Decimal("2430.72")
    if not isinstance(patch, list) or len(patch) != 45:
        raise RuntimeError("Incorrect crop patch cardinality")
    expected = {int(p["id"]): (p["name"], Decimal(p["area"])) for p in patch}
    if len(expected) != 45 or sum((v[1] for v in expected.values()), Decimal("0")) != expected_changed:
        raise RuntimeError("Incorrect crop patch area or duplicate IDs")
    before_totals = {
        "Кукурудза на силос": (45, Decimal("2430.72")),
        "Соняшник": (223, Decimal("16033.32")),
        "Пшениця озима": (263, Decimal("15381.66")),
        "Пар": (11, Decimal("228.52")),
        "Горох зимуючий": (2, Decimal("45.98")),
    }
    after_totals = dict(before_totals)
    del after_totals["Кукурудза на силос"]
    after_totals["Соняшник"] = (268, Decimal("18464.04"))
    with db.engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(2027, 547)"))
        if conn.execute(text("SELECT 1 FROM agroerp_structure_revisions WHERE operation_key=:key"), {"key": key}).first():
            return {"already_applied": True}
        if not conn.execute(text("SELECT 1 FROM agroerp_structure_revisions WHERE operation_key='structure_2027_revision_2026_12_02'")).first():
            raise RuntimeError("Prior area revision not recorded")
        season = conn.execute(text("SELECT id,is_closed FROM seasons WHERE year=2027 FOR UPDATE")).mappings().one()
        if season["is_closed"]:
            raise RuntimeError("2027 season closed")
        sid = season["id"]
        # Prevent plan creation concurrent with checking for dependent plans.
        conn.execute(text("LOCK TABLE plans IN SHARE ROW EXCLUSIVE MODE"))
        old_id = conn.execute(text("SELECT id FROM cultures WHERE name='Кукурудза на силос'")).scalar_one()
        new_id = conn.execute(text("SELECT id FROM cultures WHERE name='Соняшник'")).scalar_one()
        def records():
            return conn.execute(text("""
                SELECT fp.id AS planting_id, fs.id AS season_record, fs.field_id,
                       f.name AS field, fs.area AS field_area, fp.area AS planted_area,
                       cu.name AS culture, fp.culture_id
                FROM field_seasons fs JOIN fields f ON f.id=fs.field_id
                JOIN field_plantings fp ON fp.field_season_id=fs.id
                JOIN cultures cu ON cu.id=fp.culture_id
                WHERE fs.season_id=:sid ORDER BY fp.id
                FOR UPDATE OF fs,fp
            """), {"sid": sid}).mappings().all()
        def controls(rows, target):
            count = conn.execute(text("SELECT count(*) FROM field_seasons WHERE season_id=:sid"), {"sid": sid}).scalar_one()
            if count != 544 or len(rows) != 544 or len({r["season_record"] for r in rows}) != 544:
                raise RuntimeError("Unexpected 2027 field/planting count")
            totals = {}
            for r in rows:
                a = Decimal(str(r["planted_area"]))
                if a != Decimal(str(r["field_area"])):
                    raise RuntimeError("Field/planting area mismatch")
                n, total = totals.get(r["culture"], (0, Decimal("0")))
                totals[r["culture"]] = (n+1, total+a)
            if totals != target or sum((v[1] for v in totals.values()), Decimal("0")) != expected_total:
                raise RuntimeError("2027 culture control totals do not match")
        before = records()
        controls(before, before_totals)
        affected = {r["planting_id"]: r for r in before if r["culture_id"] == old_id}
        actual = {k: (r["field"], Decimal(str(r["planted_area"]))) for k,r in affected.items()}
        if actual != expected:
            raise RuntimeError("Exact crop patch differs from verified delta")
        for r in affected.values():
            if conn.execute(text("SELECT count(*) FROM plans WHERE season_id=:sid AND field_id=:fid"),
                            {"sid": sid, "fid": r["field_id"]}).scalar_one():
                raise RuntimeError("Dependent plan exists: "+r["field"])
            result = conn.execute(text("""
                UPDATE field_plantings SET culture_id=:new
                WHERE id=:id AND field_season_id=:fs AND culture_id=:old AND area=:area
            """), {"new": new_id, "id": r["planting_id"], "fs": r["season_record"],
                   "old": old_id, "area": str(r["planted_area"])})
            if result.rowcount != 1:
                raise RuntimeError("Unexpected update count")
        after = records()
        controls(after, after_totals)
        expected_after = {r["planting_id"]: (r["season_record"], r["field_id"], r["field"],
                         r["planted_area"], new_id if r["planting_id"] in expected else r["culture_id"])
                          for r in before}
        actual_after = {r["planting_id"]: (r["season_record"], r["field_id"], r["field"],
                       r["planted_area"], r["culture_id"]) for r in after}
        if actual_after != expected_after:
            raise RuntimeError("Post-update field identity or area mismatch")
        conn.execute(text("""
            INSERT INTO agroerp_structure_revisions
              (operation_key,season_year,before_count,after_count,before_area,after_area,details)
            VALUES (:key,2027,544,544,:total,:total,:details)
        """), {"key": key, "total": str(expected_total),
               "details": json.dumps([{"action": "culture", "field": name, "area": str(area),
                           "before": "Кукурудза на силос", "after": "Соняшник"}
                          for name, area in expected.values()], ensure_ascii=False)})
        return {"updated": 45, "fields": 544, "area_ha": str(expected_total)}
