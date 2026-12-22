"""Google Wallet: loyalty class + per-member loyalty object, save link, updates, notifications.

Delivery honesty: a call counts as confirmed only on a 2xx from the Google Wallet API. Quota and
API errors come back as failed GoogleResults. Whether the pass is actually saved on a phone is
read from the object's `hasUsers` field, never assumed.
"""
import json
import time
from dataclasses import dataclass, field
from typing import Any

import jwt

from ..config import Settings, get_settings
from . import images
from .design import Block, ImageBlock, Layout, fill, link_uri, shown
from .pass_view import PassView

API = "https://walletobjects.googleapis.com/walletobjects/v1"
SCOPE = "https://www.googleapis.com/auth/wallet_object.issuer"


class GoogleNotConfigured(RuntimeError):
    pass


@dataclass
class GoogleResult:
    ok: bool
    status: int
    action: str
    data: dict = field(default_factory=dict)
    error: str = ""

    @property
    def quota_exceeded(self) -> bool:
        return self.status == 429 or "quota" in self.error.lower()


def _error_text(resp) -> str:
    try:
        body = resp.json()
        err = body.get("error", {})
        reasons = ",".join(e.get("reason", "") for e in err.get("errors", []) if isinstance(e, dict))
        return f"{err.get('status', '')} {err.get('message', '')} {reasons}".strip() or resp.text[:500]
    except Exception:  # noqa: BLE001
        return resp.text[:500]


def _localized(value: str) -> dict:
    return {"defaultValue": {"language": "en-US", "value": value}}


def _path(block: Block, text_only: bool = False) -> str:
    if block.type == "points":
        return "object.loyaltyPoints.balance"
    return f"object.textModulesData['{block.id}']" + (".body" if text_only else "")


def _selector(path: str) -> dict:
    return {"fields": [{"fieldPath": path}]}


def card_rows(rows: list[list[str]]) -> list[dict]:
    """A row holds one to three items, and Google shows at most three rows."""
    keys = {1: ("item",), 2: ("startItem", "endItem"), 3: ("startItem", "middleItem", "endItem")}
    kinds = {1: "oneItem", 2: "twoItems", 3: "threeItems"}
    return [{kinds[len(r)]: {k: {"firstValue": _selector(p)} for k, p in zip(keys[len(r)], r)}} for r in rows]


def _image(image: ImageBlock, width: int, fallback: str) -> dict:
    return {"sourceUri": {"uri": images.block_url(image, width)}, "contentDescription": _localized(image.alt or fallback)}


def template_info(layout: Layout) -> dict | None:
    out: dict = {}
    if layout.rows:
        out["cardTemplateOverride"] = {
            "cardRowTemplateInfos": card_rows([[_path(b) for b in row] for row in layout.rows])}
    beside = [(slot, b) for slot, b in zip(("firstTopDetail", "secondTopDetail"), layout.above)]
    beside += [("firstBottomDetail", b) for b in layout.below]
    if beside and layout.code.type != "NONE":
        out["cardBarcodeSectionDetails"] = {slot: {"fieldSelector": _selector(
            f"class.imageModulesData['{b.id}'].mainImage" if b.type == "image" else _path(b, text_only=True))}
            for slot, b in beside}
    # The details page keeps Google's own order: replacing it could hide the messages we send.
    return out or None


def missing_from(sent, held, path: str = "") -> list[str]:
    """What Google does not hold as we sent it. Google adds fields of its own, so extras are fine."""
    if sent is None:
        return [path] if held else []
    if isinstance(sent, dict):
        held = held if isinstance(held, dict) else {}
        return [m for k, v in sent.items() for m in missing_from(v, held.get(k), f"{path}.{k}".strip("."))]
    if isinstance(sent, list):
        if not isinstance(held, list) or len(held) != len(sent):
            return [path] if sent or held else []
        return [m for i, (a, b) in enumerate(zip(sent, held)) for m in missing_from(a, b, f"{path}[{i}]")]
    # Google may answer ONE_USER_ALL_DEVICES as oneUserAllDevices: the same setting, its older spelling.
    if isinstance(sent, str) and isinstance(held, str) and "_" in sent and sent.isupper():
        sent, held = sent.replace("_", "").lower(), held.replace("_", "").lower()
    return [] if sent == held else [path]


