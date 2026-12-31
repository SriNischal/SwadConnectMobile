# Advanced support, disputes and trust & safety operations

This release adds a shared support workspace over existing tickets. It does not replace the existing order lifecycle, refund authorization, settlement/payout, rider release, account deletion, or fraud investigation records.

## Getting started (local Windows development)

1. Back up your existing PostgreSQL database and preserve the working backend .env and private encryption/handover keys outside Git. Extract the new cumulative source to a new directory. Keep the previous version for rollback. Rehearse migration 024 against a staging copy before deploying to a populated production database (the classification expression index is reindexed).
2. In the new project's backend directory, activate/create your virtual environment, install requirements with `python -m pip install -r requirements.txt`, and use the same PostgreSQL and Redis configuration as the previous release. Migration 024 applies transactionally during initialization; do not run individual SQL statements manually.
3. Secure evidence uploads require the **existing** persistent `SWAD_FIELD_ENCRYPTION_KEY`. If this installation has never used field encryption, generate a fresh key locally with `python -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"`. Paste the generated value into your private backend .env. Keep it in a production secret store and backup/restore it securely; never rotate casually, publish it, or allow it into Git. Without a key, text support still works but image upload returns 503.
4. Start `python -m uvicorn app.main:app --env-file .env --host 0.0.0.0 --port 8000`. Use the existing database configuration and CORS settings. Run only one local process on 8000. Open `http://127.0.0.1:8000/docs`. For background SLA work start `python -m app.connected.task_worker` in a second backend terminal with the same environment.
5. From the project root run `npm.cmd ci`, then `npm.cmd run dev`. Admin 5181, restaurant partner 5182, rider 5183, customer 5184. Sign in normally. Open **Support operations** in Admin and **Support centre** for requesters. Configure one or more active existing administrators for automatic routing and capacity; creating a support assignment does not create a new user or grant a role. For staging/production, configure at least two independent admin accounts for appeal reviews and retain existing MFA requirements.

## Workflows and scope

| Role | Workflow |
|---|---|
| Customer | General support, owned-order disputes, payment/refund concerns, delivery disputes, active safety restriction appeals |
| Restaurant partner | Own restaurant/order disputes, payment concerns, eligible restaurant payout-batch disputes, active restaurant restriction appeals |
| Rider | Assigned delivery disputes, payment/cash issues, own payout-batch disputes, active rider restriction appeals |
| Admin | Queue, filters, assignment/capacity, priority and response target, threaded replies, audit history, restricted evidence, reviewed resolution and safety appeal decision, 7/30-day analytics |

Open a ticket with a meaningful description and valid reference where required. References must belong to the requester. A request key makes identical submissions and messages replay-safe; reusing it for different payloads returns conflict. One appeal is permitted per hold. Choose a relevant ticket type. The form accepts database order or finance batch IDs from existing order or payout screens; safety appeal selection lists only active restrictions. Old tickets and replies remain visible. Requesters can reply while a case is open and rate it 1–5 after closure. Agent responses appear automatically through foreground polling (8 seconds for conversation; detail status 12 seconds). Polling stops for closed ticket detail; refresh remains available.

Existing specialized cases (order resolution/refund, pre-pickup rider release, privacy) remain controlled by their original workflows. The new workspace cannot close these linked cases through generic resolve. Follow the link to existing admin tools. Ordinary support resolution records a result and notification; it cannot cancel/deliver an order, credit a wallet, refund, or pay a restaurant/rider. Refer to specialized financial tools for a separately authorized monetary outcome. Generic legacy resolve behavior is otherwise unchanged; fraud appeals are specifically protected from generic closure. Appeal review can uphold or release the precise hold with both ticket and fraud-case version checks, a written explanation and explicit confirmation. Staging/production review must be by a different administrator from the hold creator and fraud reviewer. Expired/released holds are reported already inactive. Release preserves the fraud audit and changes only the restriction. Do not include internal risk details in requester-visible notes.

## PostgreSQL and worker

