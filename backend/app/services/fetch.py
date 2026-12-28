"""Reach an address someone else chose, without letting that address reach our own network.

The name is resolved once, every answer must be a public address, and the connection goes to that
exact address, so a name that changes its answer in between gains nothing. Redirects start over.
"""
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx

from .assets import MAX_UPLOAD_BYTES

TIMEOUT = httpx.Timeout(10, connect=5)


def public_ip(host: str) -> str:
    try:
        found = {a[4][0] for a in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError):
        raise ValueError("that web address could not be found")
    ips = [ipaddress.ip_address(f.split("%")[0]) for f in found]
    ips = [getattr(i, "ipv4_mapped", None) or i for i in ips]
    if not ips or any(not i.is_global or i.is_multicast for i in ips):
        raise ValueError("that web address is not public")
    return str(min(ips, key=lambda i: i.version))


def pinned(url: str) -> tuple[str, str]:
    """The address to connect to, and the name it was checked for."""
    u = urlparse(url)
    if u.scheme != "https" or not u.hostname or u.username or u.port not in (None, 443):
        raise ValueError("use a normal https:// address")
    ip = public_ip(u.hostname)
    return u._replace(netloc=f"[{ip}]" if ":" in ip else ip, fragment="").geturl(), u.hostname


def post_json(url: str, body: bytes, headers: dict, client: httpx.Client | None = None) -> int:
    """Send and return the status. The answer's body is never read and redirects are not followed."""
    to, host = pinned(url)
    try:
        with client or httpx.Client(timeout=TIMEOUT, trust_env=False) as http, http.stream(
                "POST", to, content=body, headers={**headers, "Host": host, "Content-Type": "application/json"},
                extensions={"sni_hostname": host}) as r:
            return r.status_code
    except (httpx.HTTPError, httpx.InvalidURL):
        raise ValueError("that address could not be reached") from None


def fetch_image(url: str, client: httpx.Client | None = None) -> bytes:
    with client or httpx.Client(timeout=TIMEOUT, trust_env=False) as http:
        for _ in range(4):
            to, host = pinned(url)
            try:
                with http.stream("GET", to, headers={"Host": host, "Accept": "image/*"},
                                 extensions={"sni_hostname": host}) as r:
                    if r.is_redirect:
                        url = urljoin(url, r.headers.get("location", ""))
                        continue
                    if r.status_code != 200:
                        raise ValueError(f"that address answered with an error ({r.status_code})")
                    data = b""
                    for part in r.iter_bytes():
                        data += part
                        if len(data) > MAX_UPLOAD_BYTES:
                            raise ValueError("image is larger than 5 MB")
                    return data
            except httpx.HTTPError:
                raise ValueError("that address could not be reached")
        raise ValueError("that address redirects too many times")
