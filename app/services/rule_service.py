"""Label rules: a saved search plus a label or tag.

A rule with a label gives it to matching transactions that have no label yet; it never
replaces a label. A rule with a tag adds the tag to every matching transaction. Rules run
in the order they were made, so with two label rules for one transaction the oldest wins.

Rules run on the transactions of every new import, and on all transactions when the user
asks for it. What a rule gives gets source "rule". A rule never removes anything, so a
tag or label the user removed by hand comes back only when the rules are applied to
everything.
"""

from dataclasses import dataclass, replace

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session, joinedload

from app.db.filter_json import filter_from_json, filter_to_json
from app.db.models import LabelRule, Transaction, TransactionTag
from app.db.queries import TransactionFilter, filter_conditions
from app.services.label_service import add_tag_where, require_label, set_label_where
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
    """All rules, grouped by label or tag name, with their current number of matches."""
    query = select(LabelRule).options(joinedload(LabelRule.label)).order_by(LabelRule.id)
    rules = sorted(session.scalars(query), key=lambda rule: rule.label.name.lower())
    overviews = []
    for rule in rules:
        search = filter_from_json(rule.filter_json)
        overviews.append(RuleOverview(rule, search, calculate_totals(session, search).count))
    return overviews


def create_rule(session: Session, label_id: int, search: TransactionFilter) -> LabelRule:
    """Save the search as a rule for the label or tag."""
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
    """Remove the rule; what it already gave stays."""
    session.delete(require_rule(session, rule_id))
    session.commit()


def apply_rule(session: Session, rule_id: int) -> int:
    """Apply one rule (active or not) to all transactions. Returns how many it gave."""
    added = apply(session, require_rule(session, rule_id), [])
    session.commit()
    return added


def apply_active_rules(session: Session, batch_id: int | None = None) -> int:
    """Apply every active rule, to one import batch or to all transactions (no commit).

    Returns the number of labels and tags given.
    """
    only_batch = [Transaction.import_batch_id == batch_id] if batch_id is not None else []
    active = select(LabelRule).where(LabelRule.is_active.is_(True)).order_by(LabelRule.id)
    rules = session.scalars(active.options(joinedload(LabelRule.label)))
    return sum(apply(session, rule, only_batch) for rule in rules)


def apply(session: Session, rule: LabelRule, extra: list[ColumnElement[bool]]) -> int:
    """Give the rule's tag, or its label (only to transactions without one)."""
    conditions = [*filter_conditions(filter_from_json(rule.filter_json)), *extra]
    if rule.label.is_tag:
        return add_tag_where(session, conditions, rule.label_id, SOURCE_RULE)
    return set_label_where(session, conditions, rule.label_id, SOURCE_RULE, only_unlabeled=True)


def rule_label_count(session: Session, batch_id: int) -> int:
    """How many labels and tags the rules gave to the transactions of an import."""
    in_batch = Transaction.import_batch_id == batch_id
    labels = select(func.count(Transaction.id)).where(
        in_batch, Transaction.label_id.is_not(None), Transaction.label_source == SOURCE_RULE
    )
    tags = (
        select(func.count())
        .select_from(TransactionTag)
        .join(Transaction, Transaction.id == TransactionTag.transaction_id)
        .where(in_batch, TransactionTag.source == SOURCE_RULE)
    )
    return (session.scalar(labels) or 0) + (session.scalar(tags) or 0)
