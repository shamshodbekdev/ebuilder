"""Apply database migrations (``ebuilder-migrate``), run once before the API starts."""

from __future__ import annotations

import sys

from alembic import command
from alembic.config import Config

from ebuilder.infrastructure.observability.logging import configure_logging

SCRIPT_LOCATION = "ebuilder.infrastructure.db:migrations"


def alembic_config() -> Config:
    """Programmatic config: works from the installed wheel, so no alembic.ini is needed."""
    cfg = Config()
    cfg.set_main_option("script_location", SCRIPT_LOCATION)
    return cfg


def run() -> None:
    args = sys.argv[1:] or ["upgrade", "head"]
    configure_logging(level="INFO", json=not sys.stdout.isatty())
    cfg = alembic_config()
    match args:
        case ["upgrade", revision]:
            command.upgrade(cfg, revision)
        case ["downgrade", revision]:
            command.downgrade(cfg, revision)
        case ["current"]:
            command.current(cfg, verbose=True)
        case ["revision", message]:
            command.revision(cfg, message=message, autogenerate=True)
        case _:
            sys.exit(
                "usage: ebuilder-migrate "
                "[upgrade <rev> | downgrade <rev> | current | revision <msg>]"
            )
