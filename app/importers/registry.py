"""All known importers, and detection of the right one from a file's header."""

from app.importers.base import Importer
from app.importers.degiro_account import DegiroAccountImporter
from app.importers.ing_checking import IngCheckingImporter
from app.importers.ing_savings import IngSavingsImporter

IMPORTERS: list[Importer] = [
    IngCheckingImporter(),
    IngSavingsImporter(),
    DegiroAccountImporter(),
]


class UnknownFormatError(ValueError):
    """No (or more than one) importer recognises the file."""


def detect_importer(header: list[str]) -> Importer:
    """The single importer that recognises this header."""
    matching = [importer for importer in IMPORTERS if importer.matches(header)]
    if not matching:
        raise UnknownFormatError("Onbekend bestandsformaat: de kolommen worden niet herkend.")
    if len(matching) > 1:
        names = ", ".join(importer.display_name for importer in matching)
        raise UnknownFormatError(f"Bestandsformaat is niet eenduidig ({names}).")
    return matching[0]


def importer_by_name(name: str) -> Importer | None:
    """Look up an importer by its unique name."""
    return next((importer for importer in IMPORTERS if importer.name == name), None)
