"""Day 5 checks on real single-page PDF exports from book 2."""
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
def test_page44_decimal_time(tmp_path):
    grid, warnings = export_page(tmp_path, 44)
    reference = Path(__file__).with_name("diagnostics") / "reference.json"
    card = json.loads(reference.read_text(encoding="utf-8"))["b2_p0044"]
    expected_row, = [row for row in card["rows"] if row[:2] == [100, 3]]
    length_index = card["axis"].index(75)
    expected = expected_row[2 + length_index]
    assert expected == 0.9

    # The current grid duplicates the diameter before depth. Keep the same
    # length offset relative to depth when that extra column is removed.
    matches = []
    for diameter, row in zip(grid["rows_range"], grid["values_matrix"], strict=True):
        if diameter != 100:
            continue
        depth_index = 1 if row[0] == diameter else 0
        if row[depth_index] == 3:
            assert row[depth_index + 1 + card["axis"].index(100)] == 1
            matches.append(row[depth_index + 1 + length_index])
    assert len(matches) == 1, f"Expected one row for D=100, t=3, found {len(matches)}"
    assert matches[0] == expected, (
        f"Book 2, page 44, D=100, t=3, L=75: expected {expected} min, got {matches[0]} min"
    )
    assert_warning(warnings, expected)


@pytest.mark.normatives_ocr
def test_page48_decimal_times(tmp_path):
    grid, warnings = export_page(tmp_path, 48)
    reference = Path(__file__).with_name("diagnostics") / "reference.json"
    card = json.loads(reference.read_text(encoding="utf-8"))["b2_p0048"]
    assert grid["rows_range"] == [r[0] for r in card["rows"]]
    for row, expected in zip(grid["values_matrix"], card["rows"], strict=True):
        assert row[0] == expected[1] == 1
        assert len(row) == len(card["axis"]) + 1
        for value, target in zip(row[1:], expected[2:], strict=True):
            if target is None or float(target).is_integer():
                assert value == target
    for length, expected in [(150, 2.9), (200, 3.3), (300, 4.4)]:
        assert grid["values_matrix"][grid["rows_range"].index(125)][1 + card["axis"].index(length)] == expected
        assert_warning(warnings, expected)
