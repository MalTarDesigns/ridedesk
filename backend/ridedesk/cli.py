"""Admin commands. Run with `python -m ridedesk.cli <command> --help`.

The password comes from RIDEDESK_OWNER_PASSWORD when set (for scripts and CI),
otherwise from a prompt, so it never appears in shell history.
"""

import argparse
import getpass
import os
import re
import sys
from collections.abc import Sequence

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from ridedesk.auth import create_owner, normalize_email
from ridedesk.models import Business, Owner
from ridedesk.settings import Settings, get_settings

MIN_PASSWORD_LENGTH = 12
DEMO_SLUG = "demo"
# A shape check only (something@domain.tld, no spaces). Typos are caught when
# the owner tries to log in, not here.
EMAIL_SHAPE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class CliError(Exception):
    pass


def _password() -> str:
    password = os.environ.get("RIDEDESK_OWNER_PASSWORD") or getpass.getpass("Owner password: ")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise CliError(f"The password must be at least {MIN_PASSWORD_LENGTH} characters")
    return password


def _add_owner(session: Session, business: Business, email: str) -> None:
    if not EMAIL_SHAPE.fullmatch(email.strip()):
        raise CliError(f"'{email}' is not a valid email address")
    if session.scalars(select(Owner).where(Owner.business_id == business.id)).first():
        raise CliError(f"Business '{business.slug}' already has an owner")
    if session.scalars(select(Owner).where(Owner.email == normalize_email(email))).first():
        raise CliError(f"{email} already owns a business; each owner logs in to one")
    create_owner(session, business, email, _password())


def create_owner_command(session: Session, slug: str, email: str) -> str:
    business = session.scalars(select(Business).where(Business.slug == slug)).first()
    if business is None:
        raise CliError(f"No business with slug '{slug}'")
    _add_owner(session, business, email)
    return f"Created the owner {email} for '{slug}'"


def seed_demo_command(session: Session, email: str, vertical: str) -> str:
    """A demo business and its owner, for local development and the e2e test."""
    business = session.scalars(select(Business).where(Business.slug == DEMO_SLUG)).first()
    if business is None:
        business = Business(
            slug=DEMO_SLUG,
            name="Demo Rides",
            timezone="America/New_York",
            vertical=vertical,
        )
        session.add(business)
        session.flush()
    if session.scalars(select(Owner).where(Owner.business_id == business.id)).first():
        return "The demo business already has an owner"
    _add_owner(session, business, email)
    return f"Seeded the demo business, owner {email}"


def main(argv: Sequence[str] | None = None, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ridedesk.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create-owner", help="Create the owner account for a business")
    create.add_argument("--business", required=True, help="The business slug")
    create.add_argument("--email", required=True)
    seed = commands.add_parser("seed-demo", help="Create a demo business and owner")
    seed.add_argument("--email", default="owner@example.com")
    # Required: the core never names a vertical, so the caller picks one.
    seed.add_argument("--vertical", required=True, help="Name of a verticals/<name>.yaml file")
    args = parser.parse_args(argv)

    engine = create_engine((settings or get_settings()).database_url)
    try:
        with Session(engine) as session:
            if args.command == "create-owner":
                message = create_owner_command(session, args.business, args.email)
            else:
                message = seed_demo_command(session, args.email, args.vertical)
            session.commit()
    except CliError as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        engine.dispose()
    print(message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
