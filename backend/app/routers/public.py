"""Routes phones need to reach through the tunnel: install page, pass download, Google save
redirect, brand logo for Google, and the pass's own "stop updates" link.

Nothing here can change loyalty data. The stop/resume routes change only whether this member's
pass may interrupt them, and a client's join page can only add a new customer, never open or edit
an existing one.
"""
import html
from types import SimpleNamespace

import requests
import segno
from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from ..auth import client_ip, throttle
from ..config import get_settings
from ..db import get_db
from ..models import Member, PassTemplate, Store, utcnow
from ..security import check_suppress_token, check_test_pass_token
from ..services import assets, consent, events, images, walletwallet
from ..services.apple_pass import AppleNotConfigured, build_pkpass
from ..services.customers import clean, clean_email
from ..services.device import detect
from ..services.pass_view import build_pass_view
from ..services.wallet import ensure_pass, google_client, google_save_link, test_serial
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
    if walletwallet.on():
        data, reason = walletwallet.pkpass(db, member.id)
        if data is None:
            raise HTTPException(502, f"The pass could not be loaded: {reason}. Try again in a minute.")
        return data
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
body{{font-family:-apple-system,system-ui,sans-serif;background:{t.background_color};color:{images.ink(t.background_color)};
margin:0;padding:32px 20px;text-align:center}}h1{{font-size:22px}}p{{opacity:.8;line-height:1.5}}
.btn{{display:block;box-sizing:border-box;margin:14px auto;max-width:320px;padding:14px;border-radius:12px;background:#000;color:#fff;
text-decoration:none;font-weight:600;border:0;font-size:15px;width:100%;cursor:pointer}}
.off{{opacity:.5;font-size:13px}}form{{max-width:320px;margin:0 auto}}{extra_css}</style></head><body>
{body}{script}</body></html>"""


def suppress_target(db: Session, serial: str, token: str) -> Member:
    """404 on a bad token: an opt-out link must not confirm which serials exist."""
    if not check_suppress_token(serial, token):
        raise HTTPException(404, "Unknown link")
    return member_by_serial(db, serial)


@router.get("/healthz")
def healthz(db: Session = Depends(get_db)):
    try:
        db.execute(select(1))
    except SQLAlchemyError:
        raise HTTPException(503, "Database unavailable") from None
    return {"ok": True}


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots():
    """Google requires robots.txt to allow Googlebot on the callback path."""
    return "User-agent: *\nDisallow: /join/\nDisallow: /c/\nDisallow: /go/\nDisallow: /stop/\nDisallow: /t/\n\nUser-agent: Googlebot\nDisallow:\n"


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
    return bool(wallet) and (s.walletwallet_configured or (s.apple_configured if wallet == "apple" else s.google_configured))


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
            f"<p>{html.escape(m.display_name)}"
            + (f" &middot; {m.points_balance} {html.escape(t.balance_label.lower())}" if t.show_balance else "")
            + "</p>")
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
        qr = segno.make(url, error="m").svg_inline(omitsize=True, border=1)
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
    if not get_settings().passes_configured:
        raise HTTPException(503, "Google Wallet not configured")
    url, reason = google_save_link(db, m.id)
    if url is None:
        raise HTTPException(502, reason)
    return RedirectResponse(url, status_code=302)


# ---------------------------------------------------------------- shared demo passes
def _demo(name: str) -> dict[str, str]:
    demo = get_settings().demo_passes.get(name)
    if demo is None:
        raise HTTPException(404, "Unknown pass")
    return demo


@router.get("/go/{name}", response_class=HTMLResponse)
def demo_page(name: str, request: Request, platform: str | None = Query(None)):
    """One shared pass on our own address. Everyone who opens it gets the same pass."""
    demo = _demo(name)
    d = detect(request.headers.get("user-agent"), platform)
    url = f"{get_settings().public_base_url.rstrip('/')}/go/{name}"
    title = demo["title"]
    body = f"<h1>{html.escape(title)}</h1><p>{html.escape(demo.get('text', ''))}</p>"
    if d.webview:
        body += (f'<div class="warn"><b>Open this in {d.browser_name} first</b>{html.escape(d.webview)} usually cannot '
                 f"add passes to your wallet. Tap {html.escape(d.webview_hint)} and choose &ldquo;Open in "
                 f'{d.browser_name}&rdquo;.</div><button class="btn ghost" id="cp" data-url="{html.escape(url, quote=True)}">'
                 f'Copy link instead</button><p class="sub"><a href="?platform={d.platform}">Try adding it here anyway</a></p>')
    elif d.is_desktop:
        body += (f'<div class="qr">{segno.make(url, error="m").svg_inline(omitsize=True, border=1)}</div>'
                 "<p>Scan this with your phone&rsquo;s camera to add the pass.</p>")
    else:
        other, phone = ("android", "Android") if d.platform == "ios" else ("ios", "iPhone")
        path = "apple.pkpass" if d.wallet == "apple" else "google"
        body += (f'<a class="btn ghost" href="/go/{name}/{path}">Add to {d.wallet_label}</a>'
                 f'<p class="sub">On {phone} instead? <a href="?platform={other}">Add to {d.other_label}</a></p>')
    body += '<p class="sub">Passes by Meetautom8</p>'
    page = SimpleNamespace(background_color=demo.get("color", "#050505"))
    return _page(title, body, page, JOIN_CSS, COPY_JS + (IPAD_JS if d.maybe_ipad else ""))


@router.get("/go/{name}/apple.pkpass")
def demo_apple(name: str):
    """Passed through, not redirected, so the phone only ever sees our address."""
    demo = _demo(name)
    try:
        r = requests.get(demo["apple"], timeout=10)
        r.raise_for_status()
    except requests.RequestException:
        raise HTTPException(502, "The pass could not be loaded. Try again in a minute.") from None
    if not r.content.startswith(b"PK"):
        raise HTTPException(502, "The pass could not be loaded. Try again in a minute.")
    return Response(content=r.content, media_type="application/vnd.apple.pkpass",
                    headers={"Content-Disposition": f'attachment; filename="{name}.pkpass"', "Cache-Control": "no-store"})


@router.get("/go/{name}/google")
def demo_google(name: str):
    return RedirectResponse(_demo(name)["google"], status_code=302)


# ---------------------------------------------------------------- a client's public join page
SIGNUP_CSS = """
.f{display:block;text-align:left;margin:0 0 14px;font-size:14px;font-weight:600}
.f input{display:block;box-sizing:border-box;width:100%;margin-top:6px;padding:13px;border:1px solid #b9bfcc;
border-radius:10px;font:inherit;font-size:16px;font-weight:400;background:#fff;color:#171a22}
.ok{display:flex;gap:10px;align-items:flex-start;text-align:left;font-size:14px;line-height:1.45;margin:4px 0 6px}
.ok input{width:18px;height:18px;margin:1px 0 0;flex:none}
.bad{background:#fff;color:#a3231d;border-radius:10px;padding:12px 14px;margin:0 0 16px;text-align:left;opacity:1;font-size:14px}
.logo{width:72px;height:72px;border-radius:50%}
"""


def _joinable(db: Session, code: str) -> tuple[Store, PassTemplate] | None:
    store = db.scalar(select(Store).where(Store.join_code == code))
    if store is None or store.status != "active" or not store.join_open:
        return None
    t = get_template(db, store.id)
    return (store, t) if t.published_at else None


def _closed() -> HTMLResponse:
    """The same page for a wrong address, a paused client and a switched-off page."""
    return HTMLResponse('<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1">'
                        '<title>Not available</title><body style="font-family:system-ui,sans-serif;padding:48px 24px;'
                        'text-align:center"><h1 style="font-size:22px">This page is not available</h1>'
                        "<p>Ask the business for a new link.</p></body></html>", status_code=404)


def _signup(store: Store, t: PassTemplate, *, error: str = "", first: str = "", last: str = "", email: str = "",
            status: int = 200) -> HTMLResponse:
    def esc(v: str) -> str:
        return html.escape(v, quote=True)
    brand = esc(t.brand_name)
    bad = f'<p class="bad" role="alert">{error}</p>' if error else ""
    body = f"""<img class="logo" src="/brand/{esc(t.google_class_suffix)}/logo.png" alt="">
<h1>{esc(t.program_name)}</h1><p>Get your free {brand} pass on your phone.</p>
<form method="post">{bad}
<label class="f">First name<input name="first_name" autocomplete="given-name" required maxlength="100" value="{esc(first)}"></label>
<label class="f">Last name<input name="last_name" autocomplete="family-name" maxlength="100" value="{esc(last)}"></label>
<label class="f">Email<input name="email" type="email" autocomplete="email" required maxlength="320" value="{esc(email)}"></label>
<label class="ok"><input name="agree" type="checkbox" value="yes" required><span>I agree to get this pass and
updates about it from {brand}. I can stop updates at any time.</span></label>
<button class="btn" type="submit">Get my pass</button></form>"""
    return HTMLResponse(_page(t.program_name, body, t, JOIN_CSS + SIGNUP_CSS), status_code=status,
                        headers={"Cache-Control": "no-store"})


@router.get("/c/{code}", response_class=HTMLResponse)
def signup_page(code: str, request: Request, platform: str | None = Query(None), db: Session = Depends(get_db)):
    found = _joinable(db, code)
    if found is None:
        return _closed()
    store, t = found
    d = detect(request.headers.get("user-agent"), platform)
    if d.platform == "ios" and not _available("apple"):
        # Say it before they type anything, not after.
        return HTMLResponse(_page(t.program_name, f"<h1>{html.escape(t.program_name)}</h1><p>This pass works on Android "
                                  "phones for now. iPhone is not available yet.</p>"
                                  '<p class="sub"><a href="?platform=android">I am on Android</a></p>', t, JOIN_CSS))
    return _signup(store, t)


@router.post("/c/{code}", response_class=HTMLResponse)
def signup(code: str, request: Request, first_name: str = Form(""), last_name: str = Form(""), email: str = Form(""),
           agree: str = Form(""), db: Session = Depends(get_db)):
    found = _joinable(db, code)
    if found is None:
        return _closed()
    store, t = found
    first, last, typed = clean(first_name)[:100], clean(last_name)[:100], clean(email)[:320]

    def again(error: str, status: int) -> HTMLResponse:
        return _signup(store, t, error=error, first=first, last=last, email=typed, status=status)

    try:  # one shop's wifi shares an address, so this is generous
        throttle(f"join:{store.id}:{client_ip(request)}", 60)
        throttle(f"join:{store.id}", 1000)
    except HTTPException:
        return again("Too many people are joining right now. Try again in 15 minutes.", 429)
    address = clean_email(email)
    if not first:
        return again("Enter your first name.", 422)
    if address is None:
        return again("Check your email address.", 422)
    if agree != "yes":
        return again("Tick the box to get your pass.", 422)

    cookie = f"joined_{store.id}"
    who = select(Member).where(Member.store_id == store.id, Member.email == address)
    m = db.scalar(who)
    if m is None:
        m = Member(store_id=store.id, email=address, first_name=first, last_name=last, source="join",
                   consented_at=utcnow())
        db.add(m)
        try:
            db.flush()
            events.record(db, platform="system", action="joined", outcome="info", member_id=m.id, store_id=store.id,
                          detail="Joined through the public join page and agreed to updates")
            db.commit()
        except IntegrityError:
            db.rollback()
            m = db.scalar(who)
    elif request.cookies.get(cookie) != m.serial_number:
        # Anyone can type anyone's email here, so an existing customer's pass is never handed over.
        # The exception is the browser that created it, for people who come back to finish.
        contact = (f' at <a href="mailto:{html.escape(store.support_email, quote=True)}">'
                   f"{html.escape(store.support_email)}</a>" if store.support_email else "")
        return again(f"That email already has a pass. Use the link you were given, or ask "
                     f"{html.escape(t.brand_name)}{contact} to send it again.", 409)
    res = RedirectResponse(f"/join/{m.serial_number}", status_code=303)
    res.set_cookie(cookie, m.serial_number, max_age=30 * 86400, httponly=True, samesite="lax", path=f"/c/{code}",
                   secure=get_settings().public_base_url.startswith("https://"))
    return res


def _logo(t) -> Response:
    png = assets.render("icon", logo_asset=t.logo_asset, icon_asset=t.icon_asset, brand=t.brand_name,
                        bg=t.background_color, fg=images.ink(t.background_color), size=(660, 660))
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
    """The address on classes published before blocks. Newer designs use /img."""
    src = assets.load_asset(_template_by_class(db, suffix).hero_asset)
    if src is None:
        raise HTTPException(404, "No banner")
    return Response(content=assets.png_bytes(assets.crop(src, (1032, 812), "cover", 50, 50, 100)),
                    media_type="image/png", headers={"Cache-Control": "public, max-age=300"})


@router.get("/img/{sig}/{spec}.png")
def pass_image(sig: str, spec: str):
    png = images.render(sig, spec)
    if png is None:
        raise HTTPException(404, "Unknown image")
    return Response(content=png, media_type="image/png",
                    headers={"Cache-Control": "public, max-age=31536000, immutable"})


@router.get("/t/{token}")
def open_test_pass(token: str, request: Request, platform: str | None = Query(None), db: Session = Depends(get_db)):
    """A designer's own test pass. The studio has already created it at Google."""
    ids = check_test_pass_token(token)
    store = db.get(Store, ids[0]) if ids else None
    if store is None or store.status != "active" or not get_settings().passes_configured:
        raise HTTPException(404, "Unknown link")
    if walletwallet.on():
        found = walletwallet.test_links(db, test_serial(get_template(db, store.id), ids[1]))
        if found is None:
            raise HTTPException(404, "Unknown link")
        if detect(request.headers.get("user-agent"), platform).platform == "ios":
            data = walletwallet.client().pkpass(found[0])
            if data:
                return Response(data, media_type="application/vnd.apple.pkpass", headers={"Cache-Control": "no-store"})
        elif found[1]:
            return RedirectResponse(found[1])
        raise HTTPException(502, "The test pass could not be loaded. Try again in a minute.")
    return RedirectResponse(google_client().save_url(test_serial(get_template(db, store.id), ids[1])))
