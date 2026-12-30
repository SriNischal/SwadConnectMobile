# SwadConnect — Phase 2 implementation and deployment readiness report

**Date:** 29 December 2026  
**Source baseline:** SwadConnect-Phase-1-Deployment-Readiness-Project.zip (the cumulative project with Phases 1, 3, 4, 5, and 6 developments).  
**Scope:** Phase 2 — production infrastructure, cloud deployment automation, continuous integration and deployment, monitoring, backup, disaster recovery, and release controls.

## Executive summary

The Phase 2 source-code implementation is integrated into the existing project, not a replacement application. All four web applications, native Android/iOS source, existing backend APIs, connected workflows, PostgreSQL/PostGIS, Redis, authentication, authorization, and database records remain supported. Local development still works independently of AWS.

The recommended reference architecture is AWS, based on the earlier project roadmap. No cloud resources were created, charged or deployed. AWS region, budget, domain and account setup were not specified; the example uses placeholders and configurable staging/production parameters. All cloud templates and automation are delivered for review and a controlled real staging deployment.

**Status: implementation and isolated QA completed, live infrastructure verification and go-live approval pending.** Do not describe this as a certified 20-million-user platform or a completed production launch.

## 1. Phase 2 implementation matrix

| Requirement | Delivered implementation | Verification / remaining gate |
|---|---|---|
| Cloud provisioning | Deterministic CloudFormation template covers 126 resources; separate staging/prod stacks with configurable parameters | Static structural checks passed; cfn-lint and real AWS change set required |
| Environment isolation | Independent environment-specific DBs/cache/secrets/VPC/DNS/monitoring; same immutable release digests promoted | Must provision actual accounts and protected environments |
| Network and access | Two-AZ VPC; public ALB/NAT, private ECS and isolated DB/cache; security groups; TLS | AWS networking quotas, hostnames, ACM certificate validation needed |
| Web hosting | Nginx multi-app build, independent hosts, same-origin API/WSS routing, SPA deep links, static cache and runtime config | Four builds and browser smoke passed; Docker/Nginx/ALB operation pending |
| API/worker hosting | Separate ECS Fargate services, API/worker replicated, optional push, task health and readiness | Local 2 replicas verified; ECS wiring and AWS scaling pending |
| Database | RDS PostgreSQL, PostGIS, encrypted storage, TLS with RDS trust bundle, Multi-AZ production, distinct roles | Real local privileges and schema migration checked; RDS bootstrap/failover pending |
| Cache | TLS/AUTH managed Redis, failover, noeviction and alarms | Isolated Redis used; ElastiCache cluster/TLS/failover pending |
| Private media | S3 encrypted/versioned bucket; durable references and checksum verification; DB fallback; encrypted verification docs; deletion work | Unit/integration behavior checked; IAM and real S3 pending |
| CDN + WAF | Public catalogue/food paths only on CloudFront; private routes denied; ALB WAF baseline | Viewer function 6 cases passed; AWS cache behavior, rule tuning and security test pending |
| Secret handling | Secrets Manager injection, allowlisted secret config, separate migrator/runtime/admin identities, key preservation | Local role restriction and key behavior tested; AWS IAM and key backup need verification |
| CI | GitHub Actions tests, npm builds/typechecks, backend regression, Playwright, restore test, lint and dependency/secret scans | Local tests passed; actual GitHub runners and scanners pending |
| CD | OIDC role template, immutable image digests, pre-migration snapshot, controlled migration, rolling health checks, smoke and rollback, staging gate and production approval | 4 release simulations passed; verify IAM and deployment in staging |
| Observability | Structured privacy-safe CloudWatch EMF metrics, container/ALB/RDS dashboard, Redis, worker/queue and health alarms, SNS | Local metrics exist; delivery and failure injection on AWS pending |
| Backup & recovery | RDS PITR, daily AWS Backup, pre-release snapshots, optional destination-region Backup vault, versioned media, backup/restore tools | Isolated cold restore passed, real RDS PITR/cross-region drills pending |
| Security | Restricted DDL, protected admin MFA, no secret-in-Git, WAF, secret/image/dependency scan gates, passive ZAP staging workflow | Locally tested control behavior; independent assessment, malware/moderation policy and real security gates pending |
| Scaling | API CPU autoscaling; pool/queue visibility and bounded metrics; readiness probe; k6 starter | Local multi-replica verified; real traffic benchmarks and load sizing pending |
| Native app connection | All existing native app sources retained; HTTPS API configuration documented; local debug bundles remain compatible | Real stage device tests and signed store builds pending |
| Operations | Detailed cloud provision, deployment, local execution, recovery, incident, rollback and go-live runbook | Owner must approve SLA, retention, cost, staffing, alerts and production release |

## 2. Deployment design

