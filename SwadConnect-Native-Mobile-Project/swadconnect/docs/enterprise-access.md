# Enterprise access control, staff management and operational security

## Release scope

Cumulative release after Advanced Support (migration 024). Migration 025 is additive and runs under the existing migration mechanism. No new third-party service or Python/npm dependency is necessary. All four apps still share one backend and database. Existing customer/rider accounts and their own-account security controls remain intact. Existing admin and partner-owner accounts retain their existing authority; managed staff are new identities, not a bulk change to previous accounts.

## Windows local setup

Use an expendable staging/test database before touching production. Back up the existing PostgreSQL database and securely retain the private handover and field encryption keys. Extract this ZIP into a **new** directory. In the inner swadconnect folder, copy your working backend/.env to the new backend folder without changing the database connection, Redis, CORS, or other providers. Never commit this file or your keys. If an older backend already listens on 8000, stop it normally before starting this one. Avoid running conflicting workers against the same database.

From the new backend folder:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# Copy your existing working private .env into this folder first.
.\.venv\Scripts\python.exe -m uvicorn app.main:app --env-file .env --host 127.0.0.1 --port 8000
```

Local migration 025 runs automatically when startup migrations are enabled. Preserve all existing rows; do not run a new SQLite import, reseed your populated database, rerun historical SQL scripts, or manually alter access roles in pgAdmin. In environments that disable startup migrations, run the existing controlled migrator first (see phase2-deployment.md); do not run two migrations concurrently. Validate backup restore and rehearse in staging before production.

Check in pgAdmin **connected to the correct test database**:

```sql
SELECT version, applied_at FROM swad_schema_migrations WHERE version = 25;
SELECT count(*) FROM staff_accounts;
SELECT count(*) FROM staff_access_requests WHERE status = 'pending';
```

The first query should show one row. New staff tables begin empty; existing accounts are not automatically converted.

In a separate backend PowerShell terminal, start the existing worker:

```powershell
.\.venv\Scripts\python.exe -m app.connected.task_worker
```

The worker records expired access requests and temporary grants; expiry is enforced during authorization even when the worker is down. Use existing private Redis settings for shared production rate controls.

In the new root project:

```powershell
npm.cmd install
npm.cmd run dev
```

Admin localhost:5181, restaurant partner localhost:5182, rider localhost:5183, customer localhost:5184. API health: http://127.0.0.1:8000/health, API docs (local): http://127.0.0.1:8000/docs.

### Encryption and MFA prerequisites

Reuse your **existing** `SWAD_FIELD_ENCRYPTION_KEY` (32 random bytes URL-safe base64). If this deployment has never used a field key, generate one privately with:

```powershell
.\.venv\Scripts\python.exe -c "import secrets,base64; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

Put the value in the private backend/.env. Do not regenerate each launch or replace an existing key: encrypted KYC evidence and MFA secrets would become unreadable. Back up keys separately from database backups and store them in a secret manager for deployments. Staff always require password + TOTP for operational access. An initial password-only setup session is limited to onboarding and own account access, never operational data. Root administrators must use a password+TOTP session for staff management in staging and production. Enroll root admins **before** enabling the global `SWAD_ADMIN_MFA_REQUIRED=true` (see phase6-security-scalability.md). Do not disable MFA as a production workaround.

### Independent admin reviewer

Use two separately owned, named administrator accounts. If you have only one existing root admin, the existing trusted backend CLI privately prompts for the new password:

```powershell
.\.venv\Scripts\python.exe -m app.connected.cli admin --email reviewer@example.com --name "Independent reviewer"
```

Replace the example address with a distinct authorized employee email. Set a unique private password and enroll the authenticator for each admin. This trusted provisioning command creates an unrestricted administrator, not a managed employee. Only a trusted deployment operator may run it; never share the credentials with restaurant employees or create a second account controlled by the same approver to bypass genuine separation. A root reviewer cannot approve a request created by that same root account; the target cannot approve its own access. Partner owners initiate and platform administrators review.

## Admin and partner workflows

