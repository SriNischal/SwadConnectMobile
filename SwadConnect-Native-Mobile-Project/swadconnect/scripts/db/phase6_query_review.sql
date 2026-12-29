-- Read-only query plan review: run against representative staging data.
BEGIN READ ONLY;
SELECT relname, n_live_tup, n_dead_tup, last_autoanalyze FROM pg_stat_user_tables ORDER BY n_live_tup DESC;
SELECT relname, indexrelname, idx_scan FROM pg_stat_user_indexes ORDER BY relname,indexrelname;
EXPLAIN (ANALYZE,BUFFERS) SELECT id,event,at FROM security_events WHERE user_id=1 ORDER BY id DESC LIMIT 25;
EXPLAIN (ANALYZE,BUFFERS) SELECT session_id,created_at,expires FROM sessions WHERE user_id=1 AND expires>0 ORDER BY expires DESC LIMIT 100;
EXPLAIN (ANALYZE,BUFFERS) SELECT id FROM payment_intents WHERE customer_id=1 ORDER BY created_at DESC,id LIMIT 25;
ROLLBACK;
