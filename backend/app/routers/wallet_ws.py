"""Install and removal events from the wallet service. They only tell us to look: the counts are
read back from the service, so late, repeated or out of order events cannot leave a wrong answer."""
import json

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request

from ..config import get_settings
from ..services import walletwallet

router = APIRouter(prefix="/wallet/v1", tags=["wallet-events"])


@router.post("/events")
async def wallet_event(request: Request, later: BackgroundTasks):
    raw = await request.body()
    if not walletwallet.on() or not walletwallet.signed_by_them(
            get_settings().walletwallet_webhook_secret, request.headers, raw):
        raise HTTPException(404, "Not found")
    try:
        body = json.loads(raw)
        kind, serial = body["type"], str(body["data"]["serialNumber"])
    except (ValueError, KeyError, TypeError):
        raise HTTPException(400, "Unreadable event") from None
    if kind in ("pass.installed", "pass.removed"):
        later.add_task(walletwallet.refresh_serial, serial)
    return {"ok": True}
