"""Tests for the import pages."""

import re

from fastapi.testclient import TestClient

from app.config import BYTES_PER_MB
from tests.helpers import fixture_bytes

JAN_FEB = "ing_checking_jan_feb.csv"


def upload(client: TestClient, name: str, content: bytes) -> str:
    """Upload a file and return the preview page."""
    response = client.post("/importeren", files={"file": (name, content, "text/csv")})
    return response.text


def confirm_token(preview_html: str) -> str:
    """The confirmation token from a preview page."""
    match = re.search(r'name="token" value="([^"]+)"', preview_html)
    assert match is not None
    return match[1]


def test_import_page_shows_upload_form(client: TestClient) -> None:
    response = client.get("/importeren")
    assert response.status_code == 200
    assert 'type="file"' in response.text
    assert "Nog geen imports" in response.text


def test_upload_shows_preview_without_importing(client: TestClient) -> None:
    preview = upload(client, JAN_FEB, fixture_bytes(JAN_FEB))
    assert "ING betaalrekening" in preview
    assert "05-01-2026 t/m 15-02-2026" in preview
    assert "6 transacties importeren" in preview
    assert "Nog geen imports" in client.get("/importeren").text


def test_confirm_imports_and_shows_result(client: TestClient) -> None:
    token = confirm_token(upload(client, JAN_FEB, fixture_bytes(JAN_FEB)))
    response = client.post("/importeren/bevestigen", data={"token": token})
    assert response.status_code == 200
    assert "is geïmporteerd: 6 nieuw, 0 al aanwezig, 0 niet leesbaar" in response.text


def test_token_can_be_used_only_once(client: TestClient) -> None:
    token = confirm_token(upload(client, JAN_FEB, fixture_bytes(JAN_FEB)))
    client.post("/importeren/bevestigen", data={"token": token})
    response = client.post("/importeren/bevestigen", data={"token": token})
    assert response.status_code == 400
    assert "verlopen" in response.text


def test_preview_warns_when_file_was_imported_before(client: TestClient) -> None:
    token = confirm_token(upload(client, JAN_FEB, fixture_bytes(JAN_FEB)))
    client.post("/importeren/bevestigen", data={"token": token})
    assert "al eerder geïmporteerd" in upload(client, JAN_FEB, fixture_bytes(JAN_FEB))


def test_non_csv_file_is_refused(client: TestClient) -> None:
    assert "Alleen .csv-bestanden" in upload(client, "afschrift.pdf", b"%PDF")


def test_unknown_format_is_refused(client: TestClient) -> None:
    assert "Onbekend bestandsformaat" in upload(client, "x.csv", b'"A";"B"\n"1";"2"\n')


def test_too_large_file_is_refused(client: TestClient) -> None:
    too_large = b"x" * (10 * BYTES_PER_MB + 1)
    assert "groter dan 10 MB" in upload(client, "groot.csv", too_large)


def test_delete_import(client: TestClient) -> None:
    token = confirm_token(upload(client, JAN_FEB, fixture_bytes(JAN_FEB)))
    client.post("/importeren/bevestigen", data={"token": token})
    response = client.post("/importeren/1/verwijderen")
    assert "De import is verwijderd" in response.text
    assert "Nog geen imports" in response.text
