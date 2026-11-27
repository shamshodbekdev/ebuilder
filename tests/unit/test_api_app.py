from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

from ebuilder import __version__
from ebuilder.config import AppSettings, Environment, Settings
from ebuilder.di import build_container
from ebuilder.presentation.api.app import create_app

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(build_container(settings), settings)

    boom = APIRouter()

    @boom.get("/boom")
    async def _boom() -> None:
        raise RuntimeError("secret internals")

    app.include_router(boom)
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def test_liveness(client: TestClient) -> None:
    resp = client.get("/health/live")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "version": __version__}


def test_request_id_is_generated(client: TestClient) -> None:
    resp = client.get("/health/live")
    assert len(resp.headers["x-request-id"]) == 32


def test_valid_upstream_request_id_is_propagated(client: TestClient) -> None:
    resp = client.get("/health/live", headers={"X-Request-ID": "nginx-abc.123"})
    assert resp.headers["x-request-id"] == "nginx-abc.123"


def test_malicious_request_id_is_replaced(client: TestClient) -> None:
    resp = client.get("/health/live", headers={"X-Request-ID": "x\nfake=log line"})
    assert resp.headers["x-request-id"] != "x\nfake=log line"


def test_unhandled_errors_do_not_leak_details(client: TestClient) -> None:
    resp = client.get("/boom")
    assert resp.status_code == 500
    assert resp.json() == {"detail": "internal_error"}
    assert "secret internals" not in resp.text


def test_docs_disabled_in_production(settings: Settings) -> None:
    prod = settings.model_copy(update={"app": AppSettings(env=Environment.PRODUCTION)})
    with TestClient(create_app(build_container(prod), prod)) as c:
        assert c.get("/docs").status_code == 404
        assert c.get("/openapi.json").status_code == 404
