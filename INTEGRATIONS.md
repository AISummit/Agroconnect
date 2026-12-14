# INTEGRATIONS

Every external dependency, how it is called, how to verify it, and what happens
when it is not configured. The governing rule across all of them: **a missing
credential produces a labelled fallback, never a silent fake success.**

`GET /api/v1/meta` returns `modes` showing which of these are live:

```json
{
  "llm": "deterministic_fallback", "vision": "deterministic_fallback",
  "payments": "sandbox_demo", "whatsapp": "dry_run",
  "sms": "console", "email": "console", "maps": "internal",
  "storage": "local", "queue": "in_process"
}
```

---

## 1. WhatsApp Cloud API

Transport: `backend/app/integrations/whatsapp.py` (pure transport) and
`backend/app/api/v1/routers/whatsapp.py` (webhook + commands).

### Env

| Variable | Purpose |
|---|---|
| `WHATSAPP_PHONE_NUMBER_ID` | The Cloud API phone number id used in `/messages` |
| `WHATSAPP_TOKEN` | Permanent/system-user access token (`Bearer`) |
| `WHATSAPP_APP_SECRET` | Meta app secret for `X-Hub-Signature-256` |
| `WHATSAPP_VERIFY_TOKEN` | Echoed back during `GET` webhook verification (default `agroconnect-verify`) |
| `WHATSAPP_API_VERSION` | Graph version (default `v21.0`) |
| `WHATSAPP_DRY_RUN` | `true` logs instead of calling Meta (default) |

### Inbound contract

**Verification handshake**

```
GET /api/v1/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=<WHATSAPP_VERIFY_TOKEN>&hub.challenge=123
→ 200 text/plain "123"      (token mismatch → 403; Meta retries, so log it)
```

**Event delivery**

```
POST /api/v1/whatsapp/webhook
X-Hub-Signature-256: sha256=<hex hmac of the RAW body with WHATSAPP_APP_SECRET>
{"object":"whatsapp_business_account","entry":[{"changes":[{"value":{
   "messaging_product":"whatsapp",
   "metadata":{"phone_number_id":"…"},
   "contacts":[{"profile":{"name":"Amina"},"wa_id":"2348030000011"}],
   "messages":[{"from":"2348030000011","id":"wamid.…","timestamp":"…",
                "type":"text","text":{"body":"I have 200 crates of tomatoes"}}]
}}]}]}
```

Handling (`verify_signature()` → `normalise_phone()`/`wa_id()`):

1. Verify the HMAC over the **raw body bytes** — never a re-serialised object.
2. Dedupe on the provider message id → `messages.external_message_id` is unique,
   so a Meta retry cannot create a second message or a second AI run.
3. Resolve or create the user/conversation
   (`conversations` unique on `(channel, external_thread_id)`).
4. Persist the inbound `messages` row, detect intent, dispatch an AI task.
5. Reply via `send_text`/`send_template`; record the delivery result.
6. Escalate to a human (`POST /conversations/{id}/handover`) when confidence is
   low or the user asks for a person.

`verify_signature()` returns a structured verdict rather than raising:

| Case | `verified` | `method` |
|---|---|---|
| Valid prefix + matching digest | `true` | `hmac_sha256` |
| Missing header | `false` | `missing_signature` |
| Not `sha256=<hex>` | `false` | `malformed_signature` |
| Digest mismatch | `false` | `signature_mismatch` |
| **No `WHATSAPP_APP_SECRET` configured** | `true` | `skipped_no_app_secret` (labelled — dry-run only!) |

### Outbound contract

```
POST https://graph.facebook.com/{WHATSAPP_API_VERSION}/{WHATSAPP_PHONE_NUMBER_ID}/messages
Authorization: Bearer <WHATSAPP_TOKEN>
{"messaging_product":"whatsapp","recipient_type":"individual","to":"2348030000011",
 "type":"text","text":{"preview_url":false,"body":"…"}}
→ 200 {"messages":[{"id":"wamid.…"}]}
```

Also supported: `send_template(phone, name, language_code="en", components=…)`
for business-initiated messages outside the 24-hour window, `mark_read(id)`,
`fetch_media_info(media_id)` and `download_media(media_id)` for voice notes.

Every send returns
`{channel, provider:"cloud_api", status: sent|failed|simulated, simulated, detail, provider_message_id?, http_status?}`.
**No function raises on a provider outage** — the caller records the failure and
the notification row keeps `status="failed"` + `error`.

### Verification method

