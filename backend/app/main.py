"""Two ASGI apps from one codebase:

  admin_app  -> 127.0.0.1:8000  React UI API (login required, invite only)
  public_app -> 127.0.0.1:8001  what phones reach through the HTTPS tunnel: Apple web service,
                                install page, pass downloads, Google logo, and connected AI agents
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from sqlalchemy import text

from . import models  # noqa: F401 - register tables
from .agents.server import Agents, attach
from .config import get_settings
from .db import Base, SessionLocal, engine
from .routers import (accounts, admin, agents, analytics, apple_ws, automations, customers, google_ws, hooks, public,
                      studio, updates, wallet_ws)
from .tenancy import seed

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


# create_all never alters an existing table, and this slice has no Alembic. Columns added after
# a database already exists go here; each statement must be safe to run on every startup.
MIGRATIONS = (
    "ALTER TABLE members ALTER COLUMN email DROP NOT NULL",
    "ALTER TABLE members ADD COLUMN IF NOT EXISTS updates_suppressed_at TIMESTAMPTZ",
    "ALTER TABLE wallet_passes ADD COLUMN IF NOT EXISTS google_removed_at TIMESTAMPTZ",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS google_callback_synced_url VARCHAR(500)",
    "ALTER TABLE members ADD COLUMN IF NOT EXISTS pass_relevant_date TIMESTAMPTZ",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS pass_locations JSON DEFAULT \'[]\'",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS pass_max_distance INTEGER",
    "ALTER TABLE stores ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'active'",
    "ALTER TABLE stores ADD COLUMN IF NOT EXISTS website VARCHAR(300) NOT NULL DEFAULT ''",
    "ALTER TABLE stores ADD COLUMN IF NOT EXISTS support_email VARCHAR(320) NOT NULL DEFAULT ''",
    "ALTER TABLE stores ADD COLUMN IF NOT EXISTS about VARCHAR(600) NOT NULL DEFAULT ''",
    "ALTER TABLE stores ADD COLUMN IF NOT EXISTS consent_confirmed_at TIMESTAMPTZ",
    "ALTER TABLE stores ADD COLUMN IF NOT EXISTS onboarded_at TIMESTAMPTZ",
    "ALTER TABLE stores ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now()",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS hero_asset VARCHAR(200)",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS show_balance BOOLEAN NOT NULL DEFAULT true",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS show_tier BOOLEAN NOT NULL DEFAULT true",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS custom_fields JSON NOT NULL DEFAULT '[]'",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS draft JSON",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS layout JSON",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS google_class_suffix VARCHAR(80) UNIQUE",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS google_error TEXT",
    "UPDATE pass_templates SET published_at = updated_at WHERE published_at IS NULL "
    "AND google_class_synced_version IS NOT NULL",
    "ALTER TABLE wallet_passes ADD COLUMN IF NOT EXISTS design_version INTEGER",
    # Passes confirmed since the last publish are on it. Older ones stay unknown until they next update.
    "UPDATE wallet_passes w SET design_version = t.version FROM members m, pass_templates t "
    "WHERE w.design_version IS NULL AND w.platform = 'google' AND m.id = w.member_id AND t.store_id = m.store_id "
    "AND t.google_class_synced_version = t.version AND w.confirmed_at >= t.published_at",
    "ALTER TABLE push_jobs ADD COLUMN IF NOT EXISTS title VARCHAR(60)",
    "ALTER TABLE push_jobs ADD COLUMN IF NOT EXISTS link JSON",
    "ALTER TABLE push_jobs ADD COLUMN IF NOT EXISTS key VARCHAR(64)",
    "ALTER TABLE push_jobs ADD COLUMN IF NOT EXISTS store_id INTEGER REFERENCES stores(id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_push_job_key ON push_jobs (store_id, key)",
    "ALTER TABLE push_jobs ADD COLUMN IF NOT EXISTS silent BOOLEAN NOT NULL DEFAULT false",
    "ALTER TABLE delivery_events ADD COLUMN IF NOT EXISTS store_id INTEGER REFERENCES stores(id)",
    "UPDATE delivery_events e SET store_id = m.store_id FROM members m "
    "WHERE e.store_id IS NULL AND e.member_id = m.id",
    "UPDATE push_jobs j SET store_id = e.store_id FROM delivery_events e "
    "WHERE j.store_id IS NULL AND e.job_id = j.id AND e.store_id IS NOT NULL",
    "ALTER TABLE stores ADD COLUMN IF NOT EXISTS join_code VARCHAR(60) UNIQUE",
    "ALTER TABLE stores ADD COLUMN IF NOT EXISTS join_open BOOLEAN NOT NULL DEFAULT false",
    "ALTER TABLE members ADD COLUMN IF NOT EXISTS source VARCHAR(10) NOT NULL DEFAULT 'manual'",
    "ALTER TABLE members ADD COLUMN IF NOT EXISTS consented_at TIMESTAMPTZ",
    "ALTER TABLE wallet_passes ADD COLUMN IF NOT EXISTS apple_devices INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE wallet_passes ADD COLUMN IF NOT EXISTS google_saves INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE wallet_passes ADD COLUMN IF NOT EXISTS last_note TEXT",
    "ALTER TABLE wallet_passes ADD COLUMN IF NOT EXISTS quiet_note TEXT",
    "ALTER TABLE stores ADD COLUMN IF NOT EXISTS notify_cap INTEGER NOT NULL DEFAULT 3",
    "ALTER TABLE members ADD COLUMN IF NOT EXISTS crm_has_pass BOOLEAN",
)


def init_db() -> None:
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for statement in MIGRATIONS:
            conn.execute(text(statement))
    with SessionLocal() as db:
        seed(db)


def create_admin_app() -> FastAPI:
    s = get_settings()
    docs = {"docs_url": None, "redoc_url": None, "openapi_url": None} if s.hosted else {}
    app = FastAPI(title="Wallet platform", on_startup=[init_db], **docs)
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origin_list, allow_methods=["*"],
                       allow_headers=["*"], allow_credentials=True)
    app.include_router(accounts.router)
    app.include_router(studio.router)
    app.include_router(customers.router)  # before admin: /members/links.csv vs /members/{id}
    app.include_router(updates.router)
    app.include_router(automations.router)
    app.include_router(analytics.router)
    app.include_router(agents.router)
    app.include_router(admin.router)
    app.include_router(public.router)  # handy for local testing
    app.include_router(apple_ws.router)
    app.include_router(google_ws.router)
    app.include_router(wallet_ws.router)
    app.include_router(hooks.router)  # also here so inbound webhooks work in local dev

    @app.middleware("http")
    async def harden(request, call_next):
        r = await call_next(request)
        r.headers["X-Frame-Options"] = "DENY"
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if s.hosted:
            r.headers["Strict-Transport-Security"] = "max-age=31536000"
        return r

    if s.web_dir:
        app.mount("/", StaticFiles(directory=s.web_dir, html=True))  # last, so every route above wins
    return app


def create_public_app() -> FastAPI:
    served = Agents()

    @asynccontextmanager
    async def lifespan(_app):
        init_db()
        async with served.running():
            yield

    app = FastAPI(title="Wallet slice public", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.include_router(public.router)
    app.include_router(apple_ws.router)
    app.include_router(google_ws.router)
    app.include_router(wallet_ws.router)
    app.include_router(hooks.router)
    attach(app, served)
    return app


admin_app = create_admin_app()
public_app = create_public_app()
