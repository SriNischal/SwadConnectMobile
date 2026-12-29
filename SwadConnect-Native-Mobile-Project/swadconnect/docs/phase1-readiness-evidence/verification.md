# Phase 1 final local verification

- PostgreSQL 17.12, PostGIS 3.5.2, Redis connected; isolated disposable schemas.
- Backend regression: **119 passed, 1 warning in 141.83s** (114 previous + five new integration tests). One Starlette TestClient deprecation warning; no failures.
- TypeScript type checking: four apps completed successfully.
- Production Vite builds: four apps completed successfully.
- Connected Chromium smoke: all four apps passed at 320, 390, 768 and 1440 CSS pixels. Customer home/favourites, partner/rider shell, admin zone/payment screen. No document overflow or uncaught page errors on the exercised screens. Not full-device or all-screen UAT.
- Synthetic catalogue: 251 restaurants, 8,001 dishes, 3 concurrent clients, 36 read requests, 36 HTTP 200, zero HTTP errors; elapsed 1.37 s. Each endpoint sampled six times.

| Endpoint | Sample P95 (ms) | Maximum response bytes |
|---|---:|---:|
| Readiness | 160.4 ms | 72 |
| Restaurant page | 374.7 ms | 29,324 |
| Keyword dish search | 153.6 ms | 9,162 |
| Budget dishes | 195.4 ms | 9,159 |
| Focused home view | 56.7 ms | 494 |
| Favourite dishes | 34.8 ms | 1,071 |

An earlier synthetic run produced 503s on budget discovery and high query latency. The final retest uses bounded per-restaurant lookups, materialized geo candidates, conservative coordinate filtering, and fresh PostgreSQL planner statistics after bulk import. The initial browser run also exposed a narrow partner selector and missing reconciliation panel mount; both were fixed and retested. These short tests are not a 20-million-user capacity certification, a full end-to-end UAT or production provider test.