```bash
# handshake
curl -s "http://localhost:8000/api/v1/whatsapp/webhook?hub.mode=subscribe&hub.verify_token=agroconnect-verify&hub.challenge=42"

# inject an inbound message without Meta credentials (dry-run)
curl -s -X POST http://localhost:8000/api/v1/whatsapp/simulate \
  -H 'Content-Type: application/json' \
  -d '{"from":"+2348030000111","body":"I have 50 crates of tomatoes in Asa","channel":"whatsapp"}'
```

For a live check: point the Meta app's callback at
`https://<host>/api/v1/whatsapp/webhook`, subscribe to `messages`, and confirm
the message appears in `GET /api/v1/conversations`.

### Dry-run / fallback

`is_configured()` = token **and** phone number id present; `mode()` is `live`
only when both exist **and** `WHATSAPP_DRY_RUN=false`. In dry-run, `_post()`
logs the payload and returns `status="simulated"`. The simulator endpoint
(`POST /whatsapp/simulate`) is the credential-free way to exercise the same
pipeline.

---

## 2. Payments — Paystack / Flutterwave / demo

`backend/app/integrations/payments.py` defines one interface implemented by
three adapters:

```python
initialize(reference, amount, currency, email, callback_url, metadata) -> dict
verify(reference, payment=None)                                            -> dict
verify_webhook(raw_body, headers)                -> (payload, signature_valid)
```

| Adapter | `initialize` | `verify` | Webhook check |
|---|---|---|---|
| **demo** | deterministic sandbox URL `{FRONTEND_BASE_URL}/payments/demo/{reference}`, `provider_reference="demo-{ref}"`, `simulated=True` | reads the local payment row (`pending`/`paid`/`failed`) | `x-demo-signature` = HMAC-SHA256 with the documented `DEMO_WEBHOOK_SECRET` |
| **paystack** | `POST https://api.paystack.co/transaction/initialize` (amount in **kobo**) | `GET /transaction/verify/{reference}` | `x-paystack-signature` = HMAC-**SHA512** of the raw body with `PAYSTACK_WEBHOOK_SECRET` (falls back to `PAYSTACK_SECRET_KEY`) |
| **flutterwave** | `POST https://api.flutterwave.com/v3/payments` (`tx_ref`, `amount`, `currency`, `redirect_url`, `customer.email`) | `GET /transactions/verify_by_reference?tx_ref=` | `verif-hash` header compared with `FLUTTERWAVE_WEBHOOK_HASH` |

### Env

`PAYMENT_PROVIDER` (`demo|paystack|flutterwave`), `PAYSTACK_SECRET_KEY`,
`PAYSTACK_PUBLIC_KEY`, `PAYSTACK_WEBHOOK_SECRET`, `FLUTTERWAVE_SECRET_KEY`,
`FLUTTERWAVE_WEBHOOK_HASH`, `PAYMENT_CALLBACK_URL`.

### Server-side verification rules

* A checkout redirect never marks a payment paid.
* `POST /payments/verify` re-fetches the transaction from the provider.
* `POST /payments/webhook/{provider}` verifies the signature, inserts
  `payment_events(event_id unique)` first (idempotency), then updates
  `payments`/`orders` in one transaction and writes an audit row.
* Amounts are compared against the stored `payments.amount` before marking paid.

### Provider switching

1. Set `PAYMENT_PROVIDER` and the provider's keys in `.env`.
2. Register the webhook URL: `https://<host>/api/v1/payments/webhook/paystack`
   (or `/flutterwave`).
3. `GET /api/v1/meta` should now report `payments: "paystack"|"flutterwave"`.
4. Keep `PAYMENT_PROVIDER=demo` for demos; the demo endpoint
   `POST /payments/demo/{reference}/pay` replays a **signed** event through the
   same verification path.

Missing keys → `ValidationFailed(code="provider_not_configured")` with
`details.missing`, so an operator sees the misconfiguration instead of a fake
success.

---

## 3. Maps and distance

**Current behaviour (implemented):** `MAPS_PROVIDER=internal`. Distance is
haversine × **1.28** (documented road-vs-crow-flies factor) in
`app/services/geo.py`; place lookups use 36 state centroids and 16 Kwara LGAs.
Every response states its basis (`"road estimate (haversine x 1.28)"`).

| Variable | Status |
|---|---|
| `MAPS_PROVIDER` (`internal|google|osm`) | `internal` is the only implemented mode |
| `GOOGLE_MAPS_API_KEY` | **configured, not yet consumed by the routing code** |
| `OSM_ROUTE_URL` | **configured, not yet consumed** |
| `DEFAULT_FUEL_PRICE_NGN`, `LOGISTICS_COST_PER_KM_PER_TONNE`, `LOGISTICS_BASE_FEE` | Used by the logistics cost model (base ₦7,500 + ₦42/km/tonne; road factor 1.28 and 45-minute loading also live in `platform_config["logistics"]`) |

