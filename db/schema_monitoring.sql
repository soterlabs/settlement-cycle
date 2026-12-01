CREATE TABLE IF NOT EXISTS monitoring_results (
 revision text PRIMARY KEY, publication_order bigint GENERATED ALWAYS AS IDENTITY,
 prime text NOT NULL, cutoff date NOT NULL, computed_at timestamptz NOT NULL DEFAULT now(),
 document jsonb NOT NULL, raw_capture jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS monitoring_latest ON monitoring_results(prime,cutoff,publication_order DESC);
CREATE TABLE IF NOT EXISTS monitoring_attempts (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 prime text NOT NULL, cutoff date NOT NULL, started_at timestamptz NOT NULL DEFAULT now(),
 finished_at timestamptz, status text NOT NULL, error_type text, revision text
);
CREATE TABLE IF NOT EXISTS monitoring_accounting_evidence (
 revision text PRIMARY KEY, publication_order bigint GENERATED ALWAYS AS IDENTITY,
 prime text NOT NULL, cutoff date NOT NULL, document jsonb NOT NULL
);