The public domains resolve to a TLS Application Load Balancer. Its host/path listeners serve customer, partner, rider and admin static web bundles and the API; WebSockets use the API service. Separate API, worker and optional push tasks share PostgreSQL/PostGIS, Redis and private S3. The public image CDN accepts only known public food and catalogue image routes; private verification documents are retrieved through the existing authenticated/audited admin endpoint. CloudWatch consumes health, request and operational metrics and routes alarms to SNS. AWS Backup supports scheduled backups; RDS native PITR and release snapshots complement the backups.

This is a managed production-reference deployment with multi-AZ features; it is not automatic multi-region active/active or a guarantee of capacity. Traffic, connection limits and infrastructure cost must be sized empirically.

### Database compatibility and storage

Migration 013 is additive. It adds public photo and encrypted verification document object references, a deletion queue and indexes supporting bounded telemetry. Image/ciphertext stays in the existing PostgreSQL database as canonical fallback; S3 mirrors reduce repeated object delivery dependencies but do not remove the canonical database copies. Photo reads verify checksums; replaced/deleted mirrored objects are queued to remove. Existing encrypted documents remain ciphertext at rest. Private documents are served through authenticated API rather than directly accessible user-facing signed URLs.

Cloud migrations use a dedicated schema-owner task. Runtime verifies schema and cannot execute DDL or modify the migration ledger. Local startup retains prior automatic migration behavior. Migration of an existing production database into a separate cloud schema needs a DBA-reviewed isolated restore and cutover; no in-place destructive schema rewrite was performed.

Original delivery handover key and AES field encryption key must remain intact. Losing these keys would break verification and/or prevent decryption. No credentials or live data are included in the archive.

### Release and rollback

GitHub main CI runs all test and security gates. A cloud release is enabled explicitly, or manually dispatched on protected main. It builds and scans immutable API and web images; staging receives the candidate first. Production promotion is manual and should require an independent reviewer. The app release driver snapshots the database before migration, checks migration exit status, waits for ECS health and verifies actual task revisions/HTTPS smoke. Failed app releases roll back to previous image digests if present; it does not automatically downgrade DB schema. An AWS account, approved region/cost, configured OIDC and IAM permissions, registered DNS zone, TLS certificate and test provider accounts are needed before performing the first deployment.

### Backups and recovery

Backups include encrypted RDS recovery, daily AWS Backup recovery points, separate release snapshots and S3 versioned encrypted storage. Optional cross-region copy requires precreated vault/key and validated recovery permissions. Restore tools require a new isolated target rather than replacing the active database. Preserve encryption and handover keys independently. Proposed RPO/RTO values are targets, not tested production SLAs. See the runbook for restore, reconciliation, DNS switching and incident response procedures.

## 3. QA results and limitations

| Check | Local result |
|---|---|
| Full backend tests — final source | 126 passed, 1 Starlette TestClient deprecation warning (191.69s) |
| Focused final regression for last medium-sized changes | 16 passed |
| TypeScript checks | 4/4 |
| Production Vite builds | 4/4 |
| Four-role built UI smoke | 4/4 at 320/390/768/1440 |
| Runtime database DDL/write privileges | Rejected unauthorized DDL and migration ledger writes |
| Multi-replica session, authorization and WebSocket | Passed on real PostgreSQL/PostGIS/Redis and worker |
| Physical cold restore to isolated PG cluster | Row counts identical; photo retained; encrypted document decrypted |
| Release ordering and rollback simulations | 4/4 |
| AWS template static structural checks | 126 resources; passed plus 6 CDN allowlist cases |
| Regenerating infrastructure JSON | Same SHA-256 |
| Python, Bash, YAML/JSON | Compiled or parsed successfully |

Restore fixture had 4 users, 12 restaurants, 84 dishes and 1 photo, encrypted document verified. There were no order/payment records in this recovery fixture; functional transactional workflows were covered by the backend regression suite. This tiny local restore is not an AWS snapshot/PITR test nor a meaningful production recovery-time measurement.

No live AWS resources, real DNS or service provider accounts were available. Docker images were not built/scanned in this execution environment. cfn-lint could not be installed; CI includes it but it and AWS property validation must pass before creating infrastructure. GitHub Actions workflows were not actually run by GitHub. Dependency versions and base/tool images should be reviewed and hash/digest pinned before production; npm lock is retained. Security and load tests must run against actual staging. Browser smoke is not exhaustive UI/device validation, nor a new Android/iOS build.

## 4. Required software and services

- Existing PostgreSQL/PostGIS, Redis, Python 3.12, Node 22/npm and Git for local development.
- Docker Desktop/Engine with BuildKit, AWS CLI v2, IAM restricted roles and AWS account, Route 53 hosted zone, regional ACM TLS certificate, S3 private CloudFormation artifact bucket, Secrets Manager.
- ECS Fargate/ECR, ALB/WAF, RDS, ElastiCache, CloudFront, AWS Backup, CloudWatch/SNS plus an approved cross-region vault where required.
- GitHub Actions with protected environments and OIDC. cfn-lint, pytest, Playwright, Ruff, pip-audit, npm audit, Gitleaks, Trivy, passive ZAP, k6. CI scanning and external integrations may incur cost.
- PostgreSQL client utilities (pg_dump, pg_restore, psql) and Session Manager plugin for protected operator operations.
- Existing Razorpay/Twilio/Google Maps/Firebase staging test accounts, where required. Android Studio and physical/emulated devices; macOS + Xcode for iOS; production signing credentials if distributing store builds.