**Planned:** a routing adapter selected by `MAPS_PROVIDER` (Google Directions /
OSRM) that returns the same `{distance_km, basis, provenance}` shape, with
`internal` remaining the fallback. Never claim live traffic with
`MAPS_PROVIDER=internal`.

---

## 4. SMS — Termii / Twilio

`backend/app/services/messaging.py:send_sms()`.

| Variable | Purpose |
|---|---|
| `SMS_PROVIDER` | `console` (default) `| termii | twilio` |
| `TERMII_API_KEY` | Termii API key |
| `TERMII_SENDER_ID` | Sender id (default `AGROCONN`) |
| `TWILIO_*` | **No Twilio variables exist in `config.py` yet** — `twilio` is an accepted value but the adapter is not implemented (see limitations) |

**Termii request** (implemented):

```
POST https://api.ng.termii.com/api/sms/send
{"to":"+2348030000011","from":"AGROCONN","sms":"…","type":"plain","channel":"generic","api_key":"<TERMII_API_KEY>"}
```

Result: `{channel:"sms", provider:"termii", status:"sent"|"failed", detail}`.

**Fallback:** with `SMS_PROVIDER=console` (or a missing key) the message is
logged and returns `provider:"console", status:"simulated"` — the notification
row records it as sent-but-simulated, so nobody believes an SMS was delivered.

**Verify:** trigger a notification (`POST /notifications/test`) and check the
`notifications` row's `payload.delivery`.

---

## 5. Email — SMTP

`send_email()` uses `smtplib` with `starttls()` on `SMTP_PORT` (587) and logs in
when `SMTP_USER` is set.

| Variable | Purpose |
|---|---|
| `EMAIL_PROVIDER` | `console` (default) `| smtp` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | SMTP connection and envelope sender |

**Fallback:** `EMAIL_PROVIDER=console` → the message is logged, result
`status="simulated"`, `provider="console"`. No exception on SMTP failure; the
error is recorded on the notification row.

---

## 6. Push — Firebase Cloud Messaging

`send_push()` posts to the **legacy** endpoint:

```
POST https://fcm.googleapis.com/fcm/send
Authorization: key=<FCM_SERVER_KEY>
{"to":"<device token>","notification":{"title":"…","body":"…"},"data":{…}}
```

| Variable | Purpose |
|---|---|
| `FCM_SERVER_KEY` | Server key for the legacy HTTP API |
| `FCM_PROJECT_ID` | Recorded in config; **not yet used** (needed for the v1 API) |

Device tokens are read from `users.preferences.fcm_token`. Unconfigured →
`status="simulated", provider="console"`.

**Note:** Google has deprecated the legacy FCM HTTP API in favour of the HTTP v1
API (service-account OAuth2). Moving to v1 is on the roadmap; until then a live
key still works for many projects, and `FCM_PROJECT_ID` is already carried in
configuration.

---

## 7. Object storage — S3-compatible

`backend/app/services/storage.py`.

| Variable | Purpose |
|---|---|
| `STORAGE_BACKEND` | `local` (default) `| s3` |
| `UPLOAD_DIR` | Local root (default `backend/uploads`, `/app/uploads` in Docker) |
| `MAX_UPLOAD_BYTES` | Size cap (default 5 MiB) |
| `S3_BUCKET`, `S3_REGION` | Target bucket and region |
| `S3_ENDPOINT_URL` | S3-compatible endpoint (MinIO, R2, Spaces) |
| `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | Credentials (omit to use an instance role) |
| `S3_PUBLIC_BASE_URL` | Public URL prefix; defaults to `https://<bucket>.s3.amazonaws.com` |

**Write path:** validate MIME (`image/jpeg|png|webp`), non-empty, ≤ 5 MiB →
`boto3.put_object(Bucket, Key="<subdir>/<uuid12>-<sha256[:16]><ext>", Body, ContentType)`
→ `{url, size_bytes, content_type, storage:"s3"}`.

**Fallback:** if the S3 call raises, the file is written locally and the
response says `storage:"local"` (a warning is logged). Uploads are never lost.

**Verify:**

```bash
curl -s -X POST http://localhost:8000/api/v1/uploads/image \
  -H "Authorization: Bearer $TOKEN" -F "file=@produce.jpg"
# → {"url":"/uploads/listings/…jpg" ,"storage":"local","size_bytes":…}
curl -sI http://localhost:8000/uploads/listings/<file>.jpg   # 200, image/*
```

---

## 8. Market data provider

