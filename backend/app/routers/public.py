"""Routes phones need to reach through the tunnel: install page, pass download, Google save
redirect, brand logo for Google, and the pass's own "stop updates" link.

Nothing here can change loyalty data. The stop/resume routes change only whether this member's
pass may interrupt them.
"""
import html

import segno
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import Member, PassTemplate, Store
from ..security import check_suppress_token
from ..services import assets, consent, events
from ..services.apple_pass import AppleNotConfigured, build_pkpass
from ..services.device import detect
from ..services.pass_view import build_pass_view
from ..services.wallet import ensure_pass, google_save_link
from ..tenancy import get_template

router = APIRouter(tags=["public"])


def member_by_serial(db: Session, serial: str) -> Member:
    m = db.execute(select(Member).where(Member.serial_number == serial)).scalar_one_or_none()
    if m is None:
        raise HTTPException(404, "Unknown pass")
    return m


def installable_member(db: Session, serial: str) -> Member:
    """Existing passes keep their opt-out page when a client is suspended, but nobody new can install."""
    m = member_by_serial(db, serial)
    if db.get(Store, m.store_id).status != "active":
        raise HTTPException(404, "This pass is not available")
    return m


def issue_pkpass(db: Session, member: Member, via: str) -> bytes:
    ensure_pass(db, member, "apple")
    db.commit()
    data = build_pkpass(build_pass_view(db, member.id))
    events.record(db, platform="apple", action="pkpass_issued", outcome="info", member_id=member.id,
                  detail=f"Signed .pkpass generated and served ({via}). Installation is confirmed only when "
                         "the device registers.")
    db.commit()
    return data


def _page(title: str, body: str, t, extra_css: str = "", extra_js: str = "") -> str:
    script = f"<script>{extra_js}</script>" if extra_js else ""
    return f"""<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><style>
body{{font-family:-apple-system,system-ui,sans-serif;background:{t.background_color};color:{t.foreground_color};
margin:0;padding:32px 20px;text-align:center}}h1{{font-size:22px}}p{{opacity:.8;line-height:1.5}}
.btn{{display:block;margin:14px auto;max-width:320px;padding:14px;border-radius:12px;background:#000;color:#fff;
text-decoration:none;font-weight:600;border:0;font-size:15px;width:100%;cursor:pointer}}
.off{{opacity:.5;font-size:13px}}form{{max-width:320px;margin:0 auto}}{extra_css}</style></head><body>
{body}{script}</body></html>"""


def suppress_target(db: Session, serial: str, token: str) -> Member:
    """404 on a bad token: an opt-out link must not confirm which serials exist."""
    if not check_suppress_token(serial, token):
        raise HTTPException(404, "Unknown link")
    return member_by_serial(db, serial)


@router.get("/healthz")
def healthz():
    return {"ok": True}


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots():
    """Google requires robots.txt to allow Googlebot on the callback path."""
    return "User-agent: *\nDisallow: /join/\nDisallow: /stop/\n\nUser-agent: Googlebot\nDisallow:\n"


@router.get("/stop/{serial}/{token}", response_class=HTMLResponse)
def stop_page(serial: str, token: str, db: Session = Depends(get_db)):
    """Confirmation page. The change happens on POST so a link preview or scanner cannot opt
    someone out by fetching the URL."""
    m = suppress_target(db, serial, token)
    t = get_template(db, m.store_id)
    if m.updates_suppressed:
        body = (f"<h1>Notifications are off</h1><p>This pass no longer sends you update "
                f"notifications. It still shows your current {html.escape(t.balance_label.lower())} "
                f"whenever you open it.</p>"
                f'<form method="post" action="/resume/{serial}/{token}">'
                f'<button class="btn" type="submit">Turn notifications back on</button></form>')
    else:
        body = (f"<h1>Stop notifications?</h1><p>{html.escape(t.program_name)} will stop sending "
                f"update notifications to this pass. The pass stays in your wallet and still shows "
                f"your current {html.escape(t.balance_label.lower())} whenever you open it.</p>"
                f'<form method="post" action="/stop/{serial}/{token}">'
                f'<button class="btn" type="submit">Stop notifications</button></form>')
    return _page(t.program_name, body, t)


@router.post("/stop/{serial}/{token}", response_class=HTMLResponse)
def stop_updates(serial: str, token: str, db: Session = Depends(get_db)):
    m = suppress_target(db, serial, token)
    consent.set_suppressed(db, m, True, via="pass link")
    t = get_template(db, m.store_id)
    return _page(t.program_name,
                 "<h1>Notifications stopped</h1><p>You will not get further update notifications "
                 "for this pass. You can turn them back on here at any time.</p>"
                 f'<form method="post" action="/resume/{serial}/{token}">'
                 f'<button class="btn" type="submit">Turn notifications back on</button></form>', t)


