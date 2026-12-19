"""Tests for the protection against other websites: host check, origin check, upload size,
security headers, and templates without inline scripts."""

import re
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import BYTES_PER_MB, LOCAL_HOSTS, Settings, parse_allowed_hosts
from app.db.models import Label
from app.main import create_app
from tests.conftest import LOCAL_URL
from tests.factories import make_label

TEMPLATE_DIR = Path(__file__).parent.parent / "app" / "web" / "templates"
INLINE_HANDLER = re.compile(r"\son[a-z]+\s*=", re.IGNORECASE)
FOREIGN_SITE = "https://kwaadaardig.example"
DELETE_ALL_LABELS = "/beheer/labels-verwijderen"
CONFIRMED = {"bevestigd": "1"}


@pytest.fixture
def bare_client(db_path: Path) -> Iterator[TestClient]:
    """A client on an allowed host that sends no Origin header (like curl)."""
    with TestClient(create_app(Settings(db_path=db_path)), base_url=LOCAL_URL) as client:
        yield client


def label_count(session: Session) -> int:
    """Number of labels and tags in the database."""
    session.expire_all()
    return session.scalar(select(func.count()).select_from(Label)) or 0


def test_unknown_host_is_refused(client: TestClient) -> None:
    response = client.get("/beheer/backup", headers={"Host": "kwaadaardig.example:8765"})
    assert response.status_code == 400
    assert "sqlite" not in response.headers.get("content-type", "")


def test_local_hosts_are_allowed_with_any_port(db_path: Path) -> None:
    app = create_app(Settings(db_path=db_path))
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        assert client.get("/health").status_code == 200


def test_configured_host_is_allowed(db_path: Path) -> None:
    settings = Settings(db_path=db_path, allowed_hosts=parse_allowed_hosts("nas.local"))
    with TestClient(create_app(settings), base_url="http://nas.local:8765") as client:
        assert client.get("/").status_code == 200


def test_parse_allowed_hosts_always_keeps_the_local_names() -> None:
    assert parse_allowed_hosts("") == LOCAL_HOSTS
    assert parse_allowed_hosts(" NAS.local , 192.168.1.20,,localhost") == (
        *LOCAL_HOSTS,
        "nas.local",
        "192.168.1.20",
    )


def test_change_from_another_site_is_refused_and_not_done(
    client: TestClient, session: Session
) -> None:
    make_label(session, "Boodschappen")
    session.commit()
    response = client.post(DELETE_ALL_LABELS, data=CONFIRMED, headers={"Origin": FOREIGN_SITE})
    assert response.status_code == 403
    assert label_count(session) == 1


def test_change_from_another_port_is_refused(client: TestClient) -> None:
    response = client.post(
        DELETE_ALL_LABELS, data=CONFIRMED, headers={"Origin": f"{LOCAL_URL}:9999"}
    )
    assert response.status_code == 403


def test_change_from_kasboek_itself_is_done(client: TestClient, session: Session) -> None:
    make_label(session, "Boodschappen")
    session.commit()
    response = client.post(DELETE_ALL_LABELS, data=CONFIRMED, follow_redirects=False)
    assert response.status_code == 303
    assert label_count(session) == 0


def test_change_without_origin_or_fetch_site_is_refused(bare_client: TestClient) -> None:
    assert bare_client.post(DELETE_ALL_LABELS, data=CONFIRMED).status_code == 403


@pytest.mark.parametrize(("fetch_site", "status"), [("same-origin", 303), ("cross-site", 403)])
def test_without_origin_fetch_site_decides(
    bare_client: TestClient, fetch_site: str, status: int
) -> None:
    response = bare_client.post(
        DELETE_ALL_LABELS,
        data=CONFIRMED,
        headers={"Sec-Fetch-Site": fetch_site},
        follow_redirects=False,
    )
    assert response.status_code == status


@pytest.mark.parametrize(
    ("fetch_site", "status"), [("same-origin", 303), ("cross-site", 403), (None, 403)]
)
def test_with_hidden_origin_fetch_site_decides(
    client: TestClient, fetch_site: str | None, status: int
) -> None:
    headers = {"Origin": "null"} | ({"Sec-Fetch-Site": fetch_site} if fetch_site else {})
    response = client.post(
        DELETE_ALL_LABELS, data=CONFIRMED, headers=headers, follow_redirects=False
    )
    assert response.status_code == status


def test_reading_is_allowed_from_another_site(client: TestClient) -> None:
    assert client.get("/labels", headers={"Origin": FOREIGN_SITE}).status_code == 200


def test_too_large_upload_is_refused_before_it_is_read(db_path: Path) -> None:
    app = create_app(Settings(db_path=db_path, max_upload_bytes=0))
    with TestClient(app, base_url=LOCAL_URL, headers={"Origin": LOCAL_URL}) as client:
        response = client.post(
            "/importeren", files={"file": ("groot.csv", b"x" * (BYTES_PER_MB + 1))}
        )
    assert response.status_code == 413
    assert "te groot" in response.text


@pytest.mark.parametrize("path", ["/", "/health", "/static/app.css"])
def test_security_headers_are_on_every_response(client: TestClient, path: str) -> None:
    headers = client.get(path).headers
    assert "frame-ancestors 'none'" in headers["content-security-policy"]
    assert "default-src 'self'" in headers["content-security-policy"]
    assert headers["x-frame-options"] == "DENY"
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["referrer-policy"] == "same-origin"


def test_refusals_also_have_security_headers(client: TestClient) -> None:
    response = client.post(DELETE_ALL_LABELS, data=CONFIRMED, headers={"Origin": FOREIGN_SITE})
    assert response.headers["x-frame-options"] == "DENY"


def test_templates_have_no_inline_event_handlers() -> None:
    """The Content-Security-Policy blocks inline scripts; use app.js with data- attributes."""
    offenders = [
        path.name
        for path in TEMPLATE_DIR.rglob("*.html")
        if INLINE_HANDLER.search(path.read_text(encoding="utf-8"))
    ]
    assert offenders == []
