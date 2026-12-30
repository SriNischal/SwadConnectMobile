# SwadConnect Phase 2 — deployment and operations runbook

**Baseline:** latest Phase 1 deployment-readiness release, including Phases 3–6 and all four Android/iOS projects. This is an AWS reference implementation, verified locally. No AWS account, domain ownership, live provider credentials or cloud spending was authorized. Do not deploy production before staging validation.

## 1. Architecture and choices

Four React/Vite applications are built into one versioned Nginx image. DNS host routing separates the apps. Same-origin /api/v1 requests, including WebSocket upgrades and the Firebase service worker, go to FastAPI via a TLS Application Load Balancer. Nginx supports refresh/deep links, immutable hashed assets and revalidated HTML/runtime config. A dedicated CloudFront distribution caches only allowed public catalogue JPEG/illustrative WebP paths; its viewer-request function rejects other paths and methods. Private APIs never go through the CDN. AWS WAF uses managed common/known-bad-input rules and an IP rate rule. The managed body-size rule is count-only to permit application-validated image uploads; test production-sized uploads and tune in staging.

AWS is the chosen reference because it was proposed previously. Start in an owner-approved Indian region (e.g. Mumbai, after verifying services/classes). Separate staging/production stacks, VPCs, keys, provider projects, databases and DNS. Two AZs, public ALB/NAT subnets, private ECS Fargate tasks, isolated RDS PostgreSQL and ElastiCache data subnets; no Internet-facing PostgreSQL or Redis. RDS TLS host/certificate verification uses the RDS trust bundle. Redis TLS/AUTH uses noeviction to avoid deliberately evicting admission-control keys. Initial two API and two worker replicas, Multi-AZ production RDS, Redis automatic failover, API CPU target-tracking and rolling deployment are configurable. These are defaults to benchmark, **not a 20M-user certification**. NAT gateways, ECS, ALB, WAF, RDS, cache, backups, CloudFront, network transfer, logs and support may incur costs.

### Data, permissions and secrets
- RDS generates an administrator secret. Bootstrap creates swad_migrator schema-owner and swad_runtime DML-only identities, in the swad schema with public available for PostGIS. Production startup verifies versions, not DDL. Migration 013 is additive and installs media references/deletion work. Runtime cannot modify migration ledger.
- Secrets Manager JSON holds persistent encryption/handover keys and optional providers. Runtime execution roles cannot retrieve RDS master or migrator passwords. Only bootstrap receives the RDS administrator secret. No credentials are copied to images/Git. Use temporary, tightly restricted Ops ECS task for admin setup/recovery. ECS Exec is never enabled on the public service; exec output logging is disabled for the protected setup task to avoid recording MFA setup secrets, while CloudTrail records API actions. Stop task immediately afterwards.
- Private, encrypted, versioned S3 holds public validated JPEGs under catalogue/ and already AES-GCM encrypted verification documents under verification/. The public path never accesses verification/. Private document access remains existing authenticated, audited admin API with decryption after authorization; no reusable plaintext/presigned KYC link. SDK calls to the private bucket are signed. DB retains canonical bytes for safe fallback/restore; upload references are written only after successful copy. Reads verify checksums, fall back on errors. Replaced/deleted objects are queued for deletion; noncurrent versions expire after 30 days. Elimination of duplicate DB bytes, moderation/malware review policy and final retention approval remain production gates.
- Keep original local *binary* handover key for existing orders; convert exact bytes into SWAD_HANDOVER_KEY_BASE64. If an existing text SWAD_HANDOVER_SECRET was used, preserve that value exactly. Preserve field-encryption key for KYC and MFA. Do not paste secrets in chat or Git.

## 2. Local Windows operation (no AWS)

Keep the existing working PostgreSQL/PostGIS/Redis DB. Extract the project into a new directory; copy private backend/.env and persistent original handover key (or point to original key file), back up DB. Do not seed existing data. SWAD_RUN_MIGRATIONS=true (default) automatically applies additive migration 013 on local startup. If your existing DB user lacks DDL rights, apply migrations from schema owner, not by granting superuser privileges.

PowerShell from project root:

~~~powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:app --env-file .env --host 127.0.0.1 --port 8000
~~~

