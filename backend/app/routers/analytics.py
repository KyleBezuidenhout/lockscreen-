"""The Analytics page: one client's pass and delivery numbers over a date range."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..auth import ready_workspace
from ..db import get_db
from ..models import Store
from ..services import analytics

router = APIRouter(prefix="/api/analytics", tags=["analytics"], dependencies=[Depends(ready_workspace)])


@router.get("")
def overview(preset: str = Query("monthly"), start: str | None = None, end: str | None = None, tz: str = Query("UTC", max_length=64),
             store: Store = Depends(ready_workspace), db: Session = Depends(get_db)):
    try:
        where = analytics.zone(tz)
        s, e = analytics.resolve_range(preset, start, end, where)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    return {"preset": preset, **analytics.summary(db, store.id, s, e, where)}
