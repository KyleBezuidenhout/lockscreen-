# Latch retention workspace

## Branches

- `main`: full project workspace, including app source and saved reference material.
- `app-prototype`: application-root branch for running the interactive dashboard locally.

## Run the app

From the `app` directory on `main`, or the repository root on `app-prototype`:

```bash
npm install
npm run dev
```

Create a production build with `npm run build`.

## Status

This is an interactive front-end prototype with fictional demo data. Production authentication, databases, real wallet delivery, store integrations, billing and live messaging are not implemented. No real notifications are sent.

## Wallet slice (internal testing)

`backend/` holds a single-tenant FastAPI + Postgres backend that issues real Apple and Google Wallet
loyalty passes and pushes balance updates to them. The **Wallet pass** and **Members** pages in `app/`
are wired to it. Setup, env vars and the manual device test are in [backend/README.md](backend/README.md).
