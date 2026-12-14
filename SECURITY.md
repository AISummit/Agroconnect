# SECURITY

What protects AGROCONNECT AI, where it lives in the code, and what is still
missing. Every claim names the file it can be checked in.

---

## 1. Authentication

### 1.1 Password hashing

`backend/app/core/security.py`

| Path | Parameters | Notes |
|---|---|---|
| **Argon2id** (default) | `time_cost=3`, `memory_cost=65536` (64 MiB), `parallelism=2` | Requires `argon2-cffi` (pinned 23.1.0). Produces `$argon2id$…` |
| **PBKDF2-HMAC-SHA256** (fallback) | 260,000 rounds, 16-byte random salt | Format `pbkdf2_sha256$<rounds>$<salt_b64>$<digest_b64>`; used when argon2 cannot be imported, so the platform still boots |
| Verification | `hmac.compare_digest` for PBKDF2; `PasswordHasher.verify` for Argon2 | A stored hash's own prefix selects the algorithm, so migrations are transparent |
| Rehash-on-login | `needs_rehash()` | Argon2 parameter upgrades and PBKDF2→Argon2 transitions are handled by rehashing after a successful login |

Password policy: `PASSWORD_MIN_LENGTH` (default 8) — see the auth router's
registration/reset handlers. Complexity rules are not enforced in code; keep the
length floor high rather than adding character-class theatre.

### 1.2 Tokens

| Token | Form | Lifetime | Storage |
|---|---|---|---|
| **Access** | JWT, HS256, claims `sub`, `role`, `type="access"`, `iat`, `exp`, `jti`, `iss=mfa_issuer` | `ACCESS_TOKEN_MINUTES` (60) | Client memory only; sent as `Authorization: Bearer <token>` |
| **Refresh** | Opaque `secrets.token_urlsafe(48)` | `REFRESH_TOKEN_DAYS` (14) | **SHA-256 hash** in `refresh_tokens.token_hash` — the raw value never touches the DB |

* `decode_token()` validates signature **and** issuer, and rejects a token whose
  `type` is not the expected one (an access token cannot be used as a refresh).
* **Rotation:** `POST /auth/refresh` revokes the presented row
  (`revoked_at = utcnow()`) and issues a new one with `rotated_from = <old id>`,
  so a chain of sessions is auditable.
* **Reuse detection:** presenting an already-revoked refresh token revokes the
  whole family defensively and returns `refresh_token_reused` — the standard
  mitigation for a stolen-token replay.
* `GET /auth/sessions` lists active (non-revoked, unexpired) sessions;
  `DELETE /auth/sessions/{id}` and `POST /auth/logout` (`all_devices: true`)
  revoke them.
* Every auth event is audited (`auth.refresh`, `auth.logout`, …) with IP and
  request id.

### 1.3 Brute-force protection

* **Rate limiting:** `RateLimitMiddleware` applies `RATE_LIMIT_PER_MINUTE`
  (240) to `/api/v1/*` and `RATE_LIMIT_AUTH_PER_MINUTE` (30) to any path
  containing `/auth/`, keyed by client IP, with a `Retry-After` header and a
  consistent error envelope (`core/ratelimit.py`).
* **Account lockout:** failed logins increment a counter on
  `users.extra["login_failures"]`; at `MAX_LOGIN_ATTEMPTS` (8) the handler sets
  `extra["locked_until"] = now + LOGIN_LOCKOUT_MINUTES` (15) and refuses further
  attempts until it passes.
* **OTP:** 6 digits generated with `secrets.randbelow`, stored as
  `otp_codes.code_hash`, single-use via `consumed_at`, expiry via `expires_at`,
  and an `attempts` counter to stop enumeration.
* **Password reset:** `reset_token_hash` + `reset_token_expires_at` on `users`;
  on success all refresh tokens are revoked so a reset logs out every device.

### 1.4 MFA

