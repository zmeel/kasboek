"""Tests for reading CSV files."""

import pytest

from app.importers.csv_reading import CsvRow, read_csv, to_record


def test_reads_semicolon_file_with_quotes() -> None:
    content = read_csv(b'"A";"B"\n"1";"x;y"\n')
    assert content.header == ["A", "B"]
    assert content.rows == [CsvRow(2, ["1", "x;y"])]


def test_strips_utf8_bom_and_handles_crlf() -> None:
    content = read_csv('﻿"A";"B"\r\n"1";"2"\r\n'.encode())
    assert content.header == ["A", "B"]
    assert content.rows[0].fields == ["1", "2"]


def test_falls_back_to_windows_1252() -> None:
    content = read_csv('"Naam"\n"Café"\n'.encode("cp1252"))
    assert content.rows[0].fields == ["Café"]


def test_detects_comma_delimiter() -> None:
    assert read_csv(b"A,B\n1,2\n").header == ["A", "B"]


def test_skips_blank_lines_and_keeps_line_numbers() -> None:
    content = read_csv(b'"A"\n\n"1"\n  \n"2"\n')
    assert [row.line_number for row in content.rows] == [3, 5]


def test_trims_whitespace_around_values() -> None:
    assert read_csv(b'" A ";"B"\n" 1 ";"2 "\n').rows[0].fields == ["1", "2"]


def test_empty_file_is_rejected() -> None:
    with pytest.raises(ValueError, match="leeg"):
        read_csv(b"\n\n")


def test_to_record_rejects_wrong_column_count() -> None:
    with pytest.raises(ValueError, match="Verwacht 2 kolommen, gevonden 1"):
        to_record(["A", "B"], CsvRow(2, ["1"]))
