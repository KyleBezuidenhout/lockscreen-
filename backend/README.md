# Wallet slice: internal test backend

A thin vertical slice used to prove one thing: we can put a **real** Apple Wallet and Google Wallet
loyalty pass on a physical phone, show a points balance on it, and push an update that changes that
balance on the device. Invite-only accounts, one Google class per client. **Not production yet.**

Out of scope by design: auth, billing, Shopify OAuth/webhooks, Klaviyo, automation, analytics,
R2 (assets are on local disk), Redis/durable workers.

## How it fits together

```
React app (5173) ──► admin API  127.0.0.1:8000   login required
                     public app 127.0.0.1:8001   ◄── HTTPS tunnel ◄── phones
                         │                          (install page, .pkpass, Apple web
                         ▼                           service, Google logo)
                    Postgres (55441)
   Google Wallet API ◄── object upserts / addMessage
   APNs (api.push.apple.com) ◄── empty push using the pass certificate
```

`python run.py` starts both apps in one process, so they share the in-process push queue (one worker
thread). **Point the tunnel only at port 8001.** Nothing on 8001 can change loyalty data.

| Piece | Where |
|---|---|
| Models: member, test order, ledger, pass template, wallet pass, Apple device + registration, push job, delivery event | `app/models.py` |
| Append-only, idempotent ledger | `app/services/ledger.py` |
| The one shared pass definition (feeds both renderers) | `app/services/pass_view.py` |
| Google Wallet class/object/save link/notify | `app/services/google_wallet.py` |
| Signed `.pkpass` | `app/services/apple_pass.py` |
| APNs | `app/services/apns.py` |
| Sync + "what did the platform confirm" logic | `app/services/wallet.py` |
| Push job (in-process queue) | `app/services/push.py` |
| Apple web service (`/apple/v1/...`) | `app/routers/apple_ws.py` |
| Google save/delete callbacks (`/google/v1/callback/<token>`) | `app/routers/google_ws.py` |
| ECv2 callback signature verification | `app/services/google_callback.py` |
| "Stop updates" link: suppression state + the rule that honours it | `app/services/consent.py` |
| Admin API (`/api/...`) | `app/routers/admin.py` |

### Rules the code enforces

- **Secrets come from env vars only.** Cert/key/service-account files are referenced by path.
  `.env`, `secrets/`, `*.p12`, `*.pem`, `*.p8`, `*.key`, `*.cer` and service-account JSON are gitignored.
- **Earning is idempotent.** Each ledger row has a unique `(store, idempotency_key)`. A test order uses
  `order:<order id>`. The member row is locked for the write, and the cached balance is updated in the
  same transaction. Replaying an order awards 0 points. Reusing an order id with a different total is
  rejected (409). A push refuses to run for a member whose cached balance doesn't equal the ledger sum.
- **No claimed delivery without platform confirmation.** Every platform call writes a `delivery_events`
  row with outcome `confirmed` / `failed` / `skipped` / `info` and the platform's own response:
  - Google: `confirmed` = Wallet API returned 2xx. Whether the pass is on a phone comes from the
    object's `hasUsers` field ("Check Google install").
  - Apple: `confirmed` APNs push = APNs **accepted** it (HTTP 200). The on-device update is confirmed
    only when the device calls back and downloads the new pass (`device_fetched_pass`), which also sets
    "last fetched by a device with balance N".
- Apple device-library IDs are stored only as an HMAC. Push tokens are Fernet-encrypted at rest.
  Per-pass `authenticationToken`s are derived with HMAC from `APP_SECRET_KEY` and never stored.

## Environment variables

Copy `.env.example` to `backend/.env` (gitignored, `chmod 600`).

| Variable | Required for | Notes |
|---|---|---|
| `DATABASE_URL` | all | default `postgresql+psycopg://wallet:wallet@127.0.0.1:55441/wallet` |
| `APP_SECRET_KEY` | all | 32+ random chars. Changing it breaks auth for already-installed Apple passes |
| `PUBLIC_BASE_URL` | phones | HTTPS tunnel URL pointing at port 8001, no trailing slash |
| `GOOGLE_ISSUER_ID` | Google | from the Google Pay & Wallet Console |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | Google | absolute path to the service-account JSON key (keep it outside the repo) |
| `GOOGLE_CLASS_SUFFIX` | Google | default `loyalty_v1`. Class id = `<issuer>.<suffix>` |
| `GOOGLE_PROGRAM_LOGO_URL` | optional | public logo URL. Default `PUBLIC_BASE_URL/brand/google-logo.png` |
| `GOOGLE_CALLBACKS_ENABLED` | optional | default `true`. Writes `callbackOptions.url` to the class so Google reports saves and deletes |
| `GOOGLE_CALLBACK_REQUIRE_SIGNATURE` | optional | default `false`. See "Knowing when someone opts out" below |
| `GOOGLE_CALLBACK_RECIPIENT_ID` | optional | defaults to `GOOGLE_ISSUER_ID` |
| `APPLE_PASS_TYPE_ID` | Apple | e.g. `pass.com.yourco.loyalty` |
| `APPLE_TEAM_ID` | Apple | 10-character team id |
| `APPLE_PASS_P12_PATH` + `APPLE_PASS_P12_PASSWORD` | Apple | Pass Type ID cert + key exported from Keychain, **or**… |
| `APPLE_PASS_CERT_PATH` + `APPLE_PASS_KEY_PATH` (+ `APPLE_PASS_KEY_PASSWORD`) | Apple | …the same as PEM files |
| `APPLE_WWDR_CERT_PATH` | Apple | Apple WWDR intermediate **G4** (PEM or DER) |