In an additional terminal from project root:

~~~powershell
npm ci
npm run dev
~~~

Admin 5181; partner 5182; rider 5183; customer 5184. Check http://127.0.0.1:8000/ready and /version. Start worker separately as in backend README. Local Docker Compose uses PostGIS-enabled Postgres 16 image; on existing volumes confirm extension via SELECT extname FROM pg_extension WHERE extname='postgis'; install as owner if absent. Never run docker compose down -v on data you want to keep.

## 3. Software and owner prerequisites

| Tool / account | Purpose |
|---|---|
| AWS account, IAM Identity Center/restricted roles, MFA, AWS CLI v2 | Select account & region, manage approved resources |
| GitHub private repo, protected main, staging/production environments | PR review, CI/CD via OIDC; verify plan permits environment approval |
| Docker Desktop/Engine + BuildKit | Linux x86_64 container builds; scan before release |
| Python 3.12, Node 22, npm, Git | Build, test and run helper tools |
| Business domain, Route 53 hosted zone, regional ACM certificate | Five hostnames per environment, verified ownership |
| Private encrypted versioned S3 artifact bucket | Large CloudFormation template transfer, not customer data |
| Secrets Manager JSON secret per environment | Persistent keys, optional separate test/live provider settings |
| Session Manager AWS CLI plugin | Private, short-lived ECS Exec setup/recovery |
| PostgreSQL client tools matching server major or supported newer client | Backup, restore, DBA migration |
| pytest, Playwright, Ruff, cfn-lint, pip-audit, npm audit, Gitleaks, Trivy, ZAP | CI, security and staging checks |
| CloudWatch, SNS, AWS Backup and optional destination-region vault, k6 | Observability, alerts, DR, capacity |
| Razorpay, Twilio Verify, Google Maps, Firebase | Existing adapters; test credentials initially, no provider success claimed |
| Android Studio/JDK/SDK and Xcode/macOS | Native HTTPS QA and later signed store releases |

Use AWS Pricing Calculator and verify instance availability in the region. Optional MonthlyBudgetUSD is an **account-level alert**, not a spending cap. Do not assume free tier.

## 4. One-time staging foundation

**Billable operation: run only after approval.** Commands are Bash/Git Bash; use private owner-controlled credentials and AWS CLI v2.

~~~bash
aws sts get-caller-identity
aws configure get region
~~~

1. Create a private encrypted versioned S3 bucket for CloudFormation artifacts, block public access, restrict writers.
2. Create/choose owner DNS zone. Request ACM certificate **in the ALB region** for five staging hostnames (example customer-stage.example.com, partner-stage.example.com, rider-stage.example.com, admin-stage.example.com, api-stage.example.com). Validate DNS, wait for ISSUED. These are placeholders.
3. Fresh staging DB only, create new persistent keys in an outside-repo private file:

~~~bash
python ops/create_runtime_secret.py --new-install --out /absolute/private/swad-staging.json
aws secretsmanager create-secret --name swad/staging/runtime --secret-string file:///absolute/private/swad-staging.json --query ARN --output text
~~~

Migrating existing data instead? Use --existing-handover-file and --existing-field-key-file arguments. If existing text secret, use exact value in JSON. Use secure editor to add optional provider fields listed in backend/.env.example. FIREBASE_SERVICE_ACCOUNT is a JSON object (not file path); container writes temporary 0600 file. Never commit this file. Back up keys separately from DB. Default Secrets Manager AWS-managed key is supported; customer-managed KMS requires adding scoped kms:Decrypt to ECS execution roles.

4. Copy infra/aws/parameters.example.json outside repo; change hosted zone ID, ACM ARN, runtime secret ARN, hostnames, email, region-approved classes, NetworkOctet (non-overlapping VPC CIDRs per env). Optional MonthlyBudgetUSD and DrVaultArn (compatible existing destination-region vault). Leave EnableServices=false initially. RequireAdminMfa=true. Confirm SNS email subscription.
5. Generate, lint and review IaC:

~~~bash
python infra/aws/generate.py
python ops/validate_infra.py
pip install cfn-lint
cfn-lint infra/aws/platform.json infra/aws/github-oidc.json
python ops/aws_release.py --stack swad-staging --bucket YOUR_PRIVATE_TEMPLATE_BUCKET foundation --parameters /absolute/private/staging-params.json
~~~

