-- EXPLAIN lab only: synthetic append-only event data; always rolls back.
-- Run on disposable staging database. Never repartition orders/payment tables in place.
BEGIN;
CREATE TABLE swad_phase6_partition_lab (
    id bigint GENERATED ALWAYS AS IDENTITY,
    at timestamptz NOT NULL,
    account_id bigint,
    event text NOT NULL,
    PRIMARY KEY (at,id)
) PARTITION BY RANGE (at);
CREATE TABLE swad_phase6_partition_lab_2026_12 PARTITION OF swad_phase6_partition_lab
FOR VALUES FROM ('2026-12-01 00:00:00+00') TO ('2027-01-01 00:00:00+00');
CREATE TABLE swad_phase6_partition_lab_2027_01 PARTITION OF swad_phase6_partition_lab
FOR VALUES FROM ('2027-01-01 00:00:00+00') TO ('2027-02-01 00:00:00+00');
CREATE INDEX ON swad_phase6_partition_lab(account_id,at DESC,id);
INSERT INTO swad_phase6_partition_lab(at,account_id,event)
SELECT '2026-12-01 00:00:00+00'::timestamptz + n*interval '1 hour', n%100,'synthetic'
FROM generate_series(0,1000) n;
ANALYZE swad_phase6_partition_lab;
EXPLAIN (ANALYZE,BUFFERS) SELECT * FROM swad_phase6_partition_lab
WHERE at >= '2027-01-01 00:00:00+00' AND at < '2027-02-01 00:00:00+00' AND account_id=12
ORDER BY at DESC LIMIT 20;
ROLLBACK;