1. Sign in as the root admin or restaurant owner. Open Staff access (admin) or Team access (partner). Review dashboard totals, pending reviews, missing enrolled MFA, temporary grants and denied access in the last 24 hours.
2. Permission roles → Create permission role. Choose a name, department, and exact capabilities. A write permission requires its corresponding read permission. Current-password confirmation is required. Role definitions are immutable; create a replacement and request a change.
3. Staff accounts → Provision staff account. Use a fresh email, unique temporary password (12–128 characters), permission role ID, scope, meaningful reason and current password. Create approval request. Record the request ID. Initial account stays blocked. Deliver its temporary password using an approved secure out-of-band channel.
4. Access approvals → a separate authorized root admin reviews role, scope, reason and target, enters current password, confirms independent review, and approves or rejects. Requests expire after 24 hours. Rejected/expired pending accounts can resubmit activation. One pending request per staff member; retries of the same idempotency reference do not duplicate valid requests.
5. Staff member opens its corresponding app (platform admin staff use Admin; restaurant staff use Partner). Sign in using temporary password, choose a new private password and sign in again. Set up authenticator in Account security: enter private password, copy setup key into authenticator app, enter the current six-digit code, and sign in again with new code. No shared credentials. OTP sign-in/OTP recovery cannot bypass this boundary. No access to real work before all steps are completed.
6. Managed workspace shows only capabilities granted by server. Owner dashboard/deep links, legacy mutations and legacy WebSocket subscriptions are denied server-side. On managed accounts, focused data is paginated and refreshed by polling rather than broad legacy event subscriptions.
7. Manage staff details → inspect sessions, MFA status, role version and temporary grants. Request grant changes, reenable, credential reset, emergency permission; independent approval required. Immediate disabling or session/temporary-grant revocation reduces access and requires password, reason, current version. Credential reset after approval revokes all sessions and clears authenticator enrollment; the reviewer provides a new temporary password through an approved secure channel. Re-run onboarding. Disabling or permanent grant changes revoke sessions. Expired temporary grants are denied immediately.
8. Audit tab lists approvals, role creation, staff access decisions, denied resource access, operational work and revocations. Reasons for immediate actions are stored. Never enter passwords, private customer data or provider secrets in reasons or notes.

## Capabilities and scope

| Permission | Managed action |
|---|---|
| orders.read | Scoped order IDs, status and minimal preparation lines |
| orders.prepare | Accept placed orders with preparation time, mark accepted orders ready using existing validation |
| menu.read | Scoped menu item names, section, availability |
| menu.availability | Change item availability with expected-state checks; existing connected customer catalogue updated |
| support.read | General and operations tickets; no raw structured requester identity, evidence, finance, privacy, safety or specialist workflows |
| support.reply | Reply to eligible tickets using the actual staff actor; no ticket resolution, dispute money movement or fraud release |
| finance.read | Read-only settlement batch summaries (no bank, payment beneficiary, or transfer identifiers) |
| analytics.read | 7/30-day scoped order totals and delivery/cancellation counts |
| security.read | Limited managed-access event metadata |

Platform scope: global, restaurant city, delivery-zone city/area, or one restaurant. City/zone scope refers to the **restaurant's configured location**, not the customer's delivery address or a rider GPS position. Global platform finance may see redacted rider summaries; non-global finance sees restaurant summaries only. Managed restaurant staff are always limited to one restaurant actually owned by the initiating partner; only the six order/menu/finance/analytics permissions are allowed. They cannot use centralized support and security review. The UI shows bounded recent scope/role choices; older valid IDs may be entered manually. Scope is checked at the server for each list/action.

Emergency grant: a valid extra permission, same scope, 5–60 minutes, independent approval, no security.read escalation or root privileges. Write dependencies still apply. Expiry enforced server-side regardless of worker availability.

## APIs

All use the existing `/api/v1` prefix, bearer session authentication, validation, rate limiting and PostgreSQL transactions. GET pages use cursor+limit. Managed routes are deny-by-default. Management requires an authorized owner or root admin; review requires another root admin. Server—not UI—enforces privileges.

- GET /staff/manage/context, /roles, /accounts, /accounts/{uid}, /requests, /dashboard, /events
- POST /staff/manage/roles, /accounts, /accounts/{uid}/requests, /requests/{rid}/review
- POST /staff/manage/accounts/{uid}/disable, /revoke-sessions, /revoke-temporary
- POST /auth/staff/password
- GET /staff/work/orders, /menu, /support, /support/{tid}, /finance, /analytics, /security
- POST /staff/work/orders/{oid}/prepare, /menu/{did}/availability, /support/{tid}/reply
- Existing /auth/login, /auth/security, /auth/security/mfa/start, /auth/security/mfa/confirm, /auth/security/revoke and /auth/logout are reused.

## Android QA

All four Android Capacitor sources remain included. Eight local debug artifacts are separately packaged: four emulator (10.0.2.2:8000) and four USB (127.0.0.1:8000). They use the latest compiled web assets with the unchanged validated native shells, re-aligned and signed with the existing QA debug signing key. These are not release builds. See mobile-apps.md for SDK and CORS settings. Keep the backend running; for the emulator use the emulator bundle, for a connected physical device use the USB bundle and adb reverse tcp:8000 tcp:8000.

## Limitations and production acceptance

- Root admins and existing restaurant owners keep their original broad roles. Do not assign these accounts to everyday staff. Managed permissions cover the six scoped work areas above, not every historical admin/partner action. Cash, payouts, refunds, KYC approval, fraud hold/release, privacy operations and other privileged decisions stay in their existing workflows. Further granular workflows and existing-account entitlement review are future work.
- Basic email/number-pattern redaction of free text is best-effort, not complete DLP or anonymization. Structured private fields are omitted. Review policies, access and record retention.
- Audit events are database records, not tamper-proof external evidence or SIEM. External log forwarding, retention controls, incident response and independently tested security still needed.
- Physical Android/iOS device acceptance, app-store signing, live provider credentials, penetration testing, high-volume load tests, production DR rehearsals and real deployment were not performed. Debug HTTP packages are for local QA only.
