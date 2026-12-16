"""Проверки аудита a25fc70. Запускать явно через pytest до устранения ошибок."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from cad_addons.nx_addon.nx_brep_extractor import NXBRepExtractor
from calc_engine import cbnt_auto_filter as engine
from core_schema.part_passport import GeometryType
from database.loader import load_norm_cards_json, use_imported_turning_db
from norm_importer.cli import app
from tests.fixtures.cad_snapshots import build_shaft_coupling_snapshot_dict

SAMPLES = Path(__file__).with_name("samples")


def _convert(name, tmp_path):
    source = SAMPLES / name
    assert source.is_file(), source
    output = tmp_path / source.with_suffix(".json").name
    result = CliRunner().invoke(app, ["-i", str(source), "-o", str(output), "--strict"])
    assert result.exception is None or isinstance(result.exception, SystemExit), result.exception
    assert result.exit_code in (0, 1), result.output
    return result.exit_code, output


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _shaft(path):
    snapshot = path.parent / "shaft.json"
    snapshot.write_text(json.dumps(build_shaft_coupling_snapshot_dict()), encoding="utf-8")
    passport = NXBRepExtractor().extract_passport(snapshot_json_path=snapshot)
    element = next(e for e in passport.elements if e.geometry_type == GeometryType.CYLINDER_EXT)
    with use_imported_turning_db(path):
        return engine.estimate_element_cbnt(passport, element).total_card_time_min


@pytest.mark.parametrize("name, expected", [("control", 15.2145), ("change", 23.9085)])
def test_positive(tmp_path, name, expected):
    status, path = _convert(name + ".xlsx", tmp_path)
    assert status == 0
    assert _shaft(path) == pytest.approx(expected, abs=0.00005)


@pytest.mark.parametrize("name", ["wrong_unit", "wrong_material", "wrong_operation", "depth_axis"])
def test_incompatible_source_stops_before_time(tmp_path, name):
    status, path = _convert(name + ".xlsx", tmp_path)
    if not path.exists():
        assert status != 0
        return
    with pytest.raises(ValueError):
        _shaft(path)


@pytest.mark.parametrize(
    "name", ["version", "warnings", "bool_axis", "title_conflict", "review_true", "rule"]
)
def test_reject_invalid_contract(name):
    with pytest.raises(ValueError):
        load_norm_cards_json(SAMPLES / (name + ".json"))


def test_filename_cannot_choose_card(tmp_path):
    status, path = _convert("karta41.xlsx", tmp_path)
    if status == 0:
        assert list(load_norm_cards_json(path)) == ["karta36"]
    elif path.exists():
        with pytest.raises(ValueError):
            load_norm_cards_json(path)


def test_both_tables_or_warning(tmp_path):
    status, path = _convert("two.xlsx", tmp_path)
    doc = _read(path)
    if status:
        assert doc["source_metadata"]["requires_manual_review"]
        assert doc["source_metadata"]["warnings"]
    else:
        assert [c["table_grid"]["values_matrix"][0][0] for c in doc["cards"]] == [0.9, 7.0]


def test_unique_ids_or_refusal(tmp_path):
    status, path = _convert("duplicate.xlsx", tmp_path)
    if status == 0:
        ids = [c["card_id"] for c in _read(path)["cards"]]
        assert len(set(ids)) == len(ids) == 2
    elif path.exists():
        assert _read(path)["source_metadata"]["requires_manual_review"]


def test_skip_non_normative_sheet(tmp_path):
    _, path = _convert("passport.xlsx", tmp_path)
    matrices = [c["table_grid"]["values_matrix"] for c in _read(path)["cards"]]
    assert matrices == [[[0.9, 1.3], [1.1, 1.5]]]


def test_negative_time(tmp_path):
    status, path = _convert("negative.xlsx", tmp_path)
    if not path.exists():
        assert status != 0
        return
    with pytest.raises(ValueError):
        load_norm_cards_json(path)


@pytest.mark.parametrize("diameter, length", [(60.01, 50), (60, 50.01)])
def test_no_extrapolation(tmp_path, diameter, length):
    _, path = _convert("base.xlsx", tmp_path)
    db = load_norm_cards_json(path)
    assert engine._lookup_k36(db, 60, 50, 1) == 1.5
    with pytest.raises(ValueError):
        engine._lookup_k36(db, diameter, length, 1)


def test_second_page_failure(tmp_path, monkeypatch):
    import normdoc2json.pdf as pdf

    read_page = pdf._read_page

    def fail(page, number, kind):
        if number == 2:
            raise ValueError("simulated failure")
        return read_page(page, number, kind)

    monkeypatch.setattr(pdf, "_read_page", fail)
    status, path = _convert("failure.pdf", tmp_path)
    assert status == 1
    doc = _read(path)
    assert len(doc["cards"]) == 1
    assert doc["source_metadata"]["warnings"]
    assert doc["source_metadata"]["requires_manual_review"]
    with pytest.raises(ValueError):
        load_norm_cards_json(path)
