-- OPTIONAL DBA-RUN performance migration for large AgroERP TMC catalogs.
--
-- NOT executed automatically by app startup, CI, or this PR.
-- Before running on production: verified PostgreSQL backup/restore, maintenance
-- approval, permission to CREATE EXTENSION, EXPLAIN ANALYZE baseline.
-- Run each statement in psql AUTOCOMMIT mode, NOT inside BEGIN/COMMIT:
-- CREATE INDEX CONCURRENTLY is forbidden inside a transaction block.
-- The phase-2 API works without these indexes for the current small catalogs.
-- pg_trgm GIN indexes accelerate ILIKE '%middle-fragment%' when beneficial.

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_materials_products_name_trgm
  ON public.products USING gin (name gin_trgm_ops);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_materials_products_formulation_code_trgm
  ON public.products USING gin (formulation_code gin_trgm_ops);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_materials_products_composition_trgm
  ON public.products USING gin (composition gin_trgm_ops);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_materials_seeds_name_trgm
  ON public.seeds USING gin (name gin_trgm_ops);

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_materials_categories_name_trgm
  ON public.categories USING gin (name gin_trgm_ops);

-- Index build might leave INVALID indexes on interruption; inspect pg_index
-- before retry. Analyze tables only after successful migration.
-- ANAlYZE public.products;
-- ANALYZE public.seeds;
