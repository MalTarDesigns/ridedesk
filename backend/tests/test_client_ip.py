from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from ridedesk.client_ip import client_address
from tests.factories import suite_settings

PROXY_SECRET = "a-proxy-secret-for-tests-only-0123456789"  # noqa: S105  (a test value)


def address_seen(
    hops: int,
    forwarded: list[str] | None = None,
    *,
    secret: str | None = None,
    proxy_header: str | None = None,
) -> str:
    """The address client_address reports for one request from TestClient's peer."""
    app = FastAPI()
    app.state.settings = suite_settings(trusted_proxy_hops=hops, proxy_secret=secret)

    @app.get("/who")
    def who(request: Request) -> str:
        return client_address(request)

    headers = [("X-Forwarded-For", value) for value in forwarded or []]
    if proxy_header is not None:
        headers.append(("X-RideDesk-Proxy", proxy_header))
    with TestClient(app, client=("10.0.0.9", 50000)) as client:
        response = client.get("/who", headers=headers)
    return str(response.json())


def test_without_trusted_proxies_it_is_the_peer_and_the_header_is_ignored() -> None:
    assert address_seen(0) == "10.0.0.9"
    assert address_seen(0, ["203.0.113.7"]) == "10.0.0.9"


def test_one_hop_takes_the_entry_the_proxy_appended() -> None:
    # Cloud Run's front end appends the address it saw after whatever the client sent.
    assert address_seen(1, ["198.51.100.1, 203.0.113.7"]) == "203.0.113.7"


def test_two_hops_skip_the_second_proxy() -> None:
    # Browser to the web service, nginx forwards the header, then the API's front end
    # appends nginx's address.
    assert address_seen(2, ["198.51.100.1, 203.0.113.7, 192.0.2.50"]) == "203.0.113.7"


def test_a_spoofed_entry_cannot_change_the_address() -> None:
    honest = address_seen(1, ["203.0.113.7"])
    spoofed = address_seen(1, ["1.2.3.4, 5.6.7.8, 203.0.113.7"])

    assert honest == spoofed == "203.0.113.7"


def test_repeated_headers_are_read_as_one_list_in_order() -> None:
    assert address_seen(2, ["198.51.100.1", "203.0.113.7, 192.0.2.50"]) == "203.0.113.7"


def test_fewer_entries_than_hops_uses_the_first_entry() -> None:
    assert address_seen(2, ["203.0.113.7"]) == "203.0.113.7"


def test_no_header_behind_proxies_falls_back_to_the_peer() -> None:
    assert address_seen(1) == "10.0.0.9"


# With a proxy secret: only requests that came through nginx count every hop.

THROUGH_NGINX = ["198.51.100.1, 203.0.113.7, 192.0.2.50"]


def test_the_matching_proxy_header_unlocks_every_configured_hop() -> None:
    seen = address_seen(2, THROUGH_NGINX, secret=PROXY_SECRET, proxy_header=PROXY_SECRET)

    assert seen == "203.0.113.7"


def test_without_the_proxy_header_only_cloud_runs_front_end_is_trusted() -> None:
    # A direct call to the API's run.app URL: the client wrote every entry but
    # the last, which Cloud Run's front end appended.
    direct = ["10.1.1.1, 10.2.2.2, 198.51.100.9"]

    assert address_seen(2, direct, secret=PROXY_SECRET) == "198.51.100.9"


def test_a_wrong_proxy_header_counts_as_a_direct_call() -> None:
    seen = address_seen(2, THROUGH_NGINX, secret=PROXY_SECRET, proxy_header="a guess")

    assert seen == "192.0.2.50"


def test_an_empty_proxy_secret_is_no_secret() -> None:
    # An empty value (a blank line in .env) must not match a request without the header.
    direct = ["10.1.1.1, 198.51.100.9"]

    assert address_seen(2, direct, secret="") == "10.1.1.1"