The last command is plan-only. Review IAM, quotas/cost, validation output, availability. Provision using an approved CloudFormation execution role scoped to platform resources and necessary pass-role actions. Service-linked roles may need admin approval. Dedicated account/SCP/permissions boundaries recommended.

~~~bash
python ops/aws_release.py --stack swad-staging --bucket YOUR_PRIVATE_TEMPLATE_BUCKET --role YOUR_CFN_EXECUTION_ROLE_ARN --apply foundation --parameters /absolute/private/staging-params.json
~~~

CloudFormation creates network, RDS/Backup, cache, S3, ECR, ECS cluster, ALB/listeners, DNS, WAF, CDN, dashboard and alarms. No running app until first release. Inspect stack events; static checks here are not AWS control-plane validation. If failing, correct first failed resource; do not destroy data stack. Retained S3/secrets/vault/logs and production DB deletion protection require intentional cleanup.

## 5. First candidate, bootstrap and admin MFA

Foundation outputs ApiRepository and WebRepository. CI or local Docker builds one checked-out Git commit. Do not deploy latest tags. Example initial release in Git Bash:

~~~bash
SHA=$(git rev-parse HEAD)
API_REPO=$(aws cloudformation describe-stacks --stack-name swad-staging --query "Stacks[0].Outputs[?OutputKey=='ApiRepository'].OutputValue | [0]" --output text)
WEB_REPO=$(aws cloudformation describe-stacks --stack-name swad-staging --query "Stacks[0].Outputs[?OutputKey=='WebRepository'].OutputValue | [0]" --output text)
aws ecr get-login-password | docker login --username AWS --password-stdin "${API_REPO%%/*}"
docker build --platform linux/amd64 -f deploy/Dockerfile.api -t "$API_REPO:$SHA" .
docker build --platform linux/amd64 -f deploy/Dockerfile.web -t "$WEB_REPO:$SHA" .
# Scan container images and fix serious vulnerability findings before push.
docker push "$API_REPO:$SHA"
docker push "$WEB_REPO:$SHA"
API_DIGEST=$(aws ecr describe-images --repository-name "${API_REPO#*/}" --image-ids imageTag="$SHA" --query 'imageDetails[0].imageDigest' --output text)
WEB_DIGEST=$(aws ecr describe-images --repository-name "${WEB_REPO#*/}" --image-ids imageTag="$SHA" --query 'imageDetails[0].imageDigest' --output text)
API="$API_REPO@$API_DIGEST"
WEB="$WEB_REPO@$WEB_DIGEST"
~~~

Register candidate task definitions (does not touch running services), then bootstrap and migrate:

~~~bash
python ops/aws_release.py --stack swad-staging --bucket YOUR_PRIVATE_TEMPLATE_BUCKET --role YOUR_CFN_EXECUTION_ROLE_ARN --apply candidate --image "$API"
python ops/aws_release.py --stack swad-staging --apply bootstrap
python ops/aws_release.py --stack swad-staging --apply migrate
~~~

Bootstrap is privileged, one-time; rerun only for reviewed rotation. Migration must exit 0. Fresh DB admin/MFA via short-lived Ops task (never demo seed in production):

~~~bash
python ops/aws_release.py --stack swad-staging --apply ops
aws ecs execute-command --cluster YOUR_CLUSTER --task YOUR_OPS_TASK_ARN --container ops --interactive --command "python -m app.cloud_entry python -m app.connected.cli admin --email admin@example.com"
aws ecs execute-command --cluster YOUR_CLUSTER --task YOUR_OPS_TASK_ARN --container ops --interactive --command "python -m app.cloud_entry python -m app.connected.phase6_cli enroll-admin-mfa --email admin@example.com"
aws ecs stop-task --cluster YOUR_CLUSTER --task YOUR_OPS_TASK_ARN
~~~

Wait for Exec agent RUNNING. Restrict IAM to ops tasks only; use private terminal and interactive password/OTP prompts, never command-line secrets. For migrated data use original administrator/field key. Back up and run existing encrypt-documents CLI interactively to encrypt legacy documents before requiring production access. Ops task self-stops in 30min, stop after use. Validate ECS Exec permissions and Session Manager plugin in staging.

