"""A search described in Dutch words, for example in the list of label rules."""

from collections.abc import Iterable
from dataclasses import dataclass

from app.db.queries import Direction, TransactionFilter
from app.money import format_amount
from app.web.templating import WEEKDAY_ABBREVIATIONS, format_date

DIRECTION_WORDS = {Direction.IN: "alleen inkomsten", Direction.OUT: "alleen uitgaven"}


@dataclass(frozen=True)
class Names:
    """Names of labels, tags and accounts by id."""

    labels: dict[int, str]
    accounts: dict[int, str]

    def label_list(self, label_ids: Iterable[int], joiner: str) -> str:
        """For example "Boodschappen of Horeca"."""
        return joiner.join(self.labels.get(label_id, "?") for label_id in label_ids)

    def account_list(self, account_ids: Iterable[int]) -> str:
        """For example "Betaal of Sparen"."""
        return " of ".join(self.accounts.get(account_id, "?") for account_id in account_ids)


def describe_filter(search: TransactionFilter, names: Names) -> list[str]:
    """One short phrase per part of the search."""
    return [*text_phrases(search), *label_phrases(search, names), *other_phrases(search, names)]


def text_phrases(search: TransactionFilter) -> list[str]:
    """Search words, counterparty, period and amount range."""
    phrases = []
    if search.text:
        phrases.append(f"zoekt “{search.text}”")
    if search.counterparty:
        phrases.append(f"tegenpartij {search.counterparty}")
    if search.counterparty_account:
        phrases.append(f"tegenrekening {search.counterparty_account}")
    if search.date_from:
        phrases.append(f"vanaf {format_date(search.date_from)}")
    if search.date_to:
        phrases.append(f"t/m {format_date(search.date_to)}")
    if search.amount_min_cents is not None:
        phrases.append(f"bedrag vanaf {format_amount(search.amount_min_cents)}")
    if search.amount_max_cents is not None:
        phrases.append(f"bedrag t/m {format_amount(search.amount_max_cents)}")
    return phrases


def label_phrases(search: TransactionFilter, names: Names) -> list[str]:
    """Which labels and tags the transactions must (not) have."""
    phrases = []
    if search.labels_any:
        phrases.append("met label " + names.label_list(search.labels_any, " of "))
    if search.labels_none:
        phrases.append("zonder label " + names.label_list(search.labels_none, " of "))
    if search.unlabeled:
        phrases.append("nog zonder label")
    if search.tags_any:
        phrases.append("met tag " + names.label_list(search.tags_any, " of "))
    if search.tags_all:
        phrases.append("met alle tags " + names.label_list(search.tags_all, ", "))
    if search.tags_none:
        phrases.append("zonder tag " + names.label_list(search.tags_none, " of "))
    return phrases


def other_phrases(search: TransactionFilter, names: Names) -> list[str]:
    """Direction, accounts, types, weekdays and transfers."""
    phrases = []
    if search.direction is not None:
        phrases.append(DIRECTION_WORDS[search.direction])
    if search.account_ids:
        phrases.append("rekening " + names.account_list(search.account_ids))
    if search.transaction_types:
        phrases.append("soort " + " of ".join(search.transaction_types))
    if search.weekdays:
        phrases.append("op " + ", ".join(WEEKDAY_ABBREVIATIONS[day - 1] for day in search.weekdays))
    if not search.include_transfers:
        phrases.append("zonder interne overboekingen")
    return phrases
