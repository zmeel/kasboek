"""Tests for the label management pages."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Label
from tests.factories import attach, make_label, make_transaction


def label_names(session: Session) -> set[str]:
    """Names of all labels."""
    session.expire_all()
    return set(session.scalars(select(Label.name)))


def test_create_label(client: TestClient, session: Session) -> None:
    response = client.post("/labels", data={"name": "Wonen", "color": "#336699"})
    assert "Het label is aangemaakt." in response.text
    assert label_names(session) == {"Wonen"}


def test_duplicate_name_shows_error(client: TestClient, session: Session) -> None:
    client.post("/labels", data={"name": "Wonen"})
    response = client.post("/labels", data={"name": "wonen"})
    assert response.status_code == 400
    assert "Er bestaat al een label" in response.text


def test_list_shows_counts_and_totals(client: TestClient, session: Session) -> None:
    label = make_label(session, "Huur")
    attach(session, make_transaction(session, amount_cents=-95000), label)
    session.commit()
    response = client.get("/labels")
    assert f'href="/transacties?label={label.id}">1</a>' in response.text
    assert "-€ 950,00" in response.text


def test_rename_label(client: TestClient, session: Session) -> None:
    label = make_label(session, "Eten")
    session.commit()
    client.post(f"/labels/{label.id}", data={"name": "Boodschappen", "color": "#888888"})
    assert label_names(session) == {"Boodschappen"}


def test_invalid_parent_shows_error_on_edit_page(client: TestClient, session: Session) -> None:
    label = make_label(session, "Eten")
    session.commit()
    form = {"name": "Eten", "parent_id": str(label.id)}
    response = client.post(f"/labels/{label.id}", data=form)
    assert response.status_code == 400
    assert "niet onder zichzelf" in response.text


def test_merge_labels(client: TestClient, session: Session) -> None:
    source, target = make_label(session, "AH"), make_label(session, "Boodschappen")
    session.commit()
    response = client.post(f"/labels/{source.id}/samenvoegen", data={"target_id": target.id})
    assert "De labels zijn samengevoegd." in response.text
    assert label_names(session) == {"Boodschappen"}


def test_delete_label(client: TestClient, session: Session) -> None:
    label = make_label(session, "Weg")
    session.commit()
    response = client.post(f"/labels/{label.id}/verwijderen")
    assert "Het label is verwijderd." in response.text
    assert label_names(session) == set()


def test_unknown_label_gives_404(client: TestClient) -> None:
    assert client.get("/labels/999").status_code == 404