Initial deployment:

~~~bash
python ops/aws_release.py --stack swad-staging --bucket YOUR_PRIVATE_TEMPLATE_BUCKET --role YOUR_CFN_EXECUTION_ROLE_ARN --apply release --api "$API" --web "$WEB" --release "$SHA"
python ops/cache_alarms.py --stack swad-staging --apply
python ops/aws_release.py --stack swad-staging smoke
~~~

Release driver takes pre-migration RDS snapshot, waits for candidate migration exit 0, updates services under rolling circuit breaker, verifies HTTPS version/readiness, role rejection, same-origin SPA routing, public/private CDN paths and exact task revisions. On smoke failure reverts old app images (not schema); first release failure disables services. Record snapshot and old/new image digests, check dashboard and real flows.

### Migration of existing local PostgreSQL — separate approved DBA operation

Do not overwrite working local DB or import demo data. Take checked pg_dump custom format backup; test restoration to a **separate** RDS instance via approved private connectivity (SSM/VPN/private migration task, no public 5432). Most current local tables occupy public; cloud uses swad,public. Review schema mapping/restore with DBA: restore app objects as swad_migrator, install PostGIS as RDS admin, move app-owned tables/sequences/functions/indexes/triggers to swad, verify grants and migration ledger. Apply controlled migration, encrypt legacy docs. There is no universal safe one-command rewrite of a live DB. Compare rows, sample orders/financial totals, photos, MFA/encrypted docs, delivery codes and permissions; use original matching keys. Freeze writes and take synchronized final backup for approved cutover; reconcile any changes with payment providers. No stale restore or payment replay.

## 6. GitHub CI/CD

CI checks four builds/typechecks, real PostgreSQL/PostGIS/Redis regression tests, Python syntax/lint, infrastructure lint/structural check, dependency/secret scans, Playwright all roles, logical backup/restore. Release workflow runs on trusted main only, gates on CI, builds API/web once, scans, pushes immutable Git-SHA tags, deploys staging. Manual production promotion reuses same tested image digests after protected environment approval. Auto deployment is disabled unless explicitly enabled. npm lock included; container build records installed Python versions. Python supported ranges/base tags/actions are not yet fully hash-pinned: review and pin approved resolved versions/digests at first successful cloud CI run before production.

1. GitHub Settings: protect main with PR reviews, required CI, no force push; create staging and production environments. Restrict deployment branch to main, require independent production reviewer. If private repo plan cannot enforce approval, do not enable CI production; use approved separate operator release.
2. Create IAM OIDC provider https://token.actions.githubusercontent.com with sts.amazonaws.com audience. Use infra/aws/github-oidc.json as starting scoped role for each environment. Enter exact repo (SriNischal/Updated-SwadConnect-Project if still current), exact env, stack name, existing private artifact bucket, scoped CFN execution role ARN, stack outputs MigratorExecutionRole/PlainTaskRole, database ARN and ECR ARNs. Verify IAM permissions/CFN generated change-set naming in staging. CI cannot bootstrap RDS admin or execute Ops task; avoid broad static access keys.
3. Set environment variables AWS_RELEASE_ROLE, AWS_REGION, SWAD_STACK, CFN_TEMPLATE_BUCKET, CFN_EXECUTION_ROLE. Also stage SWAD_STAGING_URL as the customer staging origin for passive ZAP baseline. Set repository variable SWAD_ENABLE_CLOUD_DEPLOY=true only after initial bootstrap & staging release. Otherwise manually dispatch Cloud release.
4. Separate staging/prod VPCs, databases, secrets and provider projects even if in dedicated same AWS account/region. Production pulls same staging ECR digests. For separate AWS accounts/regions configure ECR replication/cross-account policies and verify equivalent digests; workflow assumes both can access the release registry.
5. Validate staging real Android/iOS HTTPS, four web flows, provider TEST callbacks, WSS idle/recovery, DAST findings, load test, rollback, backups. Set up production foundation/keys/admin separately before manual promote. Review and approve high/critical security fixes; no "green" status without real workflow results.

