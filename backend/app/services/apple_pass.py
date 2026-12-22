"""Apple Wallet: signed .pkpass generation (storeCard).

Signing material is loaded from paths in env vars at call time and never copied into the repo.
"""
import hashlib
import io
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.serialization import pkcs7, pkcs12

from ..config import Settings, get_settings
from ..security import apple_auth_token
from . import assets
from .pass_view import PassView


class AppleNotConfigured(RuntimeError):
    pass


@dataclass
class SigningMaterial:
    cert: x509.Certificate
    key: object
    wwdr: x509.Certificate


def _load_cert(path: str) -> x509.Certificate:
    data = Path(path).read_bytes()
    try:
        return x509.load_pem_x509_certificate(data)
    except ValueError:
        return x509.load_der_x509_certificate(data)


def load_signing_material(s: Settings | None = None) -> SigningMaterial:
    s = s or get_settings()
    if not s.apple_configured:
        raise AppleNotConfigured("APPLE_PASS_TYPE_ID, APPLE_TEAM_ID, APPLE_WWDR_CERT_PATH and a pass certificate "
                                 "(APPLE_PASS_P12_PATH or APPLE_PASS_CERT_PATH + APPLE_PASS_KEY_PATH) are required")
    if s.apple_pass_p12_path:
        key, cert, _ = pkcs12.load_key_and_certificates(Path(s.apple_pass_p12_path).read_bytes(),
                                                        (s.apple_pass_p12_password or "").encode() or None)
    else:
        cert = _load_cert(s.apple_pass_cert_path)
        key = serialization.load_pem_private_key(Path(s.apple_pass_key_path).read_bytes(),
                                                 (s.apple_pass_key_password or "").encode() or None)
    return SigningMaterial(cert=cert, key=key, wwdr=_load_cert(s.apple_wwdr_cert_path))


def _rgb(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    return f"rgb({int(h[0:2], 16)}, {int(h[2:4], 16)}, {int(h[4:6], 16)})"


def web_service_url(s: Settings) -> str | None:
    base = s.public_base_url.rstrip("/")
    return f"{base}/apple" if base.startswith("https://") else None


def pass_json(view: PassView, s: Settings) -> dict:
    secondary = []
    if view.member_name:
        secondary.append({"key": "member", "label": "MEMBER", "value": view.member_name})
    secondary.append({"key": "tier", "label": view.tier_label.upper(), "value": view.tier,
                      "changeMessage": "You're now %@"})
    auxiliary = [{"key": "since", "label": "MEMBER SINCE", "value": view.member_since}] if view.member_since else []
    back = [{"key": "program", "label": "Program", "value": view.program_name}]
    if view.stop_url:
        # Apple renders a link in attributedValue; `value` is the plain-text fallback.
        back.append({"key": "notifications", "label": "Notifications",
                     "value": f"To stop update notifications for this pass, open {view.stop_url}",
                     "attributedValue": f'<a href="{view.stop_url}">Stop update notifications</a>'})
    if view.message:
        # changeMessage makes iOS show the new text on the lock screen when the pass updates.
        back.insert(0, {"key": "news", "label": "Latest", "value": view.message, "changeMessage": "%@"})
    body = {
        "formatVersion": 1,
        "passTypeIdentifier": s.apple_pass_type_id,
        "serialNumber": view.serial_number,
        "teamIdentifier": s.apple_team_id,
        "organizationName": view.brand_name,
        "description": view.description,
        "logoText": view.brand_name,
        "backgroundColor": _rgb(view.background_color),
        "foregroundColor": _rgb(view.foreground_color),
        "labelColor": _rgb(view.label_color),
        "authenticationToken": apple_auth_token(view.serial_number),
        "storeCard": {
            "primaryFields": [{"key": "balance", "label": view.balance_label.upper(), "value": view.balance,
                               "changeMessage": "Your balance is now %@ points"}],
            "secondaryFields": secondary,
            "auxiliaryFields": auxiliary,
            "backFields": back,
        },
        "barcodes": [{"format": "PKBarcodeFormatQR", "message": view.barcode_value,
                      "messageEncoding": "iso-8859-1", "altText": view.serial_number[:8]}],
    }
    # Passive lock-screen surfacing: iOS shows the pass by itself near relevantDate or a location.
    # No APNs push is sent for either, so neither spends the notification budget.
    if view.relevant_date:
        body["relevantDate"] = view.relevant_date
    if view.locations:
        body["locations"] = [
            {k: v for k, v in (("latitude", float(loc["latitude"])), ("longitude", float(loc["longitude"])),
                               ("relevantText", loc.get("relevantText")))
             if v is not None}
            for loc in view.locations
        ]
        if view.max_distance:
            body["maxDistance"] = int(view.max_distance)
    url = web_service_url(s)
    if url:
        body["webServiceURL"] = url
    return body


def images(view: PassView) -> dict[str, bytes]:
    common = dict(logo_asset=view.logo_asset, icon_asset=view.icon_asset, brand=view.brand_name,
                  bg=view.background_color, fg=view.foreground_color)
    out = {}
    for suffix, scale in (("", 1), ("@2x", 2), ("@3x", 3)):
        out[f"icon{suffix}.png"] = assets.render("icon", size=(29 * scale, 29 * scale), **common)
        out[f"logo{suffix}.png"] = assets.render("logo", size=(160 * scale, 50 * scale), **common)
    return out


def sign_manifest(manifest: bytes, m: SigningMaterial) -> bytes:
    return (pkcs7.PKCS7SignatureBuilder()
            .set_data(manifest)
            .add_signer(m.cert, m.key, hashes.SHA256())
            .add_certificate(m.wwdr)
            .sign(serialization.Encoding.DER, [pkcs7.PKCS7Options.DetachedSignature, pkcs7.PKCS7Options.Binary]))


def build_pkpass(view: PassView, s: Settings | None = None, material: SigningMaterial | None = None) -> bytes:
    s = s or get_settings()
    material = material or load_signing_material(s)
    files: dict[str, bytes] = {"pass.json": json.dumps(pass_json(view, s), ensure_ascii=False).encode()}
    files.update(images(view))
    manifest = json.dumps({name: hashlib.sha1(data).hexdigest() for name, data in files.items()}).encode()
    files["manifest.json"] = manifest
    files["signature"] = sign_manifest(manifest, material)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()
