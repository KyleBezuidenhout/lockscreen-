# Wallet pass platform

**Agent taking over: this README is your handoff and your checklist.** Read it all, then work through the [checklist](#checklist) from the top. Tick each box (`- [x]`) in the same commit that completes it, and add a line to the [progress log](#progress-log). The first unticked box is always what to do next.

## What we are building

A website where a business (a "client") signs up, enters its business and brand details, and automatically gets its own branded wallet pass program. It can then issue passes to its own customers and push updates to their lock screens.

Superwave owns the platform accounts and every client sits underneath them. Clients never open a Google or Apple developer console, supply an API key, or wait for an approval.

First use case: application and deal-status updates. A customer adds a pass at the end of an application. When the status changes in the client's CRM, the pass updates and the phone shows a notification. Loyalty points, which the prototype uses today, stay as a second pass type.

## How client accounts work

| Level | Google | Apple |
|---|---|---|
| Superwave, once | One issuer account | One Developer Program team |
| Each client | One **class** | One **Pass Type ID** and certificate |
| Each end customer | One **object** | One signed `.pkpass` |

Never create a Google issuer per client. Each new issuer needs its own approval, which breaks instant signup.

**Apple is on hold** until the developer account exists. Build its side now behind the same interface, switched off. Adding credentials later must switch it on without a rewrite.

## Current state (2026-12-22)

Working:
- Google Wallet: create a class, issue a pass, build a save link, update and notify. Google's live API shows the existing class as `approved`.
- Device-aware install page and QR code, opt-out links, delivery history, points ledger.
- Invite-only client accounts, separate data and Google class per client, admin page, business setup and design studio.
- CSV import and a public join page per client (`/c/<code>`), off until the client turns it on.
- 182 backend tests pass (platform calls are faked) and the front end builds.

Not done or not proven:
- No pass has been confirmed on a physical phone.
- Publishing a second client's class has only been tested against a fake Google.
- The web app runs on localhost, so invited clients cannot open it until it is hosted over HTTPS.
- Google callback signature checks have not seen live traffic.
- Apple signing, push and provisioning code exists but has never run against Apple.
- `research/` is third-party reference material. Do not ship its code or styling.

## Architecture

```
React app (app/, port 5173)
   |
   v
Admin API  127.0.0.1:8000   /api/*   login required
Public API 127.0.0.1:8001   install pages, platform callbacks <- HTTPS tunnel <- phones
   |
   +-- PostgreSQL 16
   +-- Google Wallet API
   +-- Apple push and App Store Connect (off for now)
```

| Area | Where |
|---|---|
| Login, invites, access rules | `backend/app/auth.py`, `backend/app/routers/accounts.py`, `backend/app/admin_link.py` |
| Clients | `backend/app/tenancy.py` |
| CSV import, join page, pass link export | `backend/app/services/customers.py`, `backend/app/routers/customers.py`, `backend/app/routers/public.py`, `app/src/pages/AddMany.tsx` |
| Business setup and design studio | `backend/app/routers/studio.py`, `app/src/pages/Studio.tsx`, `app/src/PassPreview.tsx` |
| Data model | `backend/app/models.py` |
| Shared pass definition for both platforms | `backend/app/services/pass_view.py` |
| Google classes, objects, notifications | `backend/app/services/google_wallet.py` |
| Sync and delivery recording | `backend/app/services/wallet.py` |
| Push queue (in-process, not durable) | `backend/app/services/push.py` |
| Apple passes, push, provisioning | `backend/app/services/apple_pass.py`, `apns.py`, `asc.py`, `backend/app/provision.py` |
| Install, opt-out and logo routes | `backend/app/routers/public.py` |
| Front-end API client | `app/src/api.ts` |

[backend/README.md](backend/README.md) has every environment variable, the run commands and the full phone test.

## Credentials

**Credentials are not in this repo and must never be committed.** The owner sends `wallet-handoff-PRIVATE.tar.gz` separately. It holds the backend env file, Google service account key, tunnel credential and database dump, with its own install README.

Keep `APP_SECRET_KEY` unchanged. It derives the callback URL, opt-out links and encrypted tokens.

## Checklist

### 0. Set up and prove Google works
- [ ] Clone the `wallet-slice` branch and install the private credentials with file mode 600
- [ ] Start Postgres with `backend/scripts/db.sh`, then restore the database dump **before** the first backend start
- [ ] Create a separate `wallet_test` database, then get all backend tests and the front-end build passing
- [ ] Ask the owner to stop the tunnel and backend on their Mac, **then** start the tunnel here. Running both splits traffic between two databases
- [ ] Owner saves a pass on a real Android phone, using a Google account that has no access to the issuer. This also proves publishing access is live
- [ ] Push an update and confirm the phone shows it
- [ ] Check a real Google callback is recorded as `verified`, then set `GOOGLE_CALLBACK_REQUIRE_SIGNATURE=true`

Waiting on the owner for the phone test? Continue with section 1.

### 1. Support many clients
- [ ] Add Alembic migrations before changing the schema
- [x] Replace `get_store()` and `get_template()`: admin routes use the logged-in client, public and background code uses `member.store_id`
- [x] Store a Google class id per client. Keep `loyalty_v1` for the existing one. `GoogleWalletClient.class_id` is global today
- [x] Generate class ids from an internal id, not the business name, because classes cannot be deleted
- [x] Create the class directly at onboarding and make it safe to retry. Today it only syncs when a member does
- [x] Give each client its own logo URL. `/brand/google-logo.png` serves one logo for everyone
- [x] Add an owner check to every lookup by id: members, pushes, jobs and events. `PushJob` and `DeliveryEvent` need a store column
- [ ] Put uploaded logos on backed-up storage
- [x] Test that client A cannot read, change or push to anything of client B

### 2. Prepare Apple, switched off
- [ ] Put Google and Apple behind one interface: provision, issue, update, notify, status
- [ ] Track a state per client and platform: `not_available`, `provisioning`, `active`, `failed`, `suspended`
- [x] With `ASC_*` empty, show "Apple Wallet coming soon" and keep everything else working
- [ ] Load signing and push certificates per client. They come from one global setting today
- [ ] Encrypt client keys at rest, with the encryption key in the environment
- [ ] Add a command that provisions Apple for existing clients once credentials arrive
- [ ] Schedule yearly certificate rotation
- [ ] Test both modes with Apple calls faked. `python -m app.provision new` creates a permanent identifier, so never use it as a test

### 3. Accounts and security
- [x] Invite-only accounts: the admin (`ADMIN_EMAIL`) invites an address, and only that address can join. Login, admin-issued password links, HTTP-only sessions
- [x] CSRF protection and login rate limits
- [ ] Audit log, and shared rate limits if there is ever more than one process
- [x] Separate Superwave admin role
- [ ] Several users per client, with roles
- [ ] Expose the admin API only after all of section 3 and the isolation test pass

### 4. Client signup and dashboard
- [x] Design a new UI and remove or hide the demo pages
- [x] Onboarding: business details, consent, logo, colors, live pass preview
- [x] Create the client's Google class automatically and finish with a test pass QR code
- [x] Add customers one at a time, by CSV, or through a public join page per client, and export everyone's pass link
- [ ] Email verification on the join page. Until then, an email that already has a pass is refused there
- [x] Pass designer with drafts and publish, push and delivery history
- [ ] Status updates (section 5)

### 5. Deal status and API
- [ ] Add a deal-status pass type beside loyalty
- [ ] Add API keys per client and an endpoint to create a pass and change its status
- [ ] Add signed, retry-safe CRM webhooks. Ask the owner which CRM comes first

### 6. Launch
- [ ] Verify the business domain before public issuing, to prevent brand impersonation. Keep it automatic
- [x] Consent confirmation and a Superwave pause switch
- [ ] Per-client send limits
- [ ] Durable job queue, backups with a tested restore, monitoring and alerts
- [ ] Final test: a new client goes from signup to a branded pass on a real phone with no help from Superwave

### 7. When the Apple account arrives
- [ ] Add the `ASC_*` settings and run `python -m app.provision check`
- [ ] Provision one test client and check install, update and removal on a real iPhone
- [ ] Provision existing clients and switch Apple on

## Pass design

`backend/app/services/design.py` defines the blocks and the only places they can sit, which are the places Google Wallet has: 3 front rows of 3 text blocks, 1 banner, 1 button, 2 items above the code and 1 below, 2 images, 8 texts and 10 links inside. `app/src/design.ts` mirrors it for the studio.

- `review()` lists what blocks publishing (errors) and Google's design advice (tips).
- After publishing, `google_holds()` reads the class back from Google and compares it.
- Test on my phone uses its own Google class, `<client class>-test`, so customers never see a test. Google classes cannot be deleted, so there is one per client, reused.
- Images are rendered to size at signed `/img/...` addresses that change whenever the image does.
- `backend/tests/test_design.py` checks passes against Google's own API description, saved in `tests/google_wallet_schema.json`.
- Every publish is a version in `past_designs`, and replaced drafts are kept there too. `wallet_passes.design_version` is the version Google last confirmed for each customer, which is what the Passes page counts.
- Publish asks each time: update silently, or notify everyone who has the pass (`publish_design` in `routers/studio.py`). Agents must call `prepare_publish` first: it has them explain both and agree the wording, and its confirmation fits only that choice, wording and design. Other notifications go out from the Update window; point changes are silent. Both use the same rules (`services/updates.py`). It counts `add_message_notify` events so a 4th notification in 24 hours is never requested, trims a pass to Google's 10 messages, and uses one code path for the preview and the send.
- The details page keeps Google's own order. Overriding it could hide update messages.

## Agents (MCP)

Claude, ChatGPT or any MCP client can design passes at `PUBLIC_BASE_URL/mcp` (public server, port 8001). Code: `backend/app/agents`.

- Connecting is OAuth with PKCE and automatic registration. The agent sends the person to `APP_BASE_URL/#/connect/...`, where they are signed in and approve it. `APP_BASE_URL` must open in that person's browser, so while it is localhost only this computer can approve.
- One connection covers one client. It can always read and edit drafts. Publishing, and seeing customers and sending notifications, are separate switches on the Agents page, off by default and checked on every call.
- Tools call the same functions as the studio. `send_update` needs the confirmation from `preview_update` for exactly the same update; it works once, for 15 minutes.
- Pausing a client, resetting a password or pressing Disconnect ends access at once. Tokens are stored as hashes.
- Off when `PUBLIC_BASE_URL` is not https.

## Hosting (Railway)

Project `superwave-wallet`: one `wallet` service built from `Dockerfile`, one Postgres, one volume at `/data` for uploaded images. One replica only, because the push queue and rate limits live in memory.

- Port 8000 is the studio and admin API. Port 8001 is what phones and Google reach. Give each its own domain and never point the pass domain at 8000.
- Variables: `DATABASE_URL`, `APP_SECRET_KEY` (must stay the same for ever, pass links depend on it), `GOOGLE_SERVICE_ACCOUNT_JSON`, `GOOGLE_ISSUER_ID`, `GOOGLE_CLASS_SUFFIX`, `ADMIN_EMAIL`, `PUBLIC_BASE_URL`, `APP_BASE_URL`, `PORT=8001` (health check), `TRUST_REAL_IP=true`, `STORAGE_DIR=/data`.
- Deploy committed code only: `git archive HEAD | tar -x -C <clean folder>`, then `railway up --service wallet` from that folder.
- `backend/scripts/copy_to_railway.sh` REPLACES the live data with the local copy. It was for the switch and now refuses to run without `REPLACE_LIVE_DATA=yes`.
- Backups: Railway snapshots both volumes on a schedule (Postgres daily, weekly, monthly; images daily, weekly). To test or read one, restore it into a new service, then delete that service and its volume. Tested 24 Dec 2026.
- Alerts: Railway emails project members when a deployment crashes. The `uptime-check` service runs every 5 minutes, requests every address in its `URLS` variable, and exits with an error if one fails five tries, which counts as a crash.
- LIVE since 24 Dec 2026: https://app.meetautom8.com (8000) and https://wallet.meetautom8.com (8001), both CNAME, DNS only. Local runs are for development: never start the old `wallet` tunnel, and use a separate database, because the local `.env` holds the real Google key.

## Rules

- Never report a delivery that Google or Apple did not confirm.
- Point the tunnel only at port 8001.
- Tests never touch the live database.
- Messages must relate to the pass. Google allowed 3 notifying messages per pass per 24 hours when checked on 2026-12-14. Re-check platform limits and terms in the official docs.
- Ask the owner before changing the public domain, pushing to real people, creating anything permanent at Apple, or spending money.
- Use plain hyphens in all copy, not long dashes.
- Commit in small steps on a branch.

## Progress log

| Date | What changed | Next |
|---|---|---|
| 2026-12-22 | Prototype and handoff pushed | Section 0 |
| 2026-12-22 | Invite-only accounts, client separation, admin page, setup and Google design studio | Phone test, then CSV import, join pages and deal status |
| 2026-12-22 | CSV import, join pages, pass link export, customer search | Phone test, hosting, then deal status |
| 2026-12-22 | Hosted trial copy on Railway with backups; live traffic still on the owner's Mac | Phone test, then switch the domains |
| 2026-12-23 | Block-based studio: drag and drop, sized images, links, button, saved templates, test on a phone before publishing | Try a real pass on an Android phone, then switch the domains |
| 2026-12-23 | Passes page: every version with how many people have it, reopen old passes, drafts never lost | Friend test on Android, then switch the domains |
| 2026-12-23 | Update window: progress, custom title, message, link, saved messages, preview, Google limit checks | Real notification on Nick's phone, then switch the domains |