## 7. Monitoring and incident operations

Structured CloudWatch EMF request metrics, request ID, matched route template, status/latency, no user content, address, email, OTP, token, raw query or body in this instrumentation. HTTP Uvicorn access log disabled in cloud. API gauges pool wait/size, open WebSockets/LISTEN state. Worker emits heartbeat, pending/dead/old jobs, failed/pending push, pending public/private mirrors, Redis available; provider configuration presence is not live provider health. CloudWatch Container Insights, ALB health/errors/latency, RDS CPU/storage/connections, Redis eviction/memory per-node alarms (run helper), WAF and Backup job status. Confirm SNS subscription. Dashboard thresholds are pilot defaults. Review provider dashboard success/error/quota data separately; no provider live results here.

| Severity | Action |
|---|---|
| P1 outage | API unhealthy, 5xx, Redis unavailable, RDS storage pressure: page on-call, check ready/dependency state/task revisions, app rollback if release caused failure. |
| P1 data/security | DB failover, missing encryption key, suspected breach or payment mismatch: freeze affected writes, preserve evidence, involve DBA/security/payment owner. Never blindly replay financial changes. |
| P2 degradation | Latency/pool wait, job age/dead jobs, missing worker, push/media failures: investigate queue leases, locks, resource pressure and provider status. |
| P3 capacity/cost | CPU/memory/storage, cache hit rate, retention, cost: test before increasing resources. |

Test alert delivery and recovery in isolated stage by controlled task/worker stop, Redis outage, S3 error, DB failover and deployment failure. Define named on-call owners, ticket severity, escalation and response SLAs before launch. Review P95/P99, DB locks/IOPS, Redis hits/evictions, queue lag, provider quotas, WSS reconnects, cost and error budget at measured traffic.

## 8. Backup, disaster recovery, rollback

- RDS automated encrypted backups/PITR: 7 days stage, 14 days prod; daily AWS Backup plan 35-day retention; optional copy to destination-region vault (precreate vault/KMS and grant Backup role access; validate restore). Prod Multi-AZ protects AZ outages, not region-wide outages. Release snapshots are additionally created before schema migration. Owner must prune reviewed expired release snapshots or automate per retention policy; do not delete the last verified recovery point.
- S3 private media bucket versioned, encrypted, 30-day noncurrent retention. DB stores canonical content; after verified failover to a new bucket, DBA can reset only object_key columns to NULL during controlled maintenance so worker rebuilds mirrors from canonical DB (no delete of source content). Keep runtime secret/key backups independently encrypted in approved recovery region/account. Database backup alone does not restore decryptability or handover codes.
- Local/test backup: set PGHOST, PGPORT, PGUSER, PGDATABASE and use .pgpass or secure password prompt; run bash ops/backup_local.sh /absolute/private/swad.dump, then bash ops/restore_local.sh /absolute/private/swad.dump swad_dr_test (fresh DB name). It verifies checksum, archive readability, refuses non-drill names/overwrite; compare counts, orders and encrypted fixture. Use matching PostgreSQL/PostGIS client/extension. Backup scripts require pg_dump/pg_restore/createdb/psql; local backups require disk access control/encryption.
- **Actual cloud DR rehearsal**: create dedicated recovery SG in source VPC with no inbound access. Use ops/dr.py --stack swad-staging --target swad-dr-20261229 --security-group YOUR_RECOVERY_SG --snapshot YOUR_STAGING_SNAPSHOT, or --point-in-time latest; default plan only. Add --apply to create new private DB. RDS snapshot origin must match selected stack, target name distinct, restore never changes live DB/DNS.
- After restore, authorize temporary port 5432 inbound only from approved ops task SG; use private ops task with SWAD_DB_HOST overridden to recovery endpoint, current or snapshot-matching keys, run python -m app.cloud_entry python -m app.connected.dr_check. Verify aggregate counts against snapshot ledger, encrypted docs and delivery codes, order/payment state, real app smoke in isolated environment, timestamps. Disable provider calls/notifications during drills. Remove temporary access and delete **drill instance only** after evidence/owner approval. Record real restore duration and recovery-point age. Proposed pilot objectives: regional RPO <=24 hours with daily verified cross-region copy; local PITR RPO <=15 min subject to measured restorable time; RTO <=4h subject to observed drills. These are goals, not proven SLAs.
- For app rollback use ops/aws_release.py --stack swad-staging --bucket ... --role ... --apply rollback --api PREVIOUS_API_DIGEST_URI --web PREVIOUS_WEB_DIGEST_URI --release PREVIOUS_GIT_SHA. Same additive schema must remain backward-compatible. Do not automatically downgrade schema. For corrupt DB, follow approved restore/failover, reconcile provider state, restore DB to alternate endpoint, update app connection config through reviewed IaC, test and approve cutover; never edit orders or payment tables to make a deployment pass.
- Regional incident: build an approved alternate-region stack with same release digests and preserved keys, restore verified cross-region recovery point, reconstruct media, switch DNS only after smoke and business reconciliation. Test exact process before go-live. No automatic cross-region traffic failover configured.