@router.post("/resume/{serial}/{token}", response_class=HTMLResponse)
def resume_updates(serial: str, token: str, db: Session = Depends(get_db)):
    m = suppress_target(db, serial, token)
    consent.set_suppressed(db, m, False, via="pass link")
    t = get_template(db, m.store_id)
    return _page(t.program_name,
                 "<h1>Notifications back on</h1><p>This pass will notify you when it updates.</p>"
                 f'<form method="post" action="/stop/{serial}/{token}">'
                 f'<button class="btn" type="submit">Stop notifications</button></form>', t)


JOIN_CSS = """
.sub{opacity:.65;font-size:13px;margin-top:18px}
.sub a{color:inherit}
.qr{background:#fff;display:inline-block;padding:12px;border-radius:14px;margin:18px auto 6px}
.qr svg{display:block;width:220px;height:220px}
.warn{max-width:340px;margin:18px auto;padding:16px;border-radius:14px;
background:rgba(0,0,0,.14);text-align:left;line-height:1.5;font-size:14px}
.warn b{display:block;margin-bottom:6px;font-size:15px}
.ghost{background:transparent;border:1px solid currentColor;color:inherit;opacity:.85}
"""

# Resolves the one case the server cannot: iPadOS sends a macOS Safari user agent, so an iPad
# lands on the desktop branch. Touch points give it away, and only then do we reload as iOS.
IPAD_JS = """
try{if(navigator.maxTouchPoints>1&&!/iPhone|iPad|iPod|Android/i.test(navigator.userAgent)
&&!location.search.includes('platform=')){location.replace(location.pathname+'?platform=ios');}}catch(e){}
"""

COPY_JS = """
var b=document.getElementById('cp');
if(b){b.addEventListener('click',function(){
var u=b.getAttribute('data-url');
function done(){b.textContent='Link copied \\u2713';}
if(navigator.clipboard&&navigator.clipboard.writeText){navigator.clipboard.writeText(u).then(done,fb);}else{fb();}
function fb(){var i=document.createElement('input');i.value=u;document.body.appendChild(i);i.select();
try{document.execCommand('copy');done();}catch(e){b.textContent=u;}i.remove();}
});}
"""


def _install_url(serial: str) -> str:
    base = (get_settings().public_base_url or "").rstrip("/")
    return f"{base}/join/{serial}" if base else f"/join/{serial}"


def _wallet_button(serial: str, wallet: str, primary: bool = True) -> str:
    """One install button. `primary` is the big one; otherwise a quiet outline."""
    href, label = {
        "apple": (f"/join/{serial}/apple.pkpass", "Add to Apple Wallet"),
        "google": (f"/join/{serial}/google", "Add to Google Wallet"),
    }[wallet]
    cls = "btn" if primary else "btn ghost"
    return f'<a class="{cls}" href="{href}">{label}</a>'


def _available(wallet: str | None) -> bool:
    s = get_settings()
    return bool(wallet) and (s.apple_configured if wallet == "apple" else s.google_configured)


