"""
Outbound-URL safety (SSRF protection).

Every URL the server fetches on a user's behalf — ingest links, links found in
captions, recipe images — must resolve only to public addresses. Checking the
hostname string alone is not enough: container names like `redis` or
`backend` resolve to private Docker IPs.
"""
import ipaddress
import socket
from urllib.parse import urlparse

_BLOCKED_NAMES = {"localhost", "local", "broadcasthost"}


class UnsafeURLError(ValueError):
    """Raised when a URL points at a private, internal or malformed target."""


def _is_public_ip(addr: ipaddress._BaseAddress) -> bool:
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_reserved
        or addr.is_multicast
        or addr.is_unspecified
    )


def assert_public_url(url: str, resolve: bool = True) -> str:
    """
    Return the URL unchanged if it is http(s) and every address its host
    resolves to is public; raise UnsafeURLError otherwise.
    """
    try:
        parsed = urlparse(url)
    except Exception as exc:
        raise UnsafeURLError("Invalid URL") from exc

    if parsed.scheme not in ("http", "https"):
        raise UnsafeURLError("Only http and https URLs are supported")

    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeURLError("URL must have a valid hostname")
    if host in _BLOCKED_NAMES or host.endswith(".local") or host.endswith(".internal"):
        raise UnsafeURLError("URLs pointing to private or internal addresses are not allowed")

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None

    if literal is not None:
        addrs = [literal]
    elif resolve:
        try:
            infos = socket.getaddrinfo(host, parsed.port or 443, proto=socket.IPPROTO_TCP)
        except socket.gaierror as exc:
            raise UnsafeURLError(f"Could not resolve host '{host}'") from exc
        addrs = [ipaddress.ip_address(info[4][0]) for info in infos]
    else:
        # Single-label names (e.g. Docker service names) are never public
        if "." not in host:
            raise UnsafeURLError("URLs pointing to private or internal addresses are not allowed")
        return url

    if not addrs or not all(_is_public_ip(a) for a in addrs):
        raise UnsafeURLError("URLs pointing to private or internal addresses are not allowed")
    return url


def is_public_url(url: str) -> bool:
    try:
        assert_public_url(url)
        return True
    except UnsafeURLError:
        return False
