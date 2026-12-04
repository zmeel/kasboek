"""Tests for the transaction pages, per-transaction labels and bulk labelling."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Label, Transaction, TransactionLabel
from app.web.templating import asset_version
from tests.factories import attach, make_account, make_label, make_transaction

HTMX = {"HX-Request": "true"}


def seed(session: Session) -> list[Transaction]:
    """Three groceries and one salary."""
    rows = [make_transaction(session, description=f"ALBERT HEIJN {n}") for n in range(3)]
    rows.append(make_transaction(session, description="Salaris", amount_cents=300000))
    session.commit()
    return rows


def label_count(session: Session, name: str) -> int:
    """Number of transactions with the named label."""
    session.expire_all()
    query = select(TransactionLabel).join(Label).where(Label.name == name)
    return len(session.scalars(query).all())


def test_list_shows_results_and_totals(client: TestClient, session: Session) -> None:
    seed(session)
    response = client.get("/transacties")
    assert response.status_code == 200
    assert "ALBERT HEIJN 0" in response.text
    assert "€ 3.000,00" in response.text


def test_search_filters_the_list(client: TestClient, session: Session) -> None:
    seed(session)
    response = client.get("/transacties", params={"q": "salaris"})
    assert "Salaris" in response.text
    assert "ALBERT HEIJN" not in response.text


def test_invalid_filter_input_is_reported(client: TestClient, session: Session) -> None:
    seed(session)
    response = client.get("/transacties", params={"min": "veel"})
    assert "Ongeldig bedrag: veel" in response.text


def test_bulk_add_to_all_results(client: TestClient, session: Session) -> None:
    seed(session)
    form = {"actie": "toevoegen", "label_name": "Boodschappen", "filter_query": "q=heijn"}
    confirm = client.post("/transacties/bulk", data=form)
    assert "toevoegen aan de 3 gevonden transacties" in confirm.text
    assert "→ <strong>3</strong> transacties" in confirm.text
    assert "(nieuw label)" in confirm.text
    done = client.post("/transacties/bulk/uitvoeren", data=form)
    assert "Label &#39;Boodschappen&#39; is toegevoegd aan 3 transacties." in done.text
    assert label_count(session, "Boodschappen") == 3


def test_bulk_on_selected_rows_only(client: TestClient, session: Session) -> None:
    rows = seed(session)
    form = {"actie": "toevoegen", "label_name": "Eén", "scope": "geselecteerd", "id": [rows[0].id]}
    client.post("/transacties/bulk/uitvoeren", data=form)
    assert label_count(session, "Eén") == 1


def test_bulk_remove(client: TestClient, session: Session) -> None:
    rows = seed(session)
    label = make_label(session, "Eten")
    for row in rows:
        attach(session, row, label)
    session.commit()
    form = {"actie": "verwijderen", "label_name": "eten", "filter_query": "q=salaris"}
    client.post("/transacties/bulk/uitvoeren", data=form)
    assert label_count(session, "Eten") == 3


def test_bulk_errors(client: TestClient, session: Session) -> None:
    seed(session)
    no_label = client.post("/transacties/bulk", data={"actie": "toevoegen", "label_name": ""})
    assert "Vul een label in." in no_label.text
    no_rows = {"actie": "toevoegen", "label_name": "X", "scope": "geselecteerd"}
    assert "geen transacties aangevinkt" in client.post("/transacties/bulk", data=no_rows).text
    unknown = {"actie": "verwijderen", "label_name": "Bestaat niet"}
    assert "Dat label bestaat niet" in client.post("/transacties/bulk", data=unknown).text


def test_detail_page_and_404(client: TestClient, session: Session) -> None:
    rows = seed(session)
    assert "Originele regel" in client.get(f"/transacties/{rows[0].id}").text
    assert client.get("/transacties/9999").status_code == 404


def test_add_and_remove_label_with_htmx(client: TestClient, session: Session) -> None:
    rows = seed(session)
    url = f"/transacties/{rows[0].id}/labels"
    added = client.post(url, data={"label_name": "Weekend"}, headers=HTMX)
    assert 'id="labels"' in added.text
    assert "Weekend" in added.text
    label = session.scalar(select(Label).where(Label.name == "Weekend"))
    assert label is not None
    removed = client.post(f"{url}/{label.id}/verwijderen", headers=HTMX)
    assert "Nog geen labels." in removed.text


def test_add_label_without_htmx_redirects_to_detail(client: TestClient, session: Session) -> None:
    rows = seed(session)
    response = client.post(f"/transacties/{rows[0].id}/labels", data={"label_name": "X"})
    assert response.url.path == f"/transacties/{rows[0].id}"


def test_toggle_internal_transfer(client: TestClient, session: Session) -> None:
    rows = seed(session)
    response = client.post(f"/transacties/{rows[0].id}/overboeking", data={"is_internal": "true"})
    assert "overboeking tussen eigen rekeningen" in response.text
    assert "handmatig ingesteld" in response.text


def test_stylesheet_url_changes_with_its_content(client: TestClient) -> None:
    page = client.get("/transacties")
    assert f"/static/app.css?v={asset_version()}" in page.text
    assert len(asset_version()) == 10


def test_all_choice_lists_are_selects(client: TestClient, session: Session) -> None:
    make_account(session, "NL00TEST0000000002")
    make_transaction(session, transaction_type="Incasso")
    session.commit()
    page = client.get("/transacties?rekening=1")
    for name in ("rekening", "label", "niet_label", "soort"):
        assert f'<select name="{name}" multiple' in page.text
    assert '<option value="1" selected>' in page.text
