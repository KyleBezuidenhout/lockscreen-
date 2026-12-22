"""Clients. Each one is a Store with exactly one PassTemplate and its own Google class."""
import secrets

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Organization, PassTemplate, Store, utcnow
from .services.customers import new_join_code


def create_client(db: Session, name: str, *, domain: str = "", google_class_suffix: str | None = None) -> Store:
    org = Organization(name=name)
    db.add(org)
    db.flush()
    store = Store(organization_id=org.id, name=name, domain=domain, join_code=new_join_code(name))
    db.add(store)
    db.flush()
    db.add(PassTemplate(store_id=store.id, brand_name=name, program_name=f"{name} Rewards"[:100],
                        description=f"{name} pass", background_color="#1f2a44", foreground_color="#ffffff",
                        label_color="#c9d2e8", balance_label="Points", tier_label="Level",
                        google_class_suffix=google_class_suffix or f"c{store.id}_{secrets.token_hex(4)}"))
    db.flush()
    return store


def seed(db: Session) -> None:
    """Superwave's own workspace is the first store and keeps the original Google class."""
    s = get_settings()
    store = db.execute(select(Store).order_by(Store.id)).scalars().first()
    if store is None:
        store = create_client(db, s.store_name, domain=s.store_domain, google_class_suffix=s.google_class_suffix)
        get_template(db, store.id).published_at = utcnow()
    if store.onboarded_at is None:
        store.onboarded_at = utcnow()
    for s_ in db.scalars(select(Store).where(Store.join_code.is_(None))):
        s_.join_code = new_join_code(get_template(db, s_.id).brand_name)
    t = get_template(db, store.id)
    if t.google_class_suffix is None:
        t.google_class_suffix = s.google_class_suffix
        # Google used to title-case labels. They now appear exactly as typed.
        t.balance_label, t.tier_label = t.balance_label.title(), t.tier_label.title()
    db.commit()


def get_template(db: Session, store_id: int) -> PassTemplate:
    return db.execute(select(PassTemplate).where(PassTemplate.store_id == store_id)).scalar_one()