`mfa_enabled`/`mfa_secret` on `users`; `POST /auth/mfa/enable` returns a
provisioning payload, `POST /auth/mfa/verify` confirms a code,
`POST /auth/mfa/disable` turns it off. The issuer label is `MFA_ISSUER`.
The secret is stored on the user row — in production it should be encrypted at
rest with a KMS-backed key (see [hardening backlog](#known-gaps--hardening-backlog)).

---

## 2. Authorization (RBAC)

**Source of truth:** `backend/app/constants.py` → `PERMISSIONS` (45 permission
codes of the form `<domain>:<action>`) and `ROLE_PERMISSIONS` (10 roles).

**Runtime extension:** `role_permissions` rows let an admin grant a permission to
a role without shipping code. `deps.permissions_for()` = `ROLE_PERMISSIONS[role]
∪ role_permissions(role)`.

**Enforcement:** on the server only, via FastAPI dependencies in
`backend/app/core/deps.py`:

```python
user = Depends(require_permissions("listing:create"))
user = Depends(require_roles(ROLE_ADMIN, ROLE_SUPPORT))
```

`require_permissions` returns `403 missing_permission` with
`details.required` / `details.missing`; `require_roles` also lets `admin` through
(`code="role_not_allowed"` otherwise). `get_current_user` additionally rejects
deleted, inactive and suspended accounts (`code="account_inactive"`).

Ownership checks (e.g. "a farmer may PATCH only their own listing") live in the
service layer, not in the token: a JWT is proof of identity, never of ownership.

**Role classes:** `SELLER_ROLES` (farmer, cooperative_manager),
`BUYER_ROLES` (buyer, wholesaler, retailer, restaurant, cooperative_manager),
`STAFF_ROLES` (admin, support_officer).

---

## 3. Transport, headers and CORS

* **CORS:** `settings.cors_origins` (default `localhost:3000`, `127.0.0.1:3000`,
  `localhost:8081`, `localhost:19006` — web + Expo), `allow_credentials=True`,
  `expose_headers=[REQUEST_ID_HEADER]`. In production set the real origins; never
  ship `*` with credentials.
* **Request correlation:** `RequestContextMiddleware` accepts or generates
  `X-Request-ID`, echoes it on the response and puts it in every log line and
  error envelope. `client_meta()` also honours `X-Forwarded-For` for the audit
  IP — correct only behind a trusted proxy that overwrites the header.
* **Compression:** `GZipMiddleware` ≥ 800 bytes.
* **TLS:** terminated at the reverse proxy (see [DEPLOYMENT.md](DEPLOYMENT.md#6-reverse-proxy-and-tls)).
  The app itself does not enforce HTTPS; production must.

---

## 4. Input validation and uploads

* Every request body is a Pydantic v2 model in `app/schemas/`; unknown fields are
  not silently trusted, types are coerced and constrained.
* Validation failures return `422` with the standard envelope and a
  per-field `details` list — never a stack trace.
* **Uploads** (`app/services/storage.py`):
  * MIME allow-list `image/jpeg`, `image/png`, `image/webp`
    (`constants.ALLOWED_IMAGE_TYPES`, mirrored in `storage.ALLOWED`);
  * non-empty, `≤ MAX_UPLOAD_BYTES` (5 MiB);
  * filename generated server-side as `<uuid12>-<sha256[:16]><ext>` — the
    client filename is never used, so `../`, NUL bytes and double extensions are
    impossible;
  * S3 or local write, with **local fallback** if S3 fails;
  * served from `/uploads/<subdir>/<file>` (StaticFiles). Uploaded files are
    served with their stored content type — see the hardening backlog for the
    `Content-Disposition`/CSP recommendation.

---

## 5. Webhook and provider verification

| Provider | Header | Algorithm | Config | Behaviour on failure |
|---|---|---|---|---|
| **WhatsApp Cloud API** | `X-Hub-Signature-256` | HMAC-SHA256 of the raw body with the app secret | `WHATSAPP_APP_SECRET` | Signature checked before any state change; message dedupe on `messages.external_message_id`. **When the app secret is empty, verification is deliberately skipped and labelled `method="skipped_no_app_secret"`** — acceptable for dry-run/demo only |
| **Paystack** | `x-paystack-signature` | HMAC-SHA512 of the raw body | `PAYSTACK_WEBHOOK_SECRET`, falling back to `PAYSTACK_SECRET_KEY` | `payment_events.signature_valid = false`; payment not marked paid |
| **Flutterwave** | `verif-hash` | Static secret compared with `hmac.compare_digest` | `FLUTTERWAVE_WEBHOOK_HASH` | Same as Paystack |
| **Demo** | `x-demo-signature` | HMAC-SHA256 with a documented sandbox secret | `DEMO_WEBHOOK_SECRET` in `integrations/payments.py` | Same code path as live providers |

Implementation: `backend/app/integrations/payments.py`
(`verify_webhook(raw_body, headers) -> (payload, signature_valid)`) and
`backend/app/integrations/whatsapp.py` (`verify_signature()` returning a
structured verdict). Rules:

1. Verify the **raw body bytes** — not a re-serialised JSON object.
2. Compare with `hmac.compare_digest` (constant time).
3. Persist the event first (`payment_events.event_id` unique) so a redelivery is
   a no-op; then update payment/order in one transaction.
4. Never trust a status supplied by the client; a redirect/checkout return is not
   a payment. `POST /payments/verify` re-fetches the transaction server-side.

---

## 6. Idempotency

| Operation | Mechanism |
|---|---|
| Order creation | `orders.idempotency_key` unique; the same key returns the existing order instead of double-booking stock |
| Payment initiation | `payments.idempotency_key` unique |
| Payment webhook | `payment_events.event_id` unique (one row per provider event) |
| WhatsApp inbound | `messages.external_message_id` unique |
| Notifications | `notifications.dedupe_key` unique (`<key>:<channel>`) |
| Match persistence | `matches` unique on `(listing_id, demand_id)` with upsert semantics |
| Inventory | Conditional `UPDATE … WHERE quantity_reserved + qty <= quantity` + `rowcount` check, not read-modify-write |

---

## 7. Audit logging

`backend/app/services/audit.py`, table `audit_logs`.

Every mutating service records **before commit**, so a rolled-back transaction
leaves no false history:

```python
audit.record(db, action="order.created", entity_type="order", entity_id=o.id,
             actor=user, after=audit.snapshot(o),
             ip_address=meta.ip, request_id=meta.request_id)
```

Recorded fields: `actor_id`, `actor_role`, `action`, `entity_type`, `entity_id`,
`before`/`after` JSON snapshots, `ip_address`, `user_agent`, `request_id`,
`created_at` (UTC, indexed). Action names are dotted and stable
(`auth.refresh`, `order.created`, `listing.moderated`, …), which makes the log
queryable by domain. Staff read it through `GET /admin/audit-logs`
(`admin:audit`).

`audit.snapshot()` deliberately serialises scalar columns only — no password
hashes, tokens or secrets end up in the JSON blobs.

---

## 8. Secrets management

* All secrets come from the environment through
  `pydantic-settings` (`app/core/config.py`), loaded from `.env` at the repo root
  or `backend/.env`. Nothing is hard-coded except clearly-marked development
  defaults.
* `JWT_SECRET` has a dev-only default (`"dev-only-change-me-…"`). **Any shared
  environment must override it** — that is the first item on the deployment
  checklist.
* `.env.example` documents every variable with secrets left blank; `.env` is
  never committed (the repository `.gitignore` keeps `.env.example` files and
  ignores `.env`/`.env.*`).
* The demo provider's webhook secret is intentionally public and documented; it
  protects nothing but the sandbox path.
* Provider clients read keys from settings at call time, so rotating a key is a
  restart, not a code change.

---

## 9. NDPA 2023 notes

The Nigeria Data Protection Act 2023 applies to farmer/buyer/transporter personal
data. Current posture:

| Principle | Implementation |
|---|---|
| **Lawful basis & purpose limitation** | Data is collected to match supply/demand and settle transactions; `users.extra`, `users.preferences` are free-form extensions, not a dumping ground |
| **Data minimisation** | Registration asks for role, name, email/phone, password; geography is state + LGA (+ optional precise lat/lon on farms, listings, deliveries). No NIN/BVN or date of birth is required |
| **Storage limitation** | Retention policy per table in [DATABASE.md](DATABASE.md#7-retention-and-growth); no automated purge job yet |
| **Accuracy** | Profile PATCH endpoints, `verification_status` decided by staff, `audit_logs` before/after snapshots |
| **Security safeguards** | Argon2id hashes, hashed tokens and OTPs, server-side RBAC, rate limiting, audit trail, TLS at the proxy |
| **Data subject rights** | Self-service profile read/update (`GET/PATCH /users/me`), password change, session revocation. **Export and erasure endpoints are not implemented** — `users.deleted_at` exists for soft deletion |
| **Cross-border transfer** | Only if an LLM/payment/SMS provider outside Nigeria is configured — record the provider and its region when enabling it (`GET /api/v1/meta` names the live modes) |
| **Breach readiness** | `audit_logs`, `request_id` correlation and structured JSON logging give the timeline needed for a 72-hour notification |
| **Children / special categories** | Not intentionally collected |

Practical rule already enforced in code: **personal data is never placed in a
log line** unless it is the identifier needed to trace the request, and secrets
are excluded from audit snapshots.

---

## 10. Known gaps & hardening backlog

Ordered by risk × effort. None of these is a claimed vulnerability; they are the
honest edges of the current implementation.

1. **Rate limiting is per-process** unless Redis is configured. Behind multiple
   workers, effective limits multiply. *Fix:* Redis-backed counters (the module
   documents the intent; the code path is the in-memory window today).
2. **No HTTPS enforcement in the app.** Relies on the reverse proxy. Add
   `Strict-Transport-Security` and a redirect at the proxy.
3. **Refresh-token family tracking is per-chain, not per-family-id.** Reuse
   detection revokes by walking `rotated_from`; a `family_id` column would make
   it exact and cheaper.
4. **`mfa_secret` is stored plaintext on `users`.** Encrypt with KMS or a
   `MFA_ENCRYPTION_KEY`.
5. **No CSP / security headers middleware.** Add CSP, `X-Content-Type-Options`,
   `Referrer-Policy`, `X-Frame-Options` (or configure them at the proxy), and
   serve uploads with `Content-Disposition: inline` plus a restrictive CSP so a
   crafted "image" cannot execute.
6. **Upload validation trusts the declared MIME type.** Verify magic bytes
   (`Pillow` is already a dependency) before accepting, and strip EXIF.
7. **No account-level anomaly detection** (impossible-travel, concurrent
   sessions from distant IPs). The `risk_alerts` machinery is the natural home.
8. **No field-level encryption for bank details** (`farmer_profiles.bank_name`,
   `account_number`, `transporters.*`). Consider encrypting account numbers.
9. **No automated data-subject export/erasure.** Needed for NDPA response
   SLAs.
10. **Secrets have no rotation procedure documented in code.** Add a runbook
    entry for `JWT_SECRET` rotation (which invalidates access tokens immediately
    and refresh tokens at the next rotation) and for provider keys.
11. **Demo credentials are public by design** (`Demo1234!`). Never enable
    `DEMO_MODE` in production; the `/api/v1/meta` `demo_mode` flag makes the
    mistake visible.
12. **`X-Forwarded-For` is trusted for audit IPs.** Only safe behind a proxy
    that overwrites it; otherwise a client can forge the recorded IP.

---

## 11. Security checklist for a new deployment

- [ ] `ENVIRONMENT=production`, `DEBUG=false`, `DEMO_MODE=false`
- [ ] `JWT_SECRET` set to ≥32 random bytes, stored in the platform's secret store
- [ ] `CORS_ORIGINS` limited to the real frontend origin(s)
- [ ] `DATABASE_URL` uses a least-privilege DB user (no superuser, no `CREATEDB`)
- [ ] TLS terminated with a valid certificate; HTTP redirected; HSTS on
- [ ] Provider keys set and webhook URLs registered with the correct secrets
- [ ] `WHATSAPP_DRY_RUN=false` only when the Meta app is verified
- [ ] `UPLOAD_DIR` or `S3_BUCKET` writable and backed up
- [ ] Logs shipped with `LOG_JSON=true` and `request_id` preserved
- [ ] `alembic upgrade head` run; `GET /health` returns `200`
- [ ] `GET /api/v1/meta` reports the expected `modes` (no accidental `demo`)
- [ ] Backups verified by an actual restore, not just a scheduled job
