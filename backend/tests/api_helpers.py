"""An app wired to a test vertical, with helpers to set up and inspect businesses."""

import uuid
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from ridedesk.adapters.maps import MapsError, Route
from ridedesk.auth import create_owner
from ridedesk.config.loader import save_overrides
from ridedesk.messages import booking_number
from ridedesk.models import Booking, Business, Message
from tests.factories import minimal_config

TEST_VERTICAL = "api_vertical"
TIMEZONE = "America/New_York"
OWNER_PASSWORD = "a long owner password"  # noqa: S105  (a test fixture, not a secret)


def api_config() -> dict[str, Any]:
    """The factory config with a full booking form and a second vehicle class."""
    data = minimal_config()
    data["vehicle_classes"].append({"key": "suv", "label": "SUV", "passengers": 6, "luggage": 6})
    data["pricing"]["base_fare"]["suv"] = "80.00"
    data["pricing"]["hourly"]["rate"]["suv"] = "95.00"
    data["pricing"]["airport_flat_rates"] = [
        {"airport": "JFK", "vehicle_class": "sedan", "amount": "120.00"}
    ]
    data["form_fields"] = [
        {"key": "name", "label": "Name", "type": "text", "required": True},
        {"key": "email", "label": "Email", "type": "email", "required": True},
        {"key": "pickup", "label": "Pickup", "type": "address", "required": True},
        {"key": "dropoff", "label": "Drop-off", "type": "address"},
        {"key": "pickup_at", "label": "When", "type": "datetime", "required": True},
        {"key": "passengers", "label": "Passengers", "type": "number", "required": True},
        {
            "key": "vehicle_class",
            "label": "Vehicle",
            "type": "select",
            "required": True,
            "options": ["sedan", "suv"],
        },
        {"key": "hours", "label": "Hours", "type": "number"},
        {"key": "airport", "label": "Airport", "type": "select", "options": ["JFK"]},
        {"key": "notes", "label": "Notes", "type": "textarea"},
    ]
    return data


def local_noon(days_ahead: int = 30, hour: int = 12, minute: int = 0) -> str:
    """A naive local time string, read in the business's timezone."""
    day = date.today() + timedelta(days=days_ahead)
    return f"{day.isoformat()}T{hour:02d}:{minute:02d}:00"


class NoRouteMaps:
    """A maps provider that always fails, as when the key is refused."""

    def distance(self, origin: str, destination: str) -> Route:
        raise MapsError("the maps service answered HTTP 403", status=403)


@dataclass
class Api:
    client: TestClient
    app: FastAPI
    engine: Engine
    verticals_dir: Path

    def business(
        self, vertical: str = TEST_VERTICAL, overrides: dict[str, Any] | None = None
    ) -> uuid.UUID:
        with Session(self.engine) as session:
            business = Business(
                slug=f"api-{uuid.uuid4().hex[:8]}",
                name="Test Rides",
                timezone=TIMEZONE,
                vertical=vertical,
            )
            session.add(business)
            session.flush()
            if overrides:
                save_overrides(session, business, overrides, self.verticals_dir)
            session.commit()
            return business.id

    def log_in_as_owner(self, business_id: uuid.UUID) -> None:
        """Create the business's owner and log the client in as them."""
        email = f"owner-{uuid.uuid4().hex[:8]}@example.com"
        with Session(self.engine) as session:
            create_owner(session, session.get_one(Business, business_id), email, OWNER_PASSWORD)
            session.commit()
        response = self.client.post(
            "/v1/auth/login", json={"email": email, "password": OWNER_PASSWORD}
        )
        assert response.status_code == 204

    def without_routes(self) -> None:
        self.app.state.adapters = replace(self.app.state.adapters, maps=NoRouteMaps())

    def requested_id(self, business_id: uuid.UUID, response: Any) -> str:
        """The id of the booking a customer's receipt names. Customers get only a
        booking number back, so tests that act on the booking look it up."""
        assert response.status_code == 201, response.text
        number = response.json()["booking_number"]
        [booking] = [b for b in self.bookings(business_id) if booking_number(b) == number]
        return str(booking.id)

    def bookings(self, business_id: uuid.UUID) -> list[Booking]:
        with Session(self.engine) as session:
            rows = session.scalars(select(Booking).where(Booking.business_id == business_id))
            return list(rows)

    def messages(self, business_id: uuid.UUID) -> list[Message]:
        with Session(self.engine) as session:
            rows = session.scalars(select(Message).where(Message.business_id == business_id))
            return list(rows)
