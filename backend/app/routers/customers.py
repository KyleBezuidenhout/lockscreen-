"""Bulk ways in: CSV import, the client's public join page, and an export of everyone's pass link."""
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..auth import ready_workspace
from ..config import get_settings
from ..db import get_db
from ..models import Store
from ..services import customers
from ..services.wallet import saved_member_ids
from ..tenancy import get_template

router = APIRouter(prefix="/api", tags=["customers"], dependencies=[Depends(ready_workspace)])


def _base() -> str:
    base = get_settings().public_https_base
    if base is None:
        raise HTTPException(503, "Phones cannot reach the platform yet: PUBLIC_BASE_URL is not set")
    return base


@router.post("/members/import")
def import_members(file: UploadFile = File(...), confirm: bool = Form(False), consent: bool = Form(False),
                   store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    """Without `confirm` this only reports what would happen."""
    try:
        parsed = customers.parse_csv(file.file.read(customers.MAX_CSV_BYTES + 1))
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    already = customers.existing_emails(db, store.id, [r["email"] for r in parsed.rows])
    fresh = [r for r in parsed.rows if r["email"] not in already]
    added = 0
    if confirm:
        if not consent:
            raise HTTPException(422, "Confirm that these customers agreed to get a pass and updates")
        added = customers.add_imported(db, store.id, fresh)
    return {"added": added, "new": len(fresh), "already": len(already), "repeated": parsed.repeated,
            "invalid": len(parsed.problems), "problems": parsed.problems[:20],
            "ignored_columns": parsed.ignored_columns[:20],
            "sample": [{k: r[k] for k in ("email", "first_name", "last_name")} for r in fresh[:3]]}


# Declared before /members/{member_id} in the admin router, which would otherwise claim this path.
@router.get("/members/links.csv")
def member_links(store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    return Response(customers.links_csv(db, store, _base(), saved_member_ids(db, store.id)), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="pass-links.csv"', "Cache-Control": "no-store"})


# ---------------------------------------------------------------- join page
class JoinPageIn(BaseModel):
    open: bool


def _join_page(db: Session, store: Store) -> dict:
    base = get_settings().public_https_base
    return {"open": store.join_open, "published": get_template(db, store.id).published_at is not None,
            "url": f"{base}/c/{store.join_code}" if base else None}


@router.get("/join-page")
def get_join_page(store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    return _join_page(db, store)


@router.put("/join-page")
def set_join_page(body: JoinPageIn, store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    if body.open and get_template(db, store.id).published_at is None:
        raise HTTPException(409, "Publish your design first")
    store.join_open = body.open
    db.commit()
    return _join_page(db, store)


@router.get("/join-page/qr.svg")
def join_page_qr(store: Store = Depends(ready_workspace)):
    return Response(customers.qr(f"{_base()}/c/{store.join_code}"), media_type="image/svg+xml")


@router.get("/join-page/qr.png")
def join_page_qr_png(store: Store = Depends(ready_workspace)):
    """Large enough to print."""
    return Response(customers.qr(f"{_base()}/c/{store.join_code}", "png"), media_type="image/png",
                    headers={"Content-Disposition": f'attachment; filename="{store.join_code}.png"'})