@router.get("/join/{serial}", response_class=HTMLResponse)
def join_page(serial: str, request: Request, platform: str | None = Query(None),
              db: Session = Depends(get_db)):
    """The one URL every visitor gets. A QR code is only this URL encoded, so the link and the
    QR are the same entry point; what differs is what the visitor is holding when they open it.

    Apple Wallet exists only on iOS and Google Wallet has no usable iOS pass app, so the device
    decides the wallet. Detection is advisory: the other platform stays one tap away, and
    `?platform=` overrides it outright.
    """
    m = installable_member(db, serial)
    t = get_template(db, m.store_id)
    d = detect(request.headers.get("user-agent"), platform)

    head = (f"<h1>{html.escape(t.program_name)}</h1>"
            f"<p>{html.escape(m.display_name)} &middot; {m.points_balance} "
            f"{html.escape(t.balance_label.lower())}</p>")
    js = COPY_JS + (IPAD_JS if d.maybe_ipad else "")

    # 1. In-app browser (Instagram, TikTok, Facebook...). These are where paid social traffic
    #    lands, and wallet installs fail in them silently: on iOS the .pkpass does not hand off
    #    to Wallet, on Android the Google account handoff cannot complete. Say so rather than
    #    serving a button that does nothing.
    if d.webview and _available(d.wallet):
        url = _install_url(serial)
        body = (head +
                f'<div class="warn"><b>Open this in {d.browser_name} first</b>'
                f'{html.escape(d.webview)} uses its own browser, which usually cannot add passes '
                f'to your wallet. Tap {html.escape(d.webview_hint)} and choose '
                f'&ldquo;Open in {d.browser_name}&rdquo;.</div>'
                f'<button class="btn ghost" id="cp" data-url="{html.escape(url, quote=True)}">'
                f'Copy link instead</button>'
                f'<p class="sub"><a href="?platform={d.platform}">Try adding it here anyway</a></p>')
        return _page(t.program_name, body, t, JOIN_CSS, js)

    # 2. Desktop. Nothing installs here, so hand them the QR and let the phone that scans it
    #    come back to this same URL, where detection works properly.
    if d.is_desktop:
        url = _install_url(serial)
        qr = segno.make(url, error="m").svg_inline(scale=5, border=1)
        both = "".join(_wallet_button(serial, w, primary=False)
                       for w in ("apple", "google") if _available(w))
        body = (head +
                f'<div class="qr">{qr}</div>'
                "<p>Scan this with your phone&rsquo;s camera to add the pass.</p>" +
                (f'<p class="sub">Already on a phone?</p>{both}' if both else
                 '<p class="off">No wallet is configured yet.</p>'))
        return _page(t.program_name, body, t, JOIN_CSS, js)

    # 3. A phone we recognise. Big button for its wallet; the other stays reachable in case
    #    detection was wrong (stripped user agents, odd browsers).
    if _available(d.wallet):
        other = ""
        if _available(d.other_wallet):
            label = "Android" if d.platform == "ios" else "iPhone"
            other = f'<p class="sub">On {label} instead? <a href="?platform=' \
                    f'{"android" if d.platform == "ios" else "ios"}">Add to {d.other_label}</a></p>'
        return _page(t.program_name, head + _wallet_button(serial, d.wallet) + other, t, JOIN_CSS, js)

    # 4. Right device, its wallet not set up yet. Do NOT promote the other one: Apple Wallet
    #    does not exist on Android, and Google Wallet has no usable iOS pass app, so a big
    #    button here would walk them into a pass their phone cannot really use. Say it plainly
    #    and leave the other platform only as an escape hatch for mis-detection.
    note = (f'<p>{html.escape(d.wallet_label)} is not set up yet, so there is nothing to add '
            f'on this device.</p>' if d.wallet else
            '<p class="off">No wallet is configured yet.</p>')
    escape = ""
    if _available(d.other_wallet):
        wrong = "Android" if d.platform == "ios" else "iPhone"
        escape = (f'<p class="sub">On {wrong} instead? '
                  f'<a href="?platform={"android" if d.platform == "ios" else "ios"}">'
                  f'Add to {d.other_label}</a></p>')
    return _page(t.program_name, head + note + escape, t, JOIN_CSS, js)


@router.get("/join/{serial}/apple.pkpass")
def join_apple(serial: str, db: Session = Depends(get_db)):
    m = installable_member(db, serial)
    try:
        data = issue_pkpass(db, m, "install link")
    except AppleNotConfigured as exc:
        raise HTTPException(503, str(exc))
    return Response(content=data, media_type="application/vnd.apple.pkpass",
                    headers={"Content-Disposition": f'attachment; filename="{serial[:8]}.pkpass"'})


@router.get("/join/{serial}/google")
def join_google(serial: str, db: Session = Depends(get_db)):
    m = installable_member(db, serial)
    if not get_settings().google_configured:
        raise HTTPException(503, "Google Wallet not configured")
    url, reason = google_save_link(db, m.id)
    if url is None:
        raise HTTPException(502, reason)
    return RedirectResponse(url, status_code=302)


def _logo(t) -> Response:
    png = assets.render("icon", logo_asset=t.logo_asset, icon_asset=t.icon_asset, brand=t.brand_name,
                        bg=t.background_color, fg=t.foreground_color, size=(660, 660))
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "public, max-age=300"})


def _template_by_class(db: Session, suffix: str) -> PassTemplate:
    t = db.execute(select(PassTemplate).where(PassTemplate.google_class_suffix == suffix)).scalar_one_or_none()
    if t is None:
        raise HTTPException(404, "Unknown brand")
    return t


@router.get("/brand/google-logo.png")
def google_logo(db: Session = Depends(get_db)):
    """Superwave's own logo. This address is already stored on the original Google class."""
    return _logo(_template_by_class(db, get_settings().google_class_suffix))


@router.get("/brand/{suffix}/logo.png")
def client_logo(suffix: str, db: Session = Depends(get_db)):
    return _logo(_template_by_class(db, suffix))


@router.get("/brand/{suffix}/banner.png")
def client_banner(suffix: str, db: Session = Depends(get_db)):
    png = assets.banner(_template_by_class(db, suffix).hero_asset)
    if png is None:
        raise HTTPException(404, "No banner")
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "public, max-age=300"})
