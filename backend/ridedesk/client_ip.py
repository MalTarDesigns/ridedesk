"""The caller's IP address, for limits counted per address (login, public routes)."""

import hmac

from fastapi import Request

from ridedesk.settings import Settings

PROXY_HEADER = "X-RideDesk-Proxy"


def client_address(request: Request) -> str:
    """The address of whoever sent the request.

    With no trusted proxies (the default, as in local development) it is the
    socket peer, and X-Forwarded-For is ignored, since anyone can send it.

    Behind proxies (Cloud Run's front end, and nginx in front of the dashboard),
    each proxy appends the address it received the request from. The real
    client is therefore the entry `hops` places from the right. Entries further
    left came from the client and are never used. A request with fewer entries
    than hops skipped a proxy, so the first entry, the nearest to the client
    that exists, is used.

    When a proxy secret is configured, every configured hop is trusted only for
    requests that carry it in X-RideDesk-Proxy (nginx adds it). Anything else
    reached the API directly, through Cloud Run's front end alone, so one hop.
    """
    settings: Settings = request.app.state.settings
    peer = request.client.host if request.client else "unknown"
    hops = settings.trusted_proxy_hops
    if hops == 0:
        return peer
    expected = settings.proxy_secret.get_secret_value() if settings.proxy_secret else ""
    # Constant-time comparison, so the secret cannot be found by timing it.
    if expected and not hmac.compare_digest(
        request.headers.get(PROXY_HEADER, "").encode(), expected.encode()
    ):
        hops = 1
    forwarded = [
        entry.strip()
        for header in request.headers.getlist("x-forwarded-for")
        for entry in header.split(",")
        if entry.strip()
    ]
    if not forwarded:
        return peer
    return forwarded[-hops] if len(forwarded) >= hops else forwarded[0]
