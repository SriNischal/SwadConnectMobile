# Phase 2 verification evidence — 29 December 2026

Tests operated only on isolated synthetic PostgreSQL and Redis instances. No live data or cloud resources were changed.

| Test | Result |
|---|---|
| Full Python suite (real PostgreSQL 17.12, PostGIS 3.5.2 and Redis) | 126 passed; one existing Starlette TestClient deprecation warning |
| Targeted suite after bounded telemetry/deletion-trigger refinement | 16 passed |
| TypeScript and production Vite builds for all four workspaces | 4/4 typechecks and 4/4 builds |
| Built frontend browser smoke at 320, 390, 768 and 1440 pixels | 4/4 applications passed (synthetic accounts and backend; not exhaustive visual testing) |
| Runtime role separation | PostgreSQL denies CREATE TABLE in both app and public schema; migration ledger writes denied |
| Two API replicas and real PostgreSQL/Redis/worker | Both ready; cross-replica login token accepted; wrong-role request rejected; actual WebSocket accepted |
| Cold database restore | Separate copied PG cluster; aggregate counts matched and encrypted verification document decrypted after restore; synthetic photo row retained |
| Release script ordering and rollback | 4 simulated AWS-boundary tests passed (no real cloud deployment) |
| Offline infrastructure checks | 126 CloudFormation resources; references, private network, roles, health checks, listener limits, CDN allowlist (6 cases) |
| Infrastructure determinism | Regenerated platform JSON identical SHA-256 |
| Workflow, scripts and templates | YAML and JSON parse, Python compile, Bash syntax check |

Cold restore comparison: 4 users, 12 restaurants, 84 dishes, 1 photo, no synthetic orders/payment intents, encrypted document verified. Roughly 3 seconds for this tiny isolated cold copy and start; this is **not** a production RTO benchmark. Full transactional workflows were covered separately by regression tests.

Cloud verification is pending: Docker builds and image scans, cfn-lint (package unavailable in isolated environment), AWS CloudFormation service property/IAM/quota validation, actual deployment, snapshot/PITR restore, AWS alarms and email receipt, provider test accounts, public DNS/TLS, mobile devices, production load and security testing. No real provider success, AWS deployment, or 20M-user claim.

Final archive candidate rerun after all code refinements: 126 passed, 1 warning in 191.69s.
