"""Label rules: a saved search plus a label. Every matching transaction gets the label.

Rules run on the transactions of every new import, and on all transactions when the user
asks for it. Links made by a rule get source "rule". A rule never removes a label, so a
label the user removed by hand comes back only when the rules are applied to everything.
"""

from dataclasses import dataclass, replace

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session, joinedload

from app.db.filter_json import filter_from_json, filter_to_json
from app.db.models import LabelRule, Transaction, TransactionLabel
from app.db.queries import TransactionFilter, filter_conditions
from app.services.label_service import add_label_where, require_label
from app.services.search_service import calculate_totals

SOURCE_RULE = "rule"


class RuleError(ValueError):
    """Invalid rule; the message is shown to the user."""


@dataclass(frozen=True)
class RuleOverview:
    """A rule with its search and how many transactions it matches now."""

    rule: LabelRule
    search: TransactionFilter
    match_count: int


def rule_overviews(session: Session) -> list[RuleOverview]:
    """All rules, grouped by label name, with their current number of matches."""
    query = select(LabelRule).options(joinedload(LabelRule.label)).order_by(LabelRule.id)
    rules = sorted(session.scalars(query), key=lambda rule: rule.label.name.lower())
    overviews = []
    for rule in rules:
        search = filter_from_json(rule.filter_json)
        overviews.append(RuleOverview(rule, search, calculate_totals(session, search).count))
    return overviews


def create_rule(session: Session, label_id: int, search: TransactionFilter) -> LabelRule:
    """Save the search as a rule for the label."""
    require_label(session, label_id)
    filter_json = filter_to_json(validated_search(search))
    if find_rule(session, label_id, filter_json) is not None:
        raise RuleError("Deze regel bestaat al.")
    rule = LabelRule(label_id=label_id, filter_json=filter_json)
    session.add(rule)
    session.commit()
    return rule


def validated_search(search: TransactionFilter) -> TransactionFilter:
    """The search, if it is usable as a rule."""
    if search.transaction_ids:
        raise RuleError(
            "Een regel kan niet uit aangevinkte transacties bestaan, alleen uit een zoekopdracht."
        )
    if replace(search, include_transfers=True) == TransactionFilter():
        raise RuleError("Een regel zonder zoekcriteria zou alle transacties labelen.")
    return search


def find_rule(session: Session, label_id: int, filter_json: str) -> LabelRule | None:
    """An existing rule with the same label and search."""
    query = select(LabelRule).where(
        LabelRule.label_id == label_id, LabelRule.filter_json == filter_json
    )
    return session.scalar(query)


def require_rule(session: Session, rule_id: int) -> LabelRule:
    """The rule with this id; raises RuleError if it does not exist."""
    rule = session.get(LabelRule, rule_id)
    if rule is None:
        raise RuleError("Deze regel bestaat niet (meer).")
    return rule


def set_rule_active(session: Session, rule_id: int, is_active: bool) -> None:
    """Switch a rule on or off; a rule that is off does nothing."""
    require_rule(session, rule_id).is_active = is_active
    session.commit()


def delete_rule(session: Session, rule_id: int) -> None:
    """Remove the rule; labels it already gave stay."""
    session.delete(require_rule(session, rule_id))
    session.commit()


def apply_rule(session: Session, rule_id: int) -> int:
    """Apply one rule (active or not) to all transactions. Returns the labels added."""
    added = apply(session, require_rule(session, rule_id), [])
    session.commit()
    return added


def apply_active_rules(session: Session, batch_id: int | None = None) -> int:
    """Apply every active rule, to one import batch or to all transactions (no commit).

    Returns the number of labels added.
    """
    only_batch = [Transaction.import_batch_id == batch_id] if batch_id is not None else []
    rules = session.scalars(select(LabelRule).where(LabelRule.is_active.is_(True)))
    return sum(apply(session, rule, only_batch) for rule in rules)


def apply(session: Session, rule: LabelRule, extra: list[ColumnElement[bool]]) -> int:
    """Give the rule's label to the matching transactions."""
    conditions = [*filter_conditions(filter_from_json(rule.filter_json)), *extra]
    return add_label_where(session, conditions, rule.label_id, SOURCE_RULE)


def rule_label_count(session: Session, batch_id: int) -> int:
    """How many labels the rules gave to the transactions of an import."""
    query = (
        select(func.count())
        .select_from(TransactionLabel)
        .join(Transaction, Transaction.id == TransactionLabel.transaction_id)
        .where(Transaction.import_batch_id == batch_id, TransactionLabel.source == SOURCE_RULE)
    )
    return session.scalar(query) or 0
