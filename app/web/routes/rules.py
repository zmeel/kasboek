"""Label rules page: list, apply, switch on/off and delete. Rules are made from a search
on the transaction page (bulk labelling, "also save as rule")."""

from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.services.label_service import label_overviews, tag_overviews
from app.services.rule_service import (
    RuleError,
    RuleOverview,
    apply_active_rules,
    apply_rule,
    delete_rule,
    rule_overviews,
    set_rule_active,
)
from app.services.search_service import list_accounts
from app.web.dependencies import DbSession
from app.web.filter_description import Names, describe_filter
from app.web.filter_params import params_from_filter
from app.web.templating import templates

router = APIRouter(prefix="/regels")

HTTP_SEE_OTHER = 303
MESSAGES = {
    "toegepast": "De regels hebben {count} labels en tags gegeven.",
    "regel_toegepast": "De regel heeft {count} labels of tags gegeven.",
    "aan": "De regel staat aan.",
    "uit": "De regel staat uit.",
    "verwijderd": "De regel is verwijderd; wat hij al gaf blijft staan.",
    "onbekend": "Deze regel bestaat niet (meer).",
}


@router.get("", response_class=HTMLResponse)
def rules_page(
    request: Request, session: DbSession, melding: str = "", aantal: int = 0
) -> HTMLResponse:
    """All rules with a description of their search and the current number of matches."""
    names = filter_names(session)
    rows = [rule_row(overview, names) for overview in rule_overviews(session)]
    notice = MESSAGES.get(melding, "").format(count=aantal) or None
    context = {"rows": rows, "notice": notice}
    return templates.TemplateResponse(request, "rules.html", context)


def filter_names(session: Session) -> Names:
    """Label paths, tag names and account names for describing searches."""
    overviews = [*label_overviews(session), *tag_overviews(session)]
    labels = {item.label.id: item.path for item in overviews}
    accounts = {account.id: account.display_name for account in list_accounts(session)}
    return Names(labels, accounts)


def rule_row(overview: RuleOverview, names: Names) -> dict[str, object]:
    """What the page shows of one rule."""
    return {
        "overview": overview,
        "description": describe_filter(overview.search, names),
        "link": "/transacties?" + urlencode(params_from_filter(overview.search)),
    }


@router.post("/toepassen")
def apply_all(session: DbSession) -> RedirectResponse:
    """Apply every active rule to all transactions."""
    added = apply_active_rules(session)
    session.commit()
    return back("toegepast", added)


@router.post("/{rule_id}/toepassen")
def apply_one(session: DbSession, rule_id: int) -> RedirectResponse:
    """Apply one rule to all transactions."""
    try:
        return back("regel_toegepast", apply_rule(session, rule_id))
    except RuleError:
        return back("onbekend")


@router.post("/{rule_id}/actief")
def switch_rule(
    session: DbSession, rule_id: int, is_active: Annotated[bool, Form()]
) -> RedirectResponse:
    """Switch a rule on or off."""
    try:
        set_rule_active(session, rule_id, is_active)
    except RuleError:
        return back("onbekend")
    return back("aan" if is_active else "uit")


@router.post("/{rule_id}/verwijderen")
def remove_rule(session: DbSession, rule_id: int) -> RedirectResponse:
    """Delete a rule."""
    try:
        delete_rule(session, rule_id)
    except RuleError:
        return back("onbekend")
    return back("verwijderd")


def back(message: str, count: int = 0) -> RedirectResponse:
    """Redirect to the rules page with a message."""
    query = urlencode({"melding": message, "aantal": count})
    return RedirectResponse(f"/regels?{query}", status_code=HTTP_SEE_OTHER)