AWS choice, region, resource sizing and defaults are proposals. Review the cost estimate before enabling billable infrastructure. Never pass production passwords, API keys or signing keys through Git or chat.

## 5. Run and deployment sequence

1. Extract the ZIP into a new directory; keep the previous working project as backup.
2. Preserve the private backend/.env and existing delivery-handover and encryption keys. Back up the PostgreSQL database. Start PostgreSQL with PostGIS enabled and Redis.
3. Use the local commands in README and docs/phase2-deployment.md. Local startup applies migration 013 automatically with existing schema-owner configuration.
4. Run the web apps with npm ci and npm run dev. Confirm API /ready and /version.
5. Validate the CloudFormation templates with cfn-lint/AWS Change Set; configure separate staging secret, ACM DNS names, IAM roles, artifact bucket and deployment variables.
6. Run foundation dry-run. Review cost and approve actual foundation deployment.
7. Build and scan immutable containers, bootstrap cloud database roles once, migrate and enroll administrator MFA via protected operator task.
8. Deploy staging, complete actual four-app E2E/provider/device tests, load/security tests, alert routing and restore/rollback rehearsals.
9. Configure production separately, secure production approval and promote identical verified image digests.
10. Monitor availability, latency, queue age, storage, provider success, errors, budgets and incidents; keep recovery evidence.

The complete step-by-step runbook, including commands and configuration examples, is in docs/phase2-deployment.md inside the project ZIP.

## 6. Git commit suggestion

```
feat: implement Phase 2 cloud infrastructure, CI/CD and disaster recovery
```

Before committing, verify the diff and ensure that .env, keys, private snapshots, credentials, caches, dependency directories and compiled outputs are excluded. Do not enable deployment simply by pushing code; the cloud workflow is explicitly gated.

## 7. Source file change list

- Baseline source files: 777
- Modified existing files: 25
- New files (including QA and documentation): 48
- Total packaged files: 825

### Modified files

- .github/workflows/ci.yml
- .gitignore
- README.md
- apps/admin/index.html
- apps/admin/src/pages/Orders.tsx
- apps/admin/src/services/connected.ts
- apps/customer/index.html
- apps/customer/src/pages/Track.tsx
- apps/customer/src/services/connected.ts
- apps/customer/src/services/location.service.ts
- apps/partner/index.html
- apps/partner/src/pages/Profile.tsx
- apps/partner/src/services/connected.ts
- apps/rider/index.html
- apps/rider/src/services/connected.ts
- backend/.dockerignore
- backend/.env.example
- backend/app/connected/db.py
- backend/app/connected/domain.py
- backend/app/connected/partner_ops.py
- backend/app/connected/photos.py
- backend/app/connected/task_worker.py
- backend/app/main.py
- docker-compose.yml
- packages/shared/src/index.ts

### New files

- .dockerignore
- .github/workflows/release.yml
- .github/workflows/staging-security.yml
- apps/admin/public/swad-runtime.js
- apps/customer/public/swad-runtime.js
- apps/partner/public/swad-runtime.js
- apps/rider/public/swad-runtime.js
- backend/app/cloud_entry.py
- backend/app/connected/deployment.py
- backend/app/connected/dr_check.py
- backend/app/connected/media_store.py
- backend/app/connected/migrations/013_phase2_media.sql
- backend/app/connected/telemetry.py
- backend/requirements-cloud.txt
- backend/tests/test_phase2_platform.py
- deploy/15-runtime-config.sh
- deploy/Dockerfile.api
- deploy/Dockerfile.web
- deploy/nginx.conf.template
- docs/phase2-deployment.md
- docs/phase2-evidence/after-restore.json
- docs/phase2-evidence/backend-test-summary.txt
- docs/phase2-evidence/before-restore.json
- docs/phase2-evidence/browser-results.json
- docs/phase2-evidence/file-manifest.json
- docs/phase2-evidence/infra-validation.txt
- docs/phase2-evidence/release-validation.txt
- docs/phase2-evidence/runtime-dr-summary.txt
- docs/phase2-evidence/verification.md
- docs/phase2-implementation-report.md
- infra/aws/generate.py
- infra/aws/github-oidc.json
- infra/aws/parameters.example.json
- infra/aws/platform.json
- ops/aws_release.py
- ops/backup_local.sh
- ops/cache_alarms.py
- ops/ci_browser.py
- ops/ci_browser.sh
- ops/create_runtime_secret.py
- ops/dr.py
- ops/restore_local.sh
- ops/runtime-secret.example.json
- ops/smoke.py
- ops/staging-load.js
- ops/test_release.py
- ops/validate_infra.py
- packages/shared/src/runtime-config.ts
