"""Read CSV exports robustly: encoding, BOM, delimiter, quotes and blank lines."""

import csv
import io
from dataclasses import dataclass

FALLBACK_ENCODING = "cp1252"
SUPPORTED_DELIMITERS = (";", ",")


@dataclass(frozen=True)
class CsvRow:
    """The fields of one data line, with its line number in the file (header = line 1)."""

    line_number: int
    fields: list[str]


@dataclass(frozen=True)
class CsvContent:
    """Header and data rows of a CSV file."""

    header: list[str]
    rows: list[CsvRow]


def read_csv(content: bytes) -> CsvContent:
    """Decode and parse a CSV file. Raises ValueError if it has no header."""
    lines = csv.reader(io.StringIO(decode(content)), delimiter=detect_delimiter(content))
    header: list[str] | None = None
    rows: list[CsvRow] = []
    for fields in lines:
        if not any(value.strip() for value in fields):
            continue
        if header is None:
            header = [value.strip() for value in fields]
        else:
            rows.append(CsvRow(lines.line_num, [value.strip() for value in fields]))
    if header is None:
        raise ValueError("Het bestand is leeg.")
    return CsvContent(header, rows)


def decode(content: bytes) -> str:
    """Decode as UTF-8 (with or without BOM), falling back to Windows-1252."""
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode(FALLBACK_ENCODING)


def detect_delimiter(content: bytes) -> str:
    """The supported delimiter that occurs most often in the first line."""
    first_line = content.split(b"\n", 1)[0]
    return max(SUPPORTED_DELIMITERS, key=lambda delimiter: first_line.count(delimiter.encode()))


def to_record(header: list[str], row: CsvRow) -> dict[str, str]:
    """Combine a row with the header. Raises ValueError if the column count differs."""
    if len(row.fields) != len(header):
        raise ValueError(f"Verwacht {len(header)} kolommen, gevonden {len(row.fields)}.")
    return dict(zip(column_names(header), row.fields, strict=True))


def column_names(header: list[str]) -> list[str]:
    """The header with a unique name for every unnamed column.

    DEGIRO puts currency and amount in two columns of which only the first has a name:
    "Mutatie", "" becomes "Mutatie", "Mutatie (vervolg)". An unnamed first column is "Kolom 1".
    """
    names: list[str] = []
    for position, name in enumerate(header):
        if name:
            names.append(name)
        elif names:
            names.append(f"{names[-1]} (vervolg)")
        else:
            names.append(f"Kolom {position + 1}")
    return names
