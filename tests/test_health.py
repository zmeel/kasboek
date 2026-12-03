"""Tests for the health check and the start page."""

from fastapi.testclient import TestClient


def test_health_reports_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_home_page_shows_empty_database(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "Er zijn nog geen transacties" in response.text


def test_static_stylesheet_is_served(client: TestClient) -> None:
    response = client.get("/static/app.css")
    assert response.status_code == 200
