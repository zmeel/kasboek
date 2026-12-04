"""Tests for the transaction pages, per-transaction label and tags, and bulk labelling."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import KIND_TAG, Label, Transaction, TransactionTag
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
    query = (
        select(Transaction).join(Label, Label.id == Transaction.label_id).where(Label.name == name)
    )
    return len(session.scalars(query).all())


def tag_count(session: Session, name: str) -> int:
    """Number of transactions with the named tag."""
    session.expire_all()
    query = select(TransactionTag).join(Label).where(Label.name == name)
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


def test_bulk_label_all_results(client: TestClient, session: Session) -> None:
    seed(session)
    form = {"actie": "label_geven", "label_name": "Boodschappen", "filter_query": "q=heijn"}
    confirm = client.post("/transacties/bulk", data=form)
    assert "geven aan de 3 gevonden transacties" in confirm.text
    assert "<strong>3</strong> transacties krijgen dit label" in confirm.text
    assert "(nieuw label)" in confirm.text
    done = client.post("/transacties/bulk/uitvoeren", data=form)
    assert "Label &#39;Boodschappen&#39; gegeven aan 3 transacties." in done.text
    assert label_count(session, "Boodschappen") == 3


def test_bulk_label_says_how_many_labels_are_replaced(client: TestClient, session: Session) -> None:
    rows = seed(session)
    attach(session, rows[0], make_label(session, "Weekend"))
    session.commit()
    form = {"actie": "label_geven", "label_name": "Boodschappen", "filter_query": "q=heijn"}
    confirm = client.post("/transacties/bulk", data=form)
    assert "<strong>1</strong> nu een ander label hebben; dat wordt vervangen" in confirm.text


def test_bulk_on_selected_rows_only(client: TestClient, session: Session) -> None:
    rows = seed(session)
    form = {
        "actie": "label_geven",
        "label_name": "Eén",
        "scope": "geselecteerd",
        "id": [rows[0].id],
    }
    client.post("/transacties/bulk/uitvoeren", data=form)
    assert label_count(session, "Eén") == 1


def test_bulk_clear_label(client: TestClient, session: Session) -> None:
    rows = seed(session)
    label = make_label(session, "Eten")
    for row in rows:
        attach(session, row, label)
    session.commit()
    form = {"actie": "label_weghalen", "filter_query": "q=salaris"}
    confirm = client.post("/transacties/bulk", data=form)
    assert "<strong>1</strong> transactie heeft een label" in confirm.text
    done = client.post("/transacties/bulk/uitvoeren", data=form)
    assert "Het label is weggehaald van 1 transacties." in done.text
    assert label_count(session, "Eten") == 3


def test_bulk_add_and_remove_tags(client: TestClient, session: Session) -> None:
    seed(session)
    form = {"actie": "tags_toevoegen", "tag_names": "Vakantie, Zakelijk", "filter_query": "q=heijn"}
    confirm = client.post("/transacties/bulk", data=form)
    assert confirm.text.count("(nieuwe tag)") == 2
    done = client.post("/transacties/bulk/uitvoeren", data=form)
    assert (
        "Tags &#39;Vakantie&#39; en &#39;Zakelijk&#39; toegevoegd aan 3 transacties." in done.text
    )
    assert (tag_count(session, "Vakantie"), tag_count(session, "Zakelijk")) == (3, 3)
    removal = {"actie": "tags_verwijderen", "tag_names": "zakelijk", "filter_query": "q=heijn"}
    client.post("/transacties/bulk/uitvoeren", data=removal)
    assert (tag_count(session, "Vakantie"), tag_count(session, "Zakelijk")) == (3, 0)


def test_bulk_errors(client: TestClient, session: Session) -> None:
    seed(session)
    make_label(session, "Vakantie", kind=KIND_TAG)
    session.commit()
    no_label = client.post("/transacties/bulk", data={"actie": "label_geven", "label_name": ""})
    assert "Vul een label in." in no_label.text
    no_rows = {"actie": "label_geven", "label_name": "X", "scope": "geselecteerd"}
    assert "geen transacties aangevinkt" in client.post("/transacties/bulk", data=no_rows).text
    unknown = {"actie": "tags_verwijderen", "tag_names": "Bestaat niet"}
    assert "Die tag bestaat niet" in client.post("/transacties/bulk", data=unknown).text
    tag_as_label = {"actie": "label_geven", "label_name": "vakantie"}
    assert "Dat is een tag, geen label." in client.post("/transacties/bulk", data=tag_as_label).text


def test_detail_page_and_404(client: TestClient, session: Session) -> None:
    rows = seed(session)
    assert "Originele regel" in client.get(f"/transacties/{rows[0].id}").text
    assert client.get("/transacties/9999").status_code == 404


def test_give_replace_and_clear_label_with_htmx(client: TestClient, session: Session) -> None:
    rows = seed(session)
    url = f"/transacties/{rows[0].id}/label"
    client.post(url, data={"label_name": "Weekend"}, headers=HTMX)
    replaced = client.post(url, data={"label_name": "Boodschappen"}, headers=HTMX)
    assert 'id="labels"' in replaced.text
    assert (label_count(session, "Weekend"), label_count(session, "Boodschappen")) == (0, 1)
    cleared = client.post(f"{url}/weghalen", headers=HTMX)
    assert "Nog geen label." in cleared.text


def test_add_and_remove_tag_with_htmx(client: TestClient, session: Session) -> None:
    rows = seed(session)
    url = f"/transacties/{rows[0].id}/tags"
    added = client.post(url, data={"tag_name": "Vakantie"}, headers=HTMX)
    assert "Vakantie" in added.text
    tag = session.scalar(select(Label).where(Label.name == "Vakantie"))
    assert tag is not None and tag.is_tag
    removed = client.post(f"{url}/{tag.id}/verwijderen", headers=HTMX)
    assert "Geen tags." in removed.text


def test_a_label_name_cannot_be_used_as_tag(client: TestClient, session: Session) -> None:
    rows = seed(session)
    make_label(session, "Eten")
    session.commit()
    response = client.post(
        f"/transacties/{rows[0].id}/tags", data={"tag_name": "eten"}, headers=HTMX
    )
    assert "&#39;Eten&#39; is een label, geen tag." in response.text


def test_label_without_htmx_redirects_to_detail(client: TestClient, session: Session) -> None:
    rows = seed(session)
    response = client.post(f"/transacties/{rows[0].id}/label", data={"label_name": "X"})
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
    make_label(session, "Vakantie", kind=KIND_TAG)
    session.commit()
    page = client.get("/transacties?rekening=1")
    for name in ("rekening", "label", "niet_label", "tag", "niet_tag", "soort"):
        assert f'<select name="{name}" multiple' in page.text
    assert '<option value="1" selected>' in page.text


def test_label_filter_includes_sublabels(client: TestClient, session: Session) -> None:
    rows = seed(session)
    home = make_label(session, "Wonen")
    attach(session, rows[0], make_label(session, "Huur", parent=home))
    attach(session, rows[1], home)
    session.commit()
    page = client.get(f"/transacties?label={home.id}")
    assert "ALBERT HEIJN 0" in page.text and "ALBERT HEIJN 1" in page.text
    assert "ALBERT HEIJN 2" not in page.text