## 9. E2E, security, scale and mobile checks

CI runs 126 backend tests at the delivered baseline, four-role browser smoke at 320/390/768/1440, dependency/secret/security gates. Staging additionally needs real flows: register/login/OTP/recovery/MFA; location, search, upload and display images; partner accepts/prepares; rider assignment/tracking/handover/delivery; admin permissions/cancellations, refunds and reconciliation; realtime reconnect; FCM and payment webhook sandbox; TLS, CORS, WSS and upload size. Run authorized staging ZAP passive baseline via workflow, review findings. Run preliminary read-only k6 with SWAD_STAGING_URL=https://api-stage.example.com k6 run ops/staging-load.js; it is deliberately 5 VUs/60s, only readiness, *not* a capacity benchmark. Then use Phase 5 test cases and synthetic dataset for arrival-rate workload, read/write/browse/cart/checkout/driver updates, realistic traffic, peak order/s and active users/WSS, failure testing and performance tuning. Security penetration test before public launch.

All four native Android/iOS source projects included. Existing Phase 1 emulator/USB debug APKs continue using local API; they do not become cloud apps automatically. For staging HTTPS after domain available:

~~~powershell
npm ci
npm run mobile:android -- all https https://api-stage.example.com/api/v1
~~~

Produces debug APKs in mobile-output/https; use your same debug signing key to update installed APKs. iOS uses macOS/Xcode, e.g. npm run mobile:prepare -- customer ios https https://api-stage.example.com/api/v1. Production must use signed Android App Bundles/iOS archives with separate signing secrets, store review and actual devices. Current Capacitor push/geolocation background support limitations from earlier phases remain; cloud runtime config applies to web deployment, mobile builds set API URL and appropriate public map key at build time.

## 10. Verification and exit gates

Local evidence in docs/phase2-evidence. No AWS resources created, DNS/TLS certificates, CI runner, Docker image builds/scans, cfn-lint or live provider/account integrations verified here. Before release, obtain AWS owner approval/region/cost, configure accounts/roles/DNS/test provider secrets, run cfn-lint and AWS Change Set, deploy staging, test security gates and E2E incl APKs, verify backup restore, monitoring notification and rollback on real AWS, complete independent security/load checks and approve production. Use original roadmap Phase 2 exit gate: staging runbooks and rollback proof. Local mocks and cold physical restore are evidence of code behavior, not proof of AWS operation.

References (official documentation):
- ECS deployment failure detection: https://docs.aws.amazon.com/AmazonECS/latest/developerguide/deployment-failure-detection.html
- RDS PostGIS: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Appendix.PostgreSQL.CommonDBATasks.PostGIS.html
- RDS managed master secret: https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-properties-rds-dbinstance-masterusersecret.html
- CloudFront function ARN: https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-resource-cloudfront-function.html
- ECS Container Insights: https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/deploy-container-insights-ECS.html
- GitHub OIDC for AWS: https://docs.github.com/en/actions/security-for-github-actions/security-hardening-your-deployments/configuring-openid-connect-in-amazon-web-services

Operational metrics are capped at 10,001 pending/dead/mirror items per sample (at the cap the count is a lower bound); use dedicated approved analytical queries for precise large-table totals. Do not run unbounded dashboard queries every few seconds.
