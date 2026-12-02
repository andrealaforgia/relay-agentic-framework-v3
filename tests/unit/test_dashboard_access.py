"""Slice 7, step 1: who may read the dashboard, by how it is reached."""

from __future__ import annotations

from typing import Any

import pytest

from relay.dashboard.access import COOKIE, Access, CannotServe, admitted, login, reached, settle

TOKEN = "t" * 40
LOCAL = {"host": "127.0.0.1:8787"}
THROUGH_THE_PROXY = {"host": "relay.example", "x-forwarded-proto": "https"}


def serving(**how: Any) -> Access:
    said = {
        "bind": None,
        "port": 8787,
        "public_origin": None,
        "token": None,
        "require_token": False,
    }
    return settle(**{**said, **how})


def test_a_local_dashboard_is_read_from_its_own_machine_at_its_own_address() -> None:
    local = serving()
    assert "Anyone who can reach this address from this machine" in local.said_at_start()
    assert reached(local, "127.0.0.1", LOCAL) is None
    # One address only, the one its login is taken from (S7-S1-1.7).
    alias = reached(local, "127.0.0.1", {"host": "localhost:8787"})
    assert alias is not None and "http://127.0.0.1:8787" in alias.why
    six = serving(bind="::1")
    assert six.origin == "http://[::1]:8787"
    assert reached(six, "::1", {"host": "[::1]:8787"}) is None
    assert admitted(local, LOCAL, {})
    for peer, headers in (
        ("10.0.0.9", LOCAL),
        (None, LOCAL),
        ("127.0.0.1", {"host": "evil.example"}),  # rebinding
        ("127.0.0.1", {**LOCAL, "x-forwarded-for": "10.0.0.9"}),
        ("127.0.0.1", {**LOCAL, "forwarded": "for=10.0.0.9"}),
        ("127.0.0.1", {**LOCAL, "x-forwarded-port": "443"}),  # any of the family
    ):
        assert reached(local, peer, headers) is not None, (peer, headers)


@pytest.mark.parametrize(
    "how",
    [
        {"bind": "0.0.0.0"},  # local, and not loopback
        {"bind": "not-an-address"},
        {"public_origin": "http://relay.example", "token": TOKEN},
        {"public_origin": "https://relay.example/path", "token": TOKEN},
        {"public_origin": "https://relay.example"},  # no token
        {"public_origin": "https://relay.example", "token": "short"},
        {"require_token": True},
        {"require_token": True, "token": "t" * 513},
        {"require_token": True, "token": "é" * 300},  # 600 bytes
        {"trusted_proxies": ("10.0.0.2",)},
    ],
)
def test_a_way_of_serving_that_cannot_be_safe_is_refused_at_start(how: dict[str, object]) -> None:
    with pytest.raises(CannotServe):
        serving(**how)


def test_a_published_dashboard_takes_requests_from_its_proxy_over_https_with_the_token() -> None:
    public = serving(
        public_origin="https://relay.example/", token=TOKEN, trusted_proxies=("10.0.0.2",)
    )
    assert public.origin == "https://relay.example"
    for peer in ("127.0.0.1", "10.0.0.2"):
        assert reached(public, peer, THROUGH_THE_PROXY) is None
    for peer, headers in (
        ("10.0.0.9", THROUGH_THE_PROXY),  # not the proxy, whatever it says
        ("127.0.0.1", {**THROUGH_THE_PROXY, "x-forwarded-proto": "http"}),
        ("127.0.0.1", {"host": "relay.example"}),  # no account of the scheme
        ("127.0.0.1", {**THROUGH_THE_PROXY, "host": "other.example"}),
        # The `Host` the proxy passes on is what is compared, and no other account of it.
        ("127.0.0.1", {**THROUGH_THE_PROXY, "host": "x", "x-forwarded-host": "relay.example"}),
    ):
        assert reached(public, peer, headers) is not None, (peer, headers)
    session = public.session
    assert session != TOKEN and TOKEN not in session
    assert not admitted(public, {}, {})
    assert not admitted(public, {}, {COOKIE: TOKEN})
    assert admitted(public, {}, {COOKIE: session})
    assert admitted(public, {"authorization": f"Bearer {TOKEN}"}, {})
    assert not admitted(public, {"authorization": "Bearer nope"}, {})


def test_a_login_is_taken_from_the_dashboards_own_origin_exactly() -> None:
    public = serving(public_origin="https://relay.example", token=TOKEN)
    local = serving(require_token=True, token=TOKEN)
    assert login(public, {"origin": "https://relay.example"}, TOKEN)
    assert login(local, {"origin": "http://127.0.0.1:8787"}, TOKEN)
    for access, origin, offered in (
        (public, "https://evil.example", TOKEN),
        (public, "https://relay.example", "wrong"),
        (public, "", TOKEN),
        (local, "http://127.0.0.1:9999", TOKEN),
        (local, "http://localhost:8787", TOKEN),
        (serving(), "http://127.0.0.1:8787", TOKEN),  # asks for no token: has no login
    ):
        assert not login(access, {"origin": origin}, offered)


def test_an_origin_is_taken_as_a_browser_writes_it_and_both_checks_use_that(  # S7-S1-2.5
) -> None:
    for said in ("https://Relay.Example", "https://relay.example:443", "https://relay.example/"):
        public = serving(public_origin=said, token=TOKEN)
        assert public.origin == "https://relay.example"
        assert reached(public, "127.0.0.1", THROUGH_THE_PROXY) is None
        assert login(public, {"origin": "https://relay.example"}, TOKEN)
    other = serving(public_origin="https://relay.example:8443", token=TOKEN)
    assert other.origin == "https://relay.example:8443"
    assert reached(other, "127.0.0.1", {**THROUGH_THE_PROXY, "host": "relay.example:8443"}) is None
    plain = serving(port=80, require_token=True, token=TOKEN)
    assert plain.origin == "http://127.0.0.1"
    assert reached(plain, "127.0.0.1", {"host": "127.0.0.1"}) is None
    assert login(plain, {"origin": "http://127.0.0.1"}, TOKEN)


def test_where_relay_listens_is_the_operators_bind_and_never_the_public_name() -> None:
    """S7-S1-3.1, S7-S1-3.5."""
    unset = serving(public_origin="https://Relay.Example:443", token=TOKEN)
    chosen = serving(public_origin="https://relay.example", token=TOKEN, bind="10.0.0.5")
    assert (unset.host, chosen.host) == ("127.0.0.1", "10.0.0.5")
    assert unset.origin == chosen.origin == "https://relay.example"
    spelt_out = serving(bind="0:0:0:0:0:0:0:1")
    assert (spelt_out.host, spelt_out.origin) == ("::1", "http://[::1]:8787")
    assert reached(spelt_out, "::1", {"host": "[::1]:8787"}) is None