Migration `024_support_operations.sql`: `support_agents`, `support_work`, `support_messages`, `support_events`, `support_evidence`, `support_feedback`. FK constraints, unique request keys, one appeal per hold, cursor indexes, assignment and status indexes. Existing tickets are backfilled without invented response dates; historical replies retain unknown timestamps. Triggers synchronize new tickets, status transitions and legacy replies. Use existing support triage classifier with expanded subjects and an updated expression index.

Queues: customer support, operations, finance, safety review, onboarding, privacy. Normal/high/urgent priority. A queue-matched available admin is selected by workload/capacity; no automatic assignment beyond capacity. Manual routing changes require version and note. With the background worker running, bounded batches return unavailable assignees to the queue, try unassigned work, and flag first-response/resolution violations. Resolution goal is the greater of 4× first-response target and first-response target + 60 minutes. Clocks are continuous elapsed time, not business hours; no SLA promise. Escalation is deduplicated and notifies assigned agents in-app. Unassigned escalations remain visible in admin dashboard. Review overdue/unassigned cases regularly.

## API inventory (prefix /api/v1)

Owner base `/{role}/support-center` (role customer, partner, rider):

- GET/POST /tickets — cursor list with open/resolved filter, new structured ticket.
- GET /tickets/{tid} — scoped case, due targets, outcome, linked workflow and evidence metadata.
- GET/POST /tickets/{tid}/messages — cursor list and idempotent reply.
- POST /tickets/{tid}/evidence — base64 JPEG/PNG and optional caption, idempotent upload.
- GET /tickets/{tid}/evidence/{eid} — scoped authenticated image retrieval.
- POST /tickets/{tid}/feedback — one immutable rating and optional comment after resolution.

Admin base `/admin/support-center`:

- GET /dashboard?days=7 or 30 — open counts, queue counts, SLA violations, response time, recent CSAT.
- GET /tickets — status, queue, priority, kind, assignment, escalation filters, cursor.
- GET /tickets/{tid} — detail and audit events.
- GET/POST /tickets/{tid}/messages; POST /tickets/{tid}/evidence; GET /tickets/{tid}/evidence/{eid}.
- GET/POST /agents — page existing admins, configure queue/availability/capacity.
- POST /tickets/{tid}/assign — expected version, nullable agent ID, note.
- POST /tickets/{tid}/route — queue, priority, stage, minutes, version, note.
- POST /tickets/{tid}/resolve — version, outcome, note.
- POST /tickets/{tid}/appeal — support and fraud versions, release/uphold, note and explicit confirmation.

## Security & operational limits

Bearer authentication and existing role/MFA safeguards, resource ownership checks, strict references and input validation, rate limiting, optimistic versions for decisions, transaction locks for state changes. Attachments: up to three per ticket; JPEG/PNG source <=3 MiB, sanitized/re-encoded JPEG <=2 MiB, existing AES-GCM field encryption with ticket/uploader/digest associated data, authenticated access. No public URLs or credentials. No documents, videos or PDF; production object-storage/antivirus scanning and retention/deletion policy remain future work. Conversations and captions are database text; do not enter secrets, card details, OTPs or identity documents. Configure appropriate database permissions, backups, encryption/transport and operational retention controls.

All administrators retain existing admin visibility; queue assignment is operational routing, not a new least-privilege authorization role. The current chat is polling-based; not a dedicated WebSocket conversation service. No emergency dispatch, AI arbitration, live payout/refund, SMS delivery or new push provider is introduced. Real device UAT, live provider settlement, production load test, external security audit, production hosting/monitoring and disaster recovery exercise are separate release gates. No 20 million user claim.

## Android QA

Emulator debug builds call http://10.0.2.2:8000/api/v1; USB debug builds call http://127.0.0.1:8000/api/v1 and need adb reverse tcp:8000 tcp:8000. Use one mode, not both. Install `adb install -r <filename>.apk`. If Android reports UPDATE_INCOMPATIBLE, use the previous signing key or back up needed app-local settings before uninstalling the old debug package. APKs are for local QA, not Play Store release. Regenerate release APK/AAB with production HTTPS, protected release signing and provider setup later.
