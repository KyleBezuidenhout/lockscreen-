"""Two ASGI apps from one codebase:

  admin_app  -> 127.0.0.1:8000  React UI + internal API (no auth: local only, never tunnel it)
  public_app -> 127.0.0.1:8001  what phones reach through the HTTPS tunnel: Apple web service,
                                install page, pass downloads, Google logo
"""
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from sqlalchemy import text

from . import models  # noqa: F401 - register tables
from .config import get_settings
from .db import Base, SessionLocal, engine
from .routers import admin, apple_ws, google_ws, public
from .tenancy import seed

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


# create_all never alters an existing table, and this slice has no Alembic. Columns added after
# a database already exists go here; each statement must be safe to run on every startup.
MIGRATIONS = (
    "ALTER TABLE members ADD COLUMN IF NOT EXISTS updates_suppressed_at TIMESTAMPTZ",
    "ALTER TABLE wallet_passes ADD COLUMN IF NOT EXISTS google_removed_at TIMESTAMPTZ",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS google_callback_synced_url VARCHAR(500)",
    "ALTER TABLE members ADD COLUMN IF NOT EXISTS pass_relevant_date TIMESTAMPTZ",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS pass_locations JSON DEFAULT \'[]\'",
    "ALTER TABLE pass_templates ADD COLUMN IF NOT EXISTS pass_max_distance INTEGER",
)


def init_db() -> None:
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        for statement in MIGRATIONS:
            conn.execute(text(statement))
    with SessionLocal() as db:
        seed(db)


def create_admin_app() -> FastAPI:
    app = FastAPI(title="Wallet slice admin (internal)", on_startup=[init_db])
    app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origin_list, allow_methods=["*"],
                       allow_headers=["*"])
    app.include_router(admin.router)
    app.include_router(public.router)  # handy for local testing
    app.include_router(apple_ws.router)
    app.include_router(google_ws.router)
    return app


def create_public_app() -> FastAPI:
    app = FastAPI(title="Wallet slice public", on_startup=[init_db], docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.include_router(public.router)
    app.include_router(apple_ws.router)
    app.include_router(google_ws.router)
    return app


admin_app = create_admin_app()
public_app = create_public_app()
