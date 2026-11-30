-- Disposable PostgreSQL 17 legacy fixture, mirroring audited production key types.
-- ONLY for GitHub Actions service-container rehearsal.
CREATE TABLE public.fields (id BIGINT PRIMARY KEY);
CREATE TABLE public.seasons (id INTEGER PRIMARY KEY, year INTEGER NOT NULL);
CREATE TABLE public.treatment_types (id BIGINT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE public.products (id BIGINT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE public.seeds (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE public.units (id BIGINT PRIMARY KEY, name TEXT NOT NULL);

CREATE TABLE public.plans (
    id BIGINT PRIMARY KEY,
    field_id BIGINT,
    season_id INTEGER NOT NULL,
    status TEXT,
    is_approved BOOLEAN DEFAULT FALSE,
    CONSTRAINT fk_plans_field_id FOREIGN KEY (field_id) REFERENCES fields(id),
    CONSTRAINT fk_plans_season_id FOREIGN KEY (season_id) REFERENCES seasons(id)
);
CREATE TABLE public.treatments (
    id BIGINT PRIMARY KEY,
    plan_id BIGINT NOT NULL REFERENCES plans(id),
    treatment_type_id BIGINT NOT NULL REFERENCES treatment_types(id),
    product_id BIGINT NOT NULL REFERENCES products(id),
    rate DOUBLE PRECISION NOT NULL,
    quantity DOUBLE PRECISION
);

INSERT INTO fields(id) VALUES (101),(102);
INSERT INTO seasons(id,year) VALUES (1,2027);
INSERT INTO treatment_types(id,name) VALUES (1,'Посів');
INSERT INTO products(id,name) VALUES (1,'DEMO Фунгіцид');
INSERT INTO seeds(id,name) VALUES (1,'DEMO Насіння');
INSERT INTO units(id,name) VALUES (1,'л'),(2,'п.о.');
INSERT INTO plans(id,field_id,season_id,status,is_approved)
  VALUES (1,101,1,'готовий',TRUE);
INSERT INTO treatments(id,plan_id,treatment_type_id,product_id,rate,quantity)
  VALUES (1,1,1,1,0.6,49.5);
