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


def front_fields(view: PassView) -> list[str]:
    """What shows on the card face, in order. app/src/PassPreview.tsx mirrors this: change both."""
    fields = ["object.loyaltyPoints.balance"] if view.show_balance else []
    ids = [i for i, on in (("tier", view.show_tier), ("member_name", view.member_name),
                           ("member_since", view.member_since)) if on]
    ids += [f"custom_{i}" for i in range(len(view.custom_fields))]
    return (fields + [f"object.textModulesData['{i}']" for i in ids])[:6]


def card_rows(fields: list[str]) -> list[dict]:
    """Google recommends at most two rows, and a row holds one to three items."""
    size = 3 if len(fields) > 4 or len(fields) == 3 else 2
    keys = {1: ("item",), 2: ("startItem", "endItem"), 3: ("startItem", "middleItem", "endItem")}
    kinds = {1: "oneItem", 2: "twoItems", 3: "threeItems"}
    rows = [fields[i:i + size] for i in range(0, len(fields), size)]
    return [{kinds[len(r)]: {k: {"firstValue": {"fields": [{"fieldPath": p}]}}
                             for k, p in zip(keys[len(r)], r)}} for r in rows]


class GoogleWalletClient:
    def __init__(self, settings: Settings | None = None, session: Any = None):
        self.s = settings or get_settings()
        if not self.s.google_configured:
            raise GoogleNotConfigured("GOOGLE_ISSUER_ID and GOOGLE_SERVICE_ACCOUNT_FILE are required")
        with open(self.s.google_service_account_file) as f:
            self._sa = json.load(f)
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
    def class_payload(self, view: PassView, logo_url: str, callback_url: str | None = None,
                      hero_url: str | None = None) -> dict:
        payload = {
            "id": self.class_id_for(view.google_class_suffix),
            "issuerName": view.brand_name,
            "programName": view.program_name,
            "programLogo": {"sourceUri": {"uri": logo_url}, "contentDescription": _localized(view.brand_name)},
            "hexBackgroundColor": view.background_color,
            "reviewStatus": "UNDER_REVIEW",
            "multipleDevicesAndHoldersAllowedStatus": "ONE_USER_ALL_DEVICES",
            # Explicit nulls so removing the banner or website in the studio clears it at Google.
            "heroImage": {"sourceUri": {"uri": hero_url}, "contentDescription": _localized(view.description)}
            if hero_url else None,
            "homepageUri": {"uri": view.website, "description": "Website"} if view.website else None,
        }
        rows = card_rows(front_fields(view))
        payload["classTemplateInfo"] = {"cardTemplateOverride": {"cardRowTemplateInfos": rows}} if rows else None
        if callback_url:
            # Google calls this on every save and delete of an object in this class. Without it the
            # only removal signal is `hasUsers`, which we would see late and only when we next sync.
            payload["callbackOptions"] = {"url": callback_url}
        return payload

    def object_payload(self, view: PassView) -> dict:
        modules = []
        if view.show_tier:
            modules.append({"id": "tier", "header": view.tier_label, "body": view.tier})
        if view.member_name:
            modules.append({"id": "member_name", "header": "Name", "body": view.member_name})
        if view.member_since:
            modules.append({"id": "member_since", "header": "Member since", "body": view.member_since})
        modules += [{"id": f"custom_{i}", "header": f["label"], "body": f["value"]}
                    for i, f in enumerate(view.custom_fields)]
        payload = {
            "id": self.object_id(view.serial_number),
            "classId": self.class_id_for(view.google_class_suffix),
            "state": "ACTIVE",
            "accountId": view.serial_number[:16],
            "accountName": view.member_name or "Member",
            "loyaltyPoints": {"label": view.balance_label, "balance": {"int": view.balance}},
            "barcode": {"type": "QR_CODE", "value": view.barcode_value, "alternateText": view.serial_number[:8]},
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

    def upsert_class(self, view: PassView, logo_url: str, callback_url: str | None = None,
                     hero_url: str | None = None) -> GoogleResult:
        return self._upsert("loyaltyClass", self.class_id_for(view.google_class_suffix),
                            self.class_payload(view, logo_url, callback_url, hero_url))

    def upsert_object(self, view: PassView) -> GoogleResult:
        return self._upsert("loyaltyObject", self.object_id(view.serial_number), self.object_payload(view))

    def get_object(self, serial_number: str) -> GoogleResult:
        return self._call("get_loyaltyObject", "GET", f"{API}/loyaltyObject/{self.object_id(serial_number)}")

    def add_message(self, serial_number: str, header: str, body: str, notify: bool = True) -> GoogleResult:
        msg = {"header": header[:100], "body": body[:500], "id": f"m{int(time.time() * 1000)}",
               "messageType": "TEXT_AND_NOTIFY" if notify else "TEXT"}
        return self._call("add_message" + ("_notify" if notify else ""), "POST",
                          f"{API}/loyaltyObject/{self.object_id(serial_number)}/addMessage", {"message": msg})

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
