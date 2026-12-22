"""The universal install page: one URL, routed by what the visitor is holding.

A QR code is only this URL encoded, so `/join/<serial>` is the single entry point for
links and scans alike. These tests pin the routing table and, more importantly, the
failure modes: a dead button on paid social traffic is the expensive bug here.
"""
import pytest

from app.services.device import detect

IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
          "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1")
IPHONE_CHROME = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
                 "(KHTML, like Gecko) CriOS/126.0 Mobile/15E148 Safari/604.1")
ANDROID = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) "
           "Chrome/126.0.0.0 Mobile Safari/537.36")
ANDROID_WV = ("Mozilla/5.0 (Linux; Android 14; Pixel 8; wv) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Version/4.0 Chrome/126.0.0.0 Mobile Safari/537.36")
INSTAGRAM = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
             "Mobile/15E148 Instagram 330.0.0.0.0 (iPhone14,3; iOS 17_5)")
FACEBOOK = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
            "[FBAN/FBIOS;FBAV/450.0.0;FBBV/1]")
TIKTOK = ("Mozilla/5.0 (Linux; Android 13; SM-S918B) AppleWebKit/537.36 Chrome/120 Mobile "
          "Safari/537.36 BytedanceWebview/d8a21c6 musical_ly_2022")
MAC = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
       "Version/17.5 Safari/605.1.15")
WINDOWS = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
           "Chrome/126.0.0.0 Safari/537.36")


# --------------------------------------------------------------- detection

@pytest.mark.parametrize("ua,platform,wallet", [
    (IPHONE, "ios", "apple"),
    (IPHONE_CHROME, "ios", "apple"),
    (ANDROID, "android", "google"),
    (MAC, "desktop", None),
    (WINDOWS, "desktop", None),
    ("", "desktop", None),
    (None, "desktop", None),
])
def test_platform_picks_the_only_wallet_that_exists_there(ua, platform, wallet):
    """Apple Wallet is iOS-only and Google Wallet has no usable iOS pass app, so the
    device forces the choice. Anything unrecognised falls to desktop, the one branch
    that leaves every visitor a way forward."""
    d = detect(ua)
    assert (d.platform, d.wallet) == (platform, wallet)


@pytest.mark.parametrize("ua,app", [
    (INSTAGRAM, "Instagram"), (FACEBOOK, "Facebook"), (TIKTOK, "TikTok"),
    (ANDROID_WV, "an in-app browser"),
])
def test_in_app_browsers_are_flagged(ua, app):
    assert detect(ua).webview == app


@pytest.mark.parametrize("ua", [IPHONE, IPHONE_CHROME, ANDROID, MAC, WINDOWS])
def test_real_browsers_are_not_flagged_as_in_app(ua):
    """A false positive here sends ordinary traffic to an interstitial for no reason."""
    assert detect(ua).webview is None


def test_ipad_masquerading_as_mac_is_marked_for_client_side_rescue():
    """iPadOS sends a macOS Safari string. The server cannot tell; the page checks
    maxTouchPoints and reloads as iOS."""
    assert detect(MAC).maybe_ipad is True
    assert detect(WINDOWS).maybe_ipad is False


def test_query_override_beats_sniffing_and_silences_the_interstitial():
    assert detect(IPHONE, "android").platform == "android"
    assert detect(INSTAGRAM, "ios").webview is None  # they chose: don't nag
    assert detect(IPHONE, "nonsense").platform == "ios"  # junk ignored


# ------------------------------------------------------------ page routing

def join(client, member, ua, params=""):
    return client.get(f"/join/{member['serial_number']}{params}", headers={"User-Agent": ua})


def test_android_gets_google_and_a_way_back_to_apple(client, member, google_env, apple_env):
    body = join(client, member, ANDROID).text
    assert "Add to Google Wallet" in body
    assert "platform=ios" in body          # demoted, still reachable
    assert "<svg" not in body              # no QR on a phone


def test_iphone_gets_apple_and_a_way_back_to_google(client, member, google_env, apple_env):
    body = join(client, member, IPHONE).text
    assert "Add to Apple Wallet" in body
    assert "platform=android" in body


def test_desktop_gets_a_qr_of_this_very_url(client, member, google_env):
    body = join(client, member, WINDOWS).text
    assert "<svg" in body and "camera" in body


def test_in_app_browser_warns_instead_of_serving_a_dead_button(client, member, google_env):
    """The expensive failure: on social traffic the install button silently does nothing."""
    body = join(client, member, TIKTOK).text
    assert "TikTok" in body and "Open in Chrome" in body
    assert "Copy link instead" in body
    assert "Add to Google Wallet" not in body     # no button that would fail
    assert "platform=android" in body             # but an explicit way through


def test_ios_in_app_browser_names_safari(client, member, apple_env):
    assert "Open in Safari" in join(client, member, INSTAGRAM).text


def test_overriding_past_the_interstitial_shows_the_button(client, member, google_env):
    body = join(client, member, TIKTOK, "?platform=android").text
    assert "Add to Google Wallet" in body and "Copy link instead" not in body


def test_unconfigured_wallet_says_so_without_pushing_the_wrong_platform(client, member, google_env):
    """Google-only install. An iPhone must not get a button that 503s -- and must not be
    pushed into Google Wallet either, which has no usable iOS pass app. State the fact,
    keep the other platform only as a mis-detection escape hatch."""
    body = join(client, member, IPHONE).text
    assert "Apple Wallet is not set up yet" in body
    assert 'class="btn"' not in body          # no primary button promising anything
    assert "platform=android" in body         # but still a way out if we guessed wrong


def test_the_page_never_leaks_another_member(client, member, google_env):
    assert client.get("/join/not-a-real-serial").status_code == 404
