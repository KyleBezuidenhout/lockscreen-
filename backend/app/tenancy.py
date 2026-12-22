"""Single tenant: exactly one organization and one store, created on startup. No auth."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Organization, PassTemplate, Store


def seed(db: Session) -> None:
    s = get_settings()
    store = db.execute(select(Store).order_by(Store.id)).scalars().first()
    if store is None:
        org = Organization(name=s.org_name)
        db.add(org)
        db.flush()
        store = Store(organization_id=org.id, name=s.store_name, domain=s.store_domain)
        db.add(store)
        db.flush()
    if db.execute(select(PassTemplate).where(PassTemplate.store_id == store.id)).scalar_one_or_none() is None:
        db.add(PassTemplate(store_id=store.id, brand_name=s.store_name, program_name=f"{s.store_name} Rewards",
                            description=f"{s.store_name} loyalty card"))
    db.commit()


def get_store(db: Session) -> Store:
    return db.execute(select(Store).order_by(Store.id)).scalars().one()


def get_template(db: Session) -> PassTemplate:
    store = get_store(db)
    return db.execute(select(PassTemplate).where(PassTemplate.store_id == store.id)).scalar_one()