`MARKET_DATA_PROVIDER` is `seed` (default) or `remote`, with
`MARKET_DATA_URL` and `MARKET_DATA_MAX_AGE_HOURS` (72). **Today prices come only
from `market_price_observations` rows** (seeded or staff-recorded via
`POST /market/prices`); the `remote` fetch is deferred. Freshness is computed at
read time and returned as `stale` with the `observed_at` that was used.

---

## 9. LLM and vision providers

| Variable | Values | Used by |
|---|---|---|
| `LLM_PROVIDER` | `heuristic` (default) `| openai | anthropic | openai_compatible` | Agents, intent detection, WhatsApp replies |
| `LLM_API_KEY`, `LLM_MODEL`, `LLM_BASE_URL`, `LLM_TEMPERATURE`, `LLM_TIMEOUT_SECONDS`, `LLM_MAX_TOKENS` | — | Provider client |
| `VISION_PROVIDER` | `heuristic` (default) `| openai` | Quality assessment |
| `VISION_MODEL` | — | Vision model name |

`LLM_API_KEY` is also the switch for speech: `app/integrations/voice.py` uses
OpenAI Whisper for transcription and TTS **only** when a key is present and
`LLM_PROVIDER ≠ heuristic`; otherwise it returns
`{ok: false, provider: "none", simulated: true, detail: "no speech provider
configured…"}` and the voice flow falls back to text.

`runtime_mode["llm"]` is `live` only when provider ≠ `heuristic` **and** a key
exists.

---

## 10. Redis and Celery

| Variable | Effect when set | Effect when empty |
|---|---|---|
| `REDIS_URL` | Shared rate-limit counters / cache (planned wiring) | In-process sliding window |
| `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | `runtime_mode.queue = "celery"`; worker service can run | `queue = "in_process"`, jobs run inline |
| `JOBS_EAGER` | `true` (default) runs jobs inline even if a broker exists | — |

Both are pinned dependencies (`redis==5.2.1`, `celery==5.4.0`) and both compose
services exist; the module that host jobs (`app/jobs.py` with a `celery_app`) is
the remaining wiring step (see [DEPLOYMENT.md](DEPLOYMENT.md#22-worker)).

---

## 11. Summary table

| Integration | Configured by | Live check | Fallback label |
|---|---|---|---|
| WhatsApp Cloud API | `WHATSAPP_TOKEN` + `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_DRY_RUN=false` | `POST /whatsapp/simulate`, then the real webhook | `simulated`, `dry_run` |
| Paystack | `PAYMENT_PROVIDER=paystack` + keys | `POST /payments/initiate` returns a Paystack URL | `provider_not_configured` error |
| Flutterwave | `PAYMENT_PROVIDER=flutterwave` + keys | same | `provider_not_configured` error |
| Demo payments | `PAYMENT_PROVIDER=demo` | `POST /payments/demo/{ref}/pay` | `sandbox_demo`, `simulated: true` |
| Maps | `MAPS_PROVIDER` | — (internal only today) | `internal`, basis stated |
| SMS | `SMS_PROVIDER=termii` + key | `POST /notifications/test` | `provider:"console"`, `simulated` |
| Email | `EMAIL_PROVIDER=smtp` + host | `POST /notifications/test` | `provider:"console"`, `simulated` |
| Push | `FCM_SERVER_KEY` + stored device token | `POST /notifications/test` | `provider:"console"`, `simulated` |
| S3 | `STORAGE_BACKEND=s3` + bucket | `POST /uploads/image` | local disk, `storage:"local"` |
| LLM | `LLM_PROVIDER` ≠ heuristic + `LLM_API_KEY` | `GET /ai/health` | `deterministic_fallback` |
| Vision | `VISION_PROVIDER=openai` + key | `POST /quality/assess` → `method` | `method:"visual_estimate"` |
| Redis/Celery | `REDIS_URL`, `CELERY_*` | `GET /api/v1/meta` → `queue` | `in_process` |

---

## 12. Known integration gaps

1. **Twilio** is an accepted `SMS_PROVIDER` value but no adapter or credentials
   exist yet — it silently falls through to the console adapter.
2. **Maps providers** (`google`, `osm`) are validated in settings and unused by
   the routing code; `internal` is the only real mode.
3. **`MARKET_DATA_PROVIDER=remote`** is not implemented; prices come from the
   database only.
4. **FCM uses the legacy HTTP API**; `FCM_PROJECT_ID` is unused until the v1
   migration.
5. **`SENTRY_DSN`** is configured but not wired to an SDK.
6. **WhatsApp signature is skipped (and labelled) when `WHATSAPP_APP_SECRET` is
   empty** — fine for dry-run, unacceptable in production.