## Knowing when someone opts out

A wallet pass never expires. Once installed it stays, and so does the push channel, until the holder
removes it — there is no re-opt-in clock like the ones carriers apply to SMS. So the slice tracks
removal on both platforms and gives the holder a lighter way out than deleting the pass.

**Apple** reports removal itself: iOS calls `DELETE /apple/v1/devices/.../registrations/...`, which
drops the registration (`device_unregistered`). APNs `410 Unregistered` is the backstop — a dead
token is deleted on the next push, so the device list cannot drift upward.

**Google** reports nothing unless asked. `callbackOptions.url` on the class makes Google POST a
`save` or `del` event to `PUBLIC_BASE_URL/google/v1/callback/<token>`; `del` sets `google_removed_at`
and clears `google_has_users` (`object_removed`). The URL is written to the class automatically on
the next sync whenever it changes, and needs `PUBLIC_BASE_URL` to be HTTPS. Without it the only
signal is `hasUsers`, which is only read when we next sync the object.

Two independent controls guard the endpoint:

1. the token in the path, derived from `APP_SECRET_KEY` and only ever given to Google. Always
   enforced; an unknown token is a plain 404.
2. the ECv2 signature on the body. Google's own sample uses Tink, which is Java-only, so the ECDSA
   checks are reimplemented in `google_callback.py`. **That code has not been checked against live
   Google traffic**, so `GOOGLE_CALLBACK_REQUIRE_SIGNATURE` defaults to `false`: every callback is
   verified and the result is written to the delivery event either way, but an unverified one is
   still applied. Once a real callback appears in the events as `verified`, set it to `true`.

Duplicate deliveries are deduped on `nonce`, and messages past `expTimeMillis` are dropped.

**The "stop updates" link** is on both passes (Apple back field, Google `linksModuleData`) and points
at `PUBLIC_BASE_URL/stop/<serial>/<token>`. The page only opts out on POST, so a link preview or
scanner cannot do it by fetching the URL. Suppressed means no APNs push and no Google
`TEXT_AND_NOTIFY`; the object is still updated silently and the pass still shows current data when
opened, so it never goes stale. It is reversible from the same page.

Neither platform requires any of this — TCPA and CAN-SPAM do not reach a wallet push, and the
binding rules are Apple's and Google's contracts, not statute. It exists so the only opt-out is not
"delete the pass", and so the installed base stays honest on both sides.

**APNs auth:** Wallet pass updates use certificate-based APNs with the **same Pass Type ID
certificate** that signs the passes, topic = `APPLE_PASS_TYPE_ID`, and always the production gateway.
No separate APNs key or `.p8` is needed or used.

### Getting the credentials

**Google (do this first):**
1. Google Pay & Wallet Console → create or open an issuer account → copy the **Issuer ID**.
2. Google Cloud: enable the **Google Wallet API**, create a service account, and download a JSON key.
3. In the Wallet Console → Users, invite the service-account email with access to the issuer.
4. A new issuer is in **demo mode**: only test accounts you add in the console can save passes. Add the
   Google account that's signed in on the test Android phone.

**Apple:**
1. developer.apple.com → Identifiers → **Pass Type IDs** → register one (e.g. `pass.com.yourco.loyalty`).
2. Create its certificate (CSR from Keychain Access), install it, then export cert + private key as `.p12`.
3. Download the **Apple WWDR G4** intermediate from apple.com/certificateauthority.

## Run it

Set `ADMIN_EMAIL` in `.env`, then create the admin password with `.venv/bin/python -m app.admin_link`. Clients join only through invites sent from that account.

```bash
cd backend
./scripts/db.sh                                   # or: docker compose up -d
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                              # then fill it in
.venv/bin/python run.py                           # admin :8000, public :8001
```

In another terminal, open a tunnel to the **public** port only:

```bash
cloudflared tunnel --url http://127.0.0.1:8001
```

Put the printed `https://….trycloudflare.com` URL in `PUBLIC_BASE_URL` and restart `run.py`.
Quick tunnels get a new URL every run. An installed Apple pass has its `webServiceURL` baked in, so if
the URL changes, re-install the pass. A named Cloudflare tunnel keeps the URL stable.

Frontend:

```bash
cd app && npm install && npm run dev               # http://localhost:5173, uses VITE_API_URL or http://127.0.0.1:8000
```

The **Wallet pass** and **Members** pages are wired to the backend. Other pages are still demo data.

> colima note: if `127.0.0.1:55441` refuses connections even though the container is up, colima's port
> forwarder is stuck. Restart colima, or forward the port yourself:
> `ssh -F ~/.colima/_lima/colima/ssh.config -N -L 127.0.0.1:55441:127.0.0.1:55441 lima-colima`

### Tests

```bash
docker exec wallet-slice-pg psql -U wallet -c "create database wallet_test"   # once
.venv/bin/python -m pytest -q
```

158 tests, against real Postgres, including:
- the ledger, including 8 concurrent replays of one order (exactly one award)
- `.pkpass` structure, plus the PKCS#7 signature checked with `openssl smime -verify` against a test CA
- the full Apple web-service flow: register (2 devices), updated serials, push, fetch, 304, unregister
- APNs rejection and dead tokens
- that push tokens and device IDs aren't stored in clear text
- Google class/object/save-link JWT, TEXT_AND_NOTIFY, quota-exceeded and API-error handling

Google, Apple and APNs network calls are faked in the tests. **Real delivery is only proven by the
manual device test below.**

## Manual end-to-end test (physical devices)

Done = every step below checked on a real Android **and** a real iPhone. Google first. Don't start the
Apple cert work until step G passes.

**Setup**
1. Run the backend, tunnel and frontend as above. Check **Wallet pass** → Platform readiness: Google
   configured, public URL set (https).
2. Set brand name, program, colors and logo on **Wallet pass**, then **Save template**.
3. **Members** → Create test customer → Enroll.

**G: Google, on Android**
1. Click the member → scan the install QR with the Android phone → **Add to Google Wallet** → Save.
   (The phone's Google account must be a test user while the issuer is in demo mode.)
2. Back in the UI: **Check Google install** → Pass status shows `saved on a device: true`.
3. Add a test order, e.g. id `SHOP-1001`, total `25.00` → balance +25.
4. **Push update to this member** → Wallet activity shows `patch_loyaltyObject confirmed` and
   `add_message_notify confirmed`. The phone gets a Google Wallet notification and shows 25 points.
5. Add the **same** order `SHOP-1001` again → "already recorded: 0 points awarded". Ledger still has
   one row, the badge still says "ledger reconciles". Push again → no new notification (balance didn't change).
   Notifications are capped at 3 per pass per 24h. A 4th shows `failed … quota exceeded`, and the
   message is added without a notification.

**A: Apple, on iPhone**
1. Fill the Apple env vars and restart. Readiness shows Apple configured.
2. Scan the QR with the iPhone camera → **Add to Apple Wallet** → Add.
3. Wallet activity shows `device_registered confirmed`, and Pass status shows `1 registered device(s)`.
   (If it never registers: `PUBLIC_BASE_URL` must be HTTPS and reachable. `device_log` events show
   errors the iPhone reported.)
4. Add a new test order (e.g. `SHOP-1002`, `40.00`) → **Push update to this member**.
5. Wallet activity shows `apns_push confirmed` (APNs accepted), then `device_fetched_pass confirmed`
   with the new balance. The iPhone shows a lock-screen "Your balance is now N points" and the
   updated card.
6. Replay `SHOP-1002` → 0 points. Push → the device fetches but the balance is unchanged and there's
   no change message.

**Both:** with the member selected in the list (checkbox), **Push to N selected** with a message
updates both phones in one job.

**C: callbacks and opt-out**
1. On Android, open the saved pass → **Stop update notifications** → confirm. Wallet activity shows
   `updates_suppressed`.
2. Add an order and push. The object balance still updates, but there is no notification and the
   events show `add_message skipped` / `apns_push skipped`.
3. Turn notifications back on from the same link; push again → notifications resume.
4. Delete the pass from Google Wallet. Within a few seconds Wallet activity shows `object_removed`.
   **Check the detail line:** if it says `verified`, set `GOOGLE_CALLBACK_REQUIRE_SIGNATURE=true` and
   restart. If it says `UNVERIFIED`, the reason is in the same line — fix that before turning the
   flag on, or callbacks will be rejected.
5. Delete the pass from Apple Wallet → `device_unregistered`, and Pass status drops to 0 devices.

## Known limits (fine for this slice)

- Tables come from `create_all` on startup, plus the `ADD COLUMN IF NOT EXISTS` list in
  `app/main.py` for columns added later. There is no Alembic; drop the DB to reset.
- The push queue is in-process. A job interrupted by a restart stays `running`; push again.
- The Google class is created as `UNDER_REVIEW`. Demo-mode issuers can only issue to test accounts.
- `GET /join/<serial>` is public, and the 128-bit serial is the only secret. Fine for internal testing only.
- Google callbacks are best-effort: a `del` can be missed or arrive late, so `google_has_users` from
  a sync is still the slower source of truth behind it.
