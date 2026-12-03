import hashlib
import math
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

import httpx
from pydantic import BaseModel, ValidationError


class Route(BaseModel):
    miles: Decimal
    minutes: int


class MapsError(RuntimeError):
    """No route: none exists, or the maps service failed. The message says which.

    `status` is the HTTP status the service answered with, when it answered
    with an error, so the caller can tell a refused key or a spent quota from
    an outage.
    """

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class MapsProvider(Protocol):
    def distance(self, origin: str, destination: str) -> Route:
        """Driving distance and time.

        Raises ValueError for a blank address, and MapsError when there is no route.
        """
        ...


def _check_addresses(origin: str, destination: str) -> None:
    if not origin.strip() or not destination.strip():
        raise ValueError("origin and destination are required")


class MockMaps:
    """Stable, made-up distances: the same two addresses always give the same route."""

    def distance(self, origin: str, destination: str) -> Route:
        _check_addresses(origin, destination)
        key = f"{origin.strip().lower()}|{destination.strip().lower()}".encode()
        miles = 1 + int(hashlib.sha256(key).hexdigest()[:4], 16) % 60
        return Route(miles=Decimal(miles), minutes=miles * 2)


# Google Routes API, computeRoutes:
# https://developers.google.com/maps/documentation/routes/reference/rest/v2/TopLevel/computeRoutes
ROUTES_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
# The field mask is required. Asking for only what we read keeps the call cheap.
FIELD_MASK = "routes.distanceMeters,routes.duration"
# Ten seconds for an answer, but give up on an unreachable host after three.
TIMEOUT = httpx.Timeout(10.0, connect=3.0)
METERS_PER_MILE = Decimal("1609.344")


class _GoogleRoute(BaseModel):
    # Proto3 JSON leaves out zero values, so a zero-length route has neither.
    distanceMeters: int = 0  # noqa: N815 (the API's field name)
    duration: str = "0s"  # seconds, for example "165s"


class _GoogleRoutes(BaseModel):
    # Empty, or absent, when no route could be found.
    routes: list[_GoogleRoute] = []


class GoogleMaps:
    """Driving distance from the Google Routes API, without live traffic.

    Traffic-unaware routes are the default and the fastest to compute, and a
    quoted price should not move with the traffic at the moment of asking.
    """

    def __init__(self, api_key: str, client: httpx.Client | None = None) -> None:
        self.api_key = api_key
        self.client = client or httpx.Client(timeout=TIMEOUT)

    def close(self) -> None:
        self.client.close()

    def distance(self, origin: str, destination: str) -> Route:
        _check_addresses(origin, destination)
        try:
            response = self.client.post(
                ROUTES_URL,
                headers={"X-Goog-Api-Key": self.api_key, "X-Goog-FieldMask": FIELD_MASK},
                json={
                    "origin": {"address": origin.strip()},
                    "destination": {"address": destination.strip()},
                    "travelMode": "DRIVE",
                    "routingPreference": "TRAFFIC_UNAWARE",
                },
            )
        except httpx.TimeoutException as error:
            raise MapsError("the maps service did not answer in time") from error
        except httpx.HTTPError as error:
            raise MapsError("could not reach the maps service") from error
        if response.is_error:
            raise MapsError(
                f"the maps service answered HTTP {response.status_code}",
                status=response.status_code,
            )
        try:
            routes = _GoogleRoutes.model_validate_json(response.content).routes
            if not routes:
                raise MapsError("no driving route found between those addresses")
            route = routes[0]
            seconds = float(route.duration.removesuffix("s"))
        except (ValidationError, ValueError) as error:
            raise MapsError("could not read the maps service's answer") from error
        miles = (Decimal(route.distanceMeters) / METERS_PER_MILE).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP
        )
        return Route(miles=miles, minutes=math.ceil(seconds / 60))
