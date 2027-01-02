"""Regression checks on real single-page PDF exports from book 2."""
import json
import logging
from pathlib import Path

import pytest

from norm_importer.cli import process_single_file
from .diagnostics.diagnose import extract_page


def export_page(tmp_path, number):
    source = extract_page(tmp_path, number, None)
    document = process_single_file(source, "rus+eng", False, logging.getLogger(__name__))
    output = tmp_path / "output.json"
    document.to_json_file(str(output))
    data = json.loads(output.read_text(encoding="utf-8"))
    assert data["source_metadata"]["requires_manual_review"]
    return data["cards"][0]["table_grid"], data["source_metadata"]["warnings"]


def assert_warning(warnings, value):
    # Each extracted fixture is a one-page PDF.
    assert any(w.startswith("Page 1:") and f": {value} bbox=(" in w for w in warnings)


@pytest.mark.normatives_ocr
@pytest.mark.parametrize("number", [43, 44, 48, 50, 77])
def test_numeric_export(tmp_path, number):
    grid, warnings = export_page(tmp_path, number)
    reference = Path(__file__).with_name("diagnostics") / "reference.json"
    card = json.loads(reference.read_text(encoding="utf-8"))[f"b2_p{number:04}"]
    assert len(grid["cols_range"]) == len(card["rows"][0]) - 1
    assert grid["rows_range"] == [r[0] for r in card["rows"]]
    matrix = grid["values_matrix"]
    # Include the first row, depths, whole minutes and every printed dash.
    for index, (row, expected) in enumerate(zip(matrix, card["rows"], strict=True)):
        values = expected[1:]
        if isinstance(values[0], str):
            values[0] = [float(bound) for bound in values[0].split("..")]
        assert row == values, f"Page {number}, row {index+1}, D={expected[0]}, t={expected[1]}"

    if number == 44:
        assert matrix[0][1 + card["axis"].index(75)] == 0.9
        assert any("Tilted grid aligned" in w for w in warnings)
        assert matrix[-1][1 + card["axis"].index(600)] == 14
        assert_warning(warnings, 14.0)
    elif number == 48:
        for length, expected in [(100, 1.95), (150, 2.9), (200, 3.3), (300, 4.4)]:
            assert matrix[grid["rows_range"].index(125)][1 + card["axis"].index(length)] == expected
            assert_warning(warnings, expected)
    elif number in (43, 77):
        assert any("Header-only subdivisions" in w for w in warnings)


@pytest.mark.normatives_ocr
def test_conical_turning_preserves_decimal_tail(tmp_path):
    """Book 2, PDF page 135, card 54. First row has six times in minutes."""
    grid, warnings = export_page(tmp_path, 135)
    assert grid["rows_range"][0] == 30
    assert grid["values_matrix"][0][:8] == [20, 5, 1, 1.1, 1.4, 1.5, 1.8, 1.9]
    for value in (1.8, 1.9):
        assert_warning(warnings, value)


@pytest.mark.normatives_ocr
def test_two_sheets_preserve_rows_and_page_ownership(tmp_path):
    """Card 10 spans two pages with different length columns."""
    import pymupdf

    path = tmp_path / "card10.pdf"
    with pymupdf.open() as pair:
        for number in (43, 44):
            folder = tmp_path / str(number)
            folder.mkdir()
            with pymupdf.open(extract_page(folder, number, None)) as page:
                pair.insert_pdf(page)
        pair.save(path)
    document = process_single_file(path, "rus+eng", False, logging.getLogger(__name__))
    assert len(document.cards) == 2
    reference = Path(__file__).with_name("diagnostics") / "reference.json"
    cards = json.loads(reference.read_text(encoding="utf-8"))
    for page, card in enumerate(document.cards, 1):
        assert f"_CARD_10_P{page}_T1" in card.card_id
        rows = cards[f"b2_p00{42+page}"]["rows"]
        assert card.table_grid.rows_range == [row[0] for row in rows]
        assert card.table_grid.values_matrix == [row[1:] for row in rows]
    assert document.source_metadata.requires_manual_review
