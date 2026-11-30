# AgroERP V2 — production PostgreSQL migration and cutover runbook

**Status: PREPARATION ONLY. Not an authorization to run DDL on production.**

## Verified on 2026-11-30 (read-only Render inspection)

- Production Render PostgreSQL resource: `dpg-d2c4jpadbo4c73bc7fqg-a`
  (`agro_erp_db`, PostgreSQL **17**, paid `basic_256mb`).
- Main web service: `srv-d2bgilp5pdvs73co5lr0`, branch `main`,
  start command `gunicorn wsgi:app`.
- Production row counts: fields **767**, field_seasons **4481**,
  products **108**, seeds **126**, treatment_types **17**,
  plans **0**, treatments **0**.
- Source ID types: plans, products, treatment_types, units = BIGINT;
  seeds = INTEGER. `plans.season_id` = INTEGER.
- `plans` does **not yet have** ORM-declared unique constraint
  `uq_plans_season_field`; DDL adds it only after duplicate check.
- `plan_operations` and `plan_operation_materials` do not exist.
- Main app must NOT import V2 model classes before its `db.create_all()`;
  unchanged production `wsgi.py` deliberately does not do so.

These are time-specific observations. **Run preflight again immediately
before any migration**, as live data may change.

## 1 — Confirm recoverability BEFORE touching production

On Render database dashboard, open the **Recovery / Backups** area and
verify what point-in-time restores and logical exports are actually
available for `agro_erp_db`. Paid Postgres normally offers PITR, but
this document does NOT certify a specific snapshot or a successful
restore. Official reference:
https://render.com/docs/postgresql-backups

Create a logical backup using PostgreSQL 17 or Render's dashboard export.
For a command-line PostgreSQL 17 client:

```bash
# Run locally or on a secure admin runner; NEVER commit or print credentials.
pg_dump "$PROD_DATABASE_URL" --format=custom --no-owner --no-acl \
  --file="agroerp-before-v2-YYYYMMDD-HHMM.dump"
pg_restore --list "agroerp-before-v2-YYYYMMDD-HHMM.dump" > backup_manifest.txt
```

Store the backup outside the production service and outside GitHub.
Never paste dump contents or database URLs into a chat, PR, CI log,
issue, or repository.

**A completed dump alone is not sufficient.** Restore into a separate
temporary PostgreSQL 17 database, validate table counts and spot-check
season structures, material catalogs, users/permissions, plus
`pg_restore` exit status. Record a dated audit ID privately. A second
instance may cost money: confirm charges before creating any paid
resource. Do not restore over the live primary.

For a *verified, empty* restore target:

```bash
pg_restore --verbose --no-owner --no-privileges \
  --dbname="$RESTORE_DATABASE_URL" \
  "agroerp-before-v2-YYYYMMDD-HHMM.dump"
DATABASE_URL="$RESTORE_DATABASE_URL" python scripts/v2_migration_preflight.py
```

**Go / no-go gate:** without independently verified restore evidence,
production DDL and V2 production activation are PROHIBITED.

## 2 — Preflight and dry run

```bash
# Safe by design: this code uses a READ-ONLY connection.
DATABASE_URL="$PROD_DATABASE_URL" python scripts/v2_migration_preflight.py
```

Review expected key types, row counts, `duplicate_season_field_pairs=0`,
`invalid_plan_keys=0`, and `v2_schema=absent`. Record change ticket,
Git commit SHA, expected source counts, backup checksum and restore audit.

First apply **only to the restored PostgreSQL 17**:

```bash
psql "$RESTORE_DATABASE_URL" -v ON_ERROR_STOP=1 \
  --single-transaction -f migrations/20261130_v2_operations_postgres.sql
DATABASE_URL="$RESTORE_DATABASE_URL" python scripts/v2_migration_preflight.py
```

Verify all V2 constraints, FK mismatches, existing data counts,
ready/approved states, UTF-8 PDFs, and the ability to create a plan
without leaking into any production connected services.

GitHub Actions `v2-pg17-migration-rehearsal.yml` independently
runs `pg_dump`, `pg_restore`, additive DDL, FK/CHECK/UNIQUE tests and
a forced-failure rollback on a **synthetic** PostgreSQL 17 fixture.
This is NOT proof that a real production backup was restored.

## 3 — Controlled production DDL (NOT PERFORMED)

Only after signed-off backup/restore and isolated rehearsal, take
a fresh backup and maintenance window. Confirm `plans` and
`treatments` counts immediately beforehand. Run the migration as
one transaction, with an explicit production hostname and database
confirmation. The DDL only adds two V2 tables and the previously
declared `uq_plans_season_field`; it **never migrates** legacy
`treatments` or deletes any historical rows.

```bash
# This command must NEVER be executed by an automated app startup.
psql "$PROD_DATABASE_URL" -v ON_ERROR_STOP=1 \
  --single-transaction -f migrations/20261130_v2_operations_postgres.sql
```

The schema is intentionally one-shot and `CREATE TABLE` is strict.
If interrupted, re-run the read-only preflight first; don't blindly
retry. PostgreSQL transactional DDL rolls back completely on an error.

## 4 — Activate new V2 entrypoint (separate operator decision)

Normal production remains `gunicorn wsgi:app`. A separately staged
`wsgi_v2_postgres.py` can be chosen only AFTER the migration has been
verified. It refuses to load if any V2 table/constraint is missing,
the database is not PostgreSQL 17+, the database name is unexpected,
or explicit enable flags are absent. It **never runs migrations**.

Planned protected activation values (not yet set on Render):

```text
AGROERP_V2_POSTGRES_ENABLE=ENABLE_V2_AFTER_VERIFIED_PG17_RESTORE_20261130
AGROERP_V2_TARGET_DATABASE=agro_erp_db
startCommand=gunicorn wsgi_v2_postgres:app
```

Do not enable production V2 writes without a decision on how V2-approved
plans feed purchases. Currently legacy procurement joins only
`treatments`, while V2 saves `plan_operation_materials`.
Until a **single, de-duplicated needs adapter** is approved and tested,
V2 needs summary remains read-only and independent from procurement.
No purchasing request should be generated from a mixture of both.

## 5 — Rollback / verification

If the V2 UI fails but the database is sound, revert start command
to `gunicorn wsgi:app` and unset the V2 enable flag. The additive
V2 tables remain; DO NOT drop any tables as an emergency fix.

If data integrity is lost, use the **verified** backup/PITR plan in
Render with explicit database target validation. This can overwrite
newer writes; decide whether to perform PITR based on the incident
and record the recovery point. Retest critical old screens, catalog
counts, 2027 area/crop and active season data.

## 6 — Outstanding gates (not yet complete)

- [ ] Production logical export or PITR restore independently verified
- [ ] Actual **production copy** successfully restored to PostgreSQL 17
- [ ] Migration applied and validated on that real restored copy
- [ ] Separate review of V2 procurement adapter (no double counting)
- [ ] Operator approval for production DDL and start-command change
- [ ] Post-migration integrity check on live PostgreSQL
- [ ] Production V2 UI smoke tests and explicit user acceptance

**Do not label production migration or full launch complete until all
items above are individually verified.**