class GoogleWalletClient:
    def __init__(self, settings: Settings | None = None, session: Any = None):
        self.s = settings or get_settings()
        if not self.s.google_configured:
            raise GoogleNotConfigured("GOOGLE_ISSUER_ID and GOOGLE_SERVICE_ACCOUNT_FILE are required")
        self._sa = self.s.google_service_account()
        if session is None:
            from google.auth.transport.requests import AuthorizedSession
            from google.oauth2 import service_account
            creds = service_account.Credentials.from_service_account_info(self._sa, scopes=[SCOPE])
            session = AuthorizedSession(creds)
        self.http = session

    # ids
    @property
    def class_id(self) -> str:
        """Superwave's own class. Clients each have theirs: see class_id_for."""
        return f"{self.s.google_issuer_id}.{self.s.google_class_suffix}"

    def class_id_for(self, suffix: str | None) -> str:
        return f"{self.s.google_issuer_id}.{suffix}" if suffix else self.class_id

    def object_id(self, serial_number: str) -> str:
        return f"{self.s.google_issuer_id}.{serial_number}"

    # payloads (pure functions of the shared PassView)
    def class_payload(self, view: PassView, logo_url: str, callback_url: str | None = None) -> dict:
        lay = view.layout
        # The details page shows the first image here, so its own image goes before the ones by the code.
        pictures = [(i, images.DETAILS_WIDTH) for i in lay.images[:1]]
        pictures += [(b, images.STRIP_WIDTH) for b in lay.items() if b.type == "image" and lay.code.type != "NONE"]
        payload = {
            "id": self.class_id_for(view.google_class_suffix),
            "issuerName": view.brand_name,
            "programName": view.program_name,
            "programLogo": {"sourceUri": {"uri": logo_url}, "contentDescription": _localized(view.brand_name)},
            "hexBackgroundColor": view.background_color,
            "reviewStatus": "UNDER_REVIEW",
            "multipleDevicesAndHoldersAllowedStatus": "ONE_USER_ALL_DEVICES",
            # Explicit nulls so anything removed in the studio is cleared at Google too.
            "wideProgramLogo": {"sourceUri": {"uri": images.wide_logo_url(lay.wide_logo)},
                                "contentDescription": _localized(view.brand_name)}
            if lay.logo_style == "wide" else None,
            "heroImage": _image(lay.banner, images.BANNER_WIDTH, view.description) if lay.banner else None,
            "imageModulesData": [{"id": i.id, "mainImage": _image(i, w, view.brand_name)} for i, w in pictures] or None,
            "homepageUri": {"uri": view.website, "description": "Website"}
            if view.website and lay.show_website else None,
            "linksModuleData": {"uris": [{"id": k.id, "uri": link_uri(k), "description": k.label} for k in lay.links]}
            if lay.links else None,
            "appLinkData": {"displayText": _localized(lay.button.label), "webAppLinkInfo": {"appTarget": {
                "targetUri": {"uri": link_uri(lay.button), "description": lay.button.label}}}}
            if lay.button else None,
            "classTemplateInfo": template_info(lay),
        }
        if callback_url:
            # Google calls this on every save and delete of an object in this class. Without it the
            # only removal signal is `hasUsers`, which we would see late and only when we next sync.
            payload["callbackOptions"] = {"url": callback_url}
        return payload

    def object_payload(self, view: PassView) -> dict:
        lay = view.layout
        modules = []
        for b in lay.text_blocks():
            if b.type == "points" and b not in lay.text:
                continue  # shown from loyaltyPoints, which also lets Google announce changes
            label, value = shown(b, view, view.facts)
            modules.append({"id": b.id, "header": label, "body": value})
        code = lay.code
        payload = {
            "id": self.object_id(view.serial_number),
            "classId": self.class_id_for(view.google_class_suffix),
            "state": "ACTIVE",
            "accountId": view.serial_number[:16],
            "accountName": view.facts.get("name", "Member"),
            "loyaltyPoints": {"label": view.balance_label, "balance": {"int": view.balance}}
            if lay.uses("points") else None,
            "barcode": {"type": code.type, "value": fill(code.content, view.facts).strip() or view.barcode_value,
                        "alternateText": fill(code.caption, view.facts)} if code.type != "NONE" else None,
            "imageModulesData": [{"id": i.id, "mainImage": _image(i, images.DETAILS_WIDTH, view.brand_name)}
                                 for i in lay.images[1:]] or None,
            "textModulesData": modules,
        }
        if view.stop_url:
            # The AUP requires links to relate to the pass; an opt-out for this pass's own
            # notifications does.
            payload["linksModuleData"] = {"uris": [{"id": "stop_updates", "uri": view.stop_url,
                                                    "description": "Stop update notifications"}]}
        return payload

    # HTTP
    def _call(self, action: str, method: str, url: str, body: dict | None = None) -> GoogleResult:
        try:
            resp = self.http.request(method, url, json=body, timeout=20)
        except Exception as exc:  # noqa: BLE001 - network errors are failures, never deliveries
            return GoogleResult(False, 0, action, error=f"network error: {exc}")
        if 200 <= resp.status_code < 300:
            return GoogleResult(True, resp.status_code, action, data=resp.json() if resp.content else {})
        return GoogleResult(False, resp.status_code, action, error=_error_text(resp))

    def _upsert(self, kind: str, rid: str, payload: dict) -> GoogleResult:
        got = self._call(f"get_{kind}", "GET", f"{API}/{kind}/{rid}")
        if got.ok:
            return self._call(f"patch_{kind}", "PATCH", f"{API}/{kind}/{rid}", payload)
        if got.status == 404:
            res = self._call(f"insert_{kind}", "POST", f"{API}/{kind}", payload)
            if res.status == 409:  # created concurrently
                return self._call(f"patch_{kind}", "PATCH", f"{API}/{kind}/{rid}", payload)
            return res
        return got

    def upsert_class(self, view: PassView, logo_url: str, callback_url: str | None = None) -> GoogleResult:
        return self._upsert("loyaltyClass", self.class_id_for(view.google_class_suffix),
                            self.class_payload(view, logo_url, callback_url))

    def upsert_object(self, view: PassView) -> GoogleResult:
        return self._upsert("loyaltyObject", self.object_id(view.serial_number), self.object_payload(view))

    def get_class(self, suffix: str | None) -> GoogleResult:
        return self._call("get_loyaltyClass", "GET", f"{API}/loyaltyClass/{self.class_id_for(suffix)}")

    def get_object(self, serial_number: str) -> GoogleResult:
        return self._call("get_loyaltyObject", "GET", f"{API}/loyaltyObject/{self.object_id(serial_number)}")

    def add_message(self, serial_number: str, header: str, body: str, notify: bool = True) -> GoogleResult:
        msg = {"header": header[:100], "body": body[:1500], "id": f"m{int(time.time() * 1000)}",
               "messageType": "TEXT_AND_NOTIFY" if notify else "TEXT"}
        return self._call("add_message" + ("_notify" if notify else ""), "POST",
                          f"{API}/loyaltyObject/{self.object_id(serial_number)}/addMessage", {"message": msg})

    def keep_messages(self, serial_number: str, messages: list[dict]) -> GoogleResult:
        """Drop the oldest. The ones kept go back as plain text, so none of them can notify again."""
        kept = [{k: v for k, v in m.items() if k != "kind"} | {"messageType": "TEXT"} for m in messages]
        return self._call("trim_messages", "PATCH", f"{API}/loyaltyObject/{self.object_id(serial_number)}", {"messages": kept})

    def save_url(self, serial_number: str, origins: list[str] | None = None) -> str:
        """Save link for an object that already exists (call upsert_object first)."""
        claims = {
            "iss": self._sa["client_email"],
            "aud": "google",
            "typ": "savetowallet",
            "iat": int(time.time()),
            "origins": origins or [],
            "payload": {"loyaltyObjects": [{"id": self.object_id(serial_number)}]},
        }
        token = jwt.encode(claims, self._sa["private_key"], algorithm="RS256")
        return f"https://pay.google.com/gp/v/save/{token}"
