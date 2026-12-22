"""Device, platform and in-app-browser detection for the universal install page.

One URL (`/join/<serial>`) serves every visitor; a QR code is only that URL encoded.
What the visitor is shown depends on what they are holding:

    iPhone / iPad   Apple Wallet   (Google Wallet has no usable iOS pass app)
    Android         Google Wallet  (Apple Wallet does not exist on Android)
    Desktop         neither: cannot install a pass, so show a QR to move to a phone

The mapping is forced by the platforms, not a product preference.

Detection is **advisory**. User agents lie: iPadOS reports itself as macOS, privacy
browsers strip or freeze the string, and embedded browsers rewrite it. So every branch
keeps a visible route to the other platform, and `?platform=` always wins over sniffing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# ---------------------------------------------------------------- platforms

IOS_RE = re.compile(r"(iPhone|iPad|iPod)", re.I)
ANDROID_RE = re.compile(r"Android", re.I)
# iPadOS 13+ sends a desktop Safari string. Indistinguishable from a real Mac on the
# server; the page resolves it client-side with navigator.maxTouchPoints.
MAC_RE = re.compile(r"Macintosh|Mac OS X", re.I)
DESKTOP_RE = re.compile(r"Windows NT|Macintosh|Mac OS X|X11|Linux(?!.*Android)|CrOS", re.I)

VALID_PLATFORMS = ("ios", "android", "desktop")

# ------------------------------------------------------- in-app browsers
# Embedded browsers inside native apps. Wallet installs are unreliable in these:
# on iOS the .pkpass often fails to hand off to Wallet, and on Android the Google
# account handoff for the save link frequently cannot complete. The button appears
# to do nothing, which is the worst possible failure for a paid-traffic funnel.
#
# (pattern, app label, menu hint) -- order matters, first match wins.
WEBVIEW_SIGNATURES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (re.compile(r"FBAN|FBAV|FB_IAB|FBIOS|FB4A", re.I), "Facebook", "the ⋯ menu"),
    (re.compile(r"Instagram", re.I), "Instagram", "the ⋯ menu"),
    (re.compile(r"Barcelona", re.I), "Threads", "the ⋯ menu"),
    (re.compile(r"BytedanceWebview|musical_ly|TikTok|Bytedance", re.I), "TikTok", "the ⋯ menu"),
    (re.compile(r"Snapchat", re.I), "Snapchat", "the ⋯ menu"),
    (re.compile(r"LinkedInApp", re.I), "LinkedIn", "the ⋯ menu"),
    (re.compile(r"Pinterest", re.I), "Pinterest", "the ⋯ menu"),
    (re.compile(r"MicroMessenger", re.I), "WeChat", "the ⋯ menu"),
    (re.compile(r"\bLine/", re.I), "LINE", "the ⋯ menu"),
    (re.compile(r"\bTwitter\b|TwitterAndroid", re.I), "X", "the ⋯ menu"),
    (re.compile(r"GSA/", re.I), "the Google app", "the ⋯ menu"),
    # Generic Android WebView: "; wv)" is the Chrome WebView marker.
    (re.compile(r";\s*wv\)", re.I), "an in-app browser", "the ⋮ menu"),
)

# Real browsers that merely *look* embedded, or that handle passes fine. Checked first
# so a normal Chrome/Safari session is never shown the interstitial.
REAL_BROWSER_RE = re.compile(r"(CriOS|FxiOS|EdgiOS|OPiOS|Chrome/\d+.*Safari|Firefox/\d+|Edg/\d+)", re.I)
SAFARI_RE = re.compile(r"Safari/", re.I)


@dataclass(frozen=True)
class Detection:
    """What we believe the visitor is using, and how confident we are."""

    platform: str             # "ios" | "android" | "desktop"
    wallet: str | None        # "apple" | "google" | None (desktop)
    other_wallet: str | None  # the demoted option, if any
    webview: str | None       # app name when inside an in-app browser
    webview_hint: str         # where that app hides "open in browser"
    forced: bool              # True when ?platform= overrode sniffing
    maybe_ipad: bool          # Mac UA that could be an iPad; resolve client-side
    raw: str

    @property
    def is_desktop(self) -> bool:
        return self.platform == "desktop"

    @property
    def wallet_label(self) -> str:
        return {"apple": "Apple Wallet", "google": "Google Wallet"}.get(self.wallet or "", "")

    @property
    def other_label(self) -> str:
        return {"apple": "Apple Wallet", "google": "Google Wallet"}.get(self.other_wallet or "", "")

    @property
    def browser_name(self) -> str:
        """The browser to send them to when escaping an in-app webview."""
        return "Safari" if self.platform == "ios" else "Chrome"


def _detect_webview(ua: str) -> tuple[str | None, str]:
    for pattern, label, hint in WEBVIEW_SIGNATURES:
        if pattern.search(ua):
            return label, hint
    return None, ""


def _detect_platform(ua: str) -> tuple[str, bool]:
    """Returns (platform, maybe_ipad)."""
    if IOS_RE.search(ua):
        return "ios", False
    if ANDROID_RE.search(ua):
        return "android", False
    if MAC_RE.search(ua) and SAFARI_RE.search(ua):
        # Could be a Mac, could be an iPad lying. Render desktop, let JS correct it.
        return "desktop", True
    if DESKTOP_RE.search(ua):
        return "desktop", False
    return "desktop", False


def detect(user_agent: str | None, override: str | None = None) -> Detection:
    """Decide what to show. `override` is the `?platform=` query parameter.

    An unknown or missing user agent lands on desktop, which shows a QR plus both
    buttons: the one branch that leaves every visitor a way forward.
    """
    ua = (user_agent or "").strip()

    forced = False
    if override and override.lower() in VALID_PLATFORMS:
        platform, maybe_ipad, forced = override.lower(), False, True
    else:
        platform, maybe_ipad = _detect_platform(ua)

    wallet = {"ios": "apple", "android": "google"}.get(platform)
    other = {"apple": "google", "google": "apple"}.get(wallet or "")

    # A forced platform means the visitor (or our own fallback link) chose deliberately;
    # don't nag them with the in-app-browser interstitial on top of that.
    webview, hint = ("", "") if forced else _detect_webview(ua)
    if webview and REAL_BROWSER_RE.search(ua) and not re.search(r";\s*wv\)", ua, re.I):
        # Signature matched but this is a full browser (e.g. "Chrome ... Safari").
        # Only the explicit wv marker overrules that.
        if not any(p.search(ua) for p, _, _ in WEBVIEW_SIGNATURES[:11]):
            webview, hint = None, ""

    return Detection(
        platform=platform,
        wallet=wallet,
        other_wallet=other or None,
        webview=webview or None,
        webview_hint=hint,
        forced=forced,
        maybe_ipad=maybe_ipad,
        raw=ua[:400],
    )
