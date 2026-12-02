"""Who may read the dashboard, decided by how it is reached (D-24, S7-1.1, S7-2.1,
S7-2.2, S7-3.3). Rules only: no web framework is imported here, so they are tested as
they are.

**Local**: bound to loopback, as private as the machine. Anyone who can reach the address
from it, any local process and anything it forwards for, can read the project. A request
that says it was forwarded is refused, as a catch for a common mistake and not as a
guarantee. With `require_token`, it asks for the token as published mode does.

**Published**: behind a proxy that terminates TLS. Relay's listener is plaintext and is
for that proxy alone: a request is taken only from a peer that is a trusted proxy, saying
it received it over https, for the public origin's host, with the token."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

COOKIE = "relay_dashboard"
SHORTEST_TOKEN = 32
# The longest token taken, in bytes as UTF-8: what the login form's bound is set by.
LONGEST_TOKEN = 512


class CannotServe(ValueError):
    """A way of serving that Relay refuses to start in, and why."""


@dataclass(frozen=True)
class Access:
    host: str
    port: int
    public_origin: str | None = None
    token: str | None = None
    require_token: bool = False
    trusted_proxies: tuple[str, ...] = field(default_factory=tuple)

    @property
    def published(self) -> bool:
        return self.public_origin is not None

    @property
    def asks_for_token(self) -> bool:
        return self.published or self.require_token

    @property
    def authority(self) -> str:
        """The one address this dashboard is served at, as a browser writes it: the
        public origin's, or the listener's, an IPv6 address in its brackets (S7-S1-1.7)."""
        if self.public_origin is not None:
            return urlsplit(self.public_origin).netloc
        host = f"[{self.host}]" if ":" in self.host else self.host
        # As a browser writes it: the port is left out where it is the scheme's own.
        return host if self.port == 80 else f"{host}:{self.port}"

    @property
    def origin(self) -> str:
        """The one origin a person's browser is on when it uses this dashboard."""
        return self.public_origin or f"http://{self.authority}"

    @property
    def session(self) -> str:
        """What the cookie holds: derived from the token, and not the token."""
        assert self.token is not None
        return hmac.new(self.token.encode(), b"relay dashboard session", hashlib.sha256).hexdigest()

    def said_at_start(self) -> str:
        if self.published:
            return (
                f"relay dashboard: published as {self.public_origin}, listening on "
                f"{self.host}:{self.port} for its TLS proxy only. A token is required. This "
                "listener is plaintext: it must be reachable by the proxy and by nothing else."
            )
        return (
            f"relay dashboard: {self.origin} (local). Anyone who can reach "
            "this address from this machine, any local process and anything it forwards for, "
            "can read this project's dashboard."
            + (" A token is required." if self.require_token else "")
        )


def _is_loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def settle(
    *,
    bind: str | None,
    port: int,
    public_origin: str | None,
    token: str | None,
    require_token: bool,
    trusted_proxies: tuple[str, ...] = (),
) -> Access:
    """The way this dashboard is served, or why it will not be."""
    host = bind or "127.0.0.1"
    try:
        # As the address is canonically written: what a browser's own spelling of it is
        # compared with (S7-S1-3.5).
        host = str(ipaddress.ip_address(host))
    except ValueError:
        raise CannotServe(f"--bind is an address, and {host!r} is not one") from None
    for each in trusted_proxies:
        try:
            ipaddress.ip_address(each)
        except ValueError:
            raise CannotServe(f"--trusted-proxy is an address, and {each!r} is not one") from None
    if public_origin is None:
        if not _is_loopback(host):
            raise CannotServe(
                "without --public-origin the dashboard is local, and binds to loopback only: "
                "to serve it elsewhere, put a TLS proxy in front and say --public-origin https://..."
            )
        if trusted_proxies:
            raise CannotServe("--trusted-proxy is for a published dashboard (--public-origin)")
    else:
        parts = urlsplit(public_origin)
        if parts.scheme != "https" or not parts.netloc or parts.path not in ("", "/"):
            raise CannotServe("--public-origin is an https origin, such as https://relay.example")
        if parts.query or parts.fragment or parts.username or parts.password:
            raise CannotServe("--public-origin is an origin: a scheme, a host and maybe a port")
        # As a browser writes an origin: the host in lower case, and no port where it is
        # https's own. Both checks, of the address and of the login, use this one value
        # (S7-S1-2.5).
        try:
            public_port = parts.port
        except ValueError:
            raise CannotServe("--public-origin has a port that is not one") from None
        # The public name, which is not where Relay listens: that is `host`, the
        # operator's bind, and is left as it is (S7-S1-3.1).
        named = (parts.hostname or "").lower()
        named = f"[{named}]" if ":" in named else named
        public_origin = f"https://{named}" + (
            "" if public_port in (None, 443) else f":{public_port}"
        )
    if (public_origin is not None or require_token) and (
        token is None
        or len(token) < SHORTEST_TOKEN
        # In bytes: what the login form's bound is counted in (S7-S1-2.6).
        or len(token.encode()) > LONGEST_TOKEN
    ):
        raise CannotServe(
            f"a token is required: set RELAY_DASHBOARD_TOKEN to at least {SHORTEST_TOKEN} "
            f"characters that nobody could guess, and at most {LONGEST_TOKEN} bytes"
        )
    return Access(host, port, public_origin, token, require_token, tuple(trusted_proxies))


@dataclass(frozen=True)
class Refused:
    status: int
    why: str


def reached(access: Access, peer: str | None, headers: Mapping[str, str]) -> Refused | None:
    """Whether a request came by a way this dashboard is served by: asked of the socket's
    peer first, before any header is taken as an account of the request."""
    if peer is None:
        return Refused(403, "who is connecting is not known")
    said = headers.get("host", "").lower()
    if access.published:
        if not (_is_loopback(peer) or peer in access.trusted_proxies):
            return Refused(403, "this listener is for its TLS proxy alone")
        if headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() != "https":
            return Refused(403, "this dashboard is reached over https, through its proxy")
        # The proxy passes on the `Host` it was asked for: that, and no other header's
        # account of it, is what is compared (S7-S1-1.8).
        if said != access.authority:
            return Refused(421, "this is not the address this dashboard is published at")
        return None
    if not _is_loopback(peer):
        return Refused(403, "a local dashboard is read from its own machine")
    if any(each == "forwarded" or each.startswith("x-forwarded-") for each in headers):
        return Refused(
            403,
            "this request was forwarded: a local dashboard is not served through a proxy "
            "(publish it with --public-origin, or require a token)",
        )
    if said != access.authority:
        # One address only, the one its login is taken from: another name for this
        # machine is told where to go, and is not served (S7-S1-1.7).
        return Refused(421, f"this dashboard is served at {access.origin}")
    return None


def admitted(access: Access, headers: Mapping[str, str], cookies: Mapping[str, str]) -> bool:
    """Whether the request carries what proves it may read: nothing where no token is
    asked for; else the session cookie, or the token as a bearer."""
    if not access.asks_for_token:
        return True
    assert access.token is not None
    given = cookies.get(COOKIE, "")
    if given and hmac.compare_digest(given, access.session):
        return True
    scheme, _, bearer = headers.get("authorization", "").partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(
        bearer.strip().encode(), access.token.encode()
    )


def login(access: Access, headers: Mapping[str, str], offered: str) -> bool:
    """Whether a login is taken: from this dashboard's own origin, exactly, and with the
    token."""
    if not access.asks_for_token or headers.get("origin", "") != access.origin:
        return False
    assert access.token is not None
    return hmac.compare_digest(offered.encode(), access.token.encode())
