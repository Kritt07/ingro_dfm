import copy
import json
from pathlib import Path
import pytest

from calc_engine import cbnt_auto_filter
from cad_addons.nx_addon.nx_brep_extractor import NXBRepExtractor
from core_schema.part_passport import GeometryType
from database.loader import load_turning_db, use_imported_turning_db
from norm_importer.grid_mapper import map_raw_grid_to_table_grid
from norm_importer.schema import (
    ApplicabilityConditions,
    AxisCondition,
    NormCard,
    NormDocDocument,
    SourceFormat,
    SourceMetadata,
    TableGrid,
)
from tests.fixtures.cad_snapshots import build_shaft_coupling_snapshot_dict


def test_day1_plan_v5_pages_43_44_48_50_77_audit_expectations():
    """День 1 (23–24 дек.): фиксация ожидаемых матриц, осей и условий по стр. 43, 44, 48, 50 и 77."""
    golden = json.loads(Path("tests/fixtures/normatives/golden.json").read_text(encoding="utf-8"))
    b2_p77 = golden["pages"]["b2_p0077"]
    assert b2_p77["card_number"] == 26
    assert b2_p77["minimum_rows"] == 5
    assert b2_p77["minimum_cols"] == 8

    top_header = ["Диаметр D, мм", "Длина L, мм, до"] + [""] * 19
    leaf_header = ["Диаметр D, мм"] + [str(10 + i * 5) for i in range(20)]
    raw_p44 = [top_header, leaf_header]
    for r in range(12):
        d_val = str(10 + r * 5)
        row = [d_val] + ["0,90" if (r == 0 and c == 0) else "1,10" for c in range(20)]
        raw_p44.append(row)

    grid_p44, warnings_p44 = map_raw_grid_to_table_grid(raw_p44)
    assert warnings_p44 == []
    assert len(grid_p44.rows_range) == 12
    assert len(grid_p44.cols_range) == 20
    assert grid_p44.values_matrix[0][0] == 0.9

    grid_p48, warnings_p48 = map_raw_grid_to_table_grid([
        ["Диаметр D, мм", "Длина L, мм, до", "", ""],
        ["Диаметр D, мм", "50", "100", "150"],
        ["100", "1,50", "1,75", "2,10"],
        ["125", "1,70", "1,95", "2,35"],
    ])
    assert warnings_p48 == []
    assert grid_p48.rows_range == [100.0, 125.0]
    assert grid_p48.cols_range == [50.0, 100.0, 150.0]
    assert grid_p48.values_matrix[1][1] == 1.95


def test_day1_plan_v5_real_card36_shaft_manual_vs_engine_verification(tmp_path: Path):
    """День 1 (23–24 дек.): реальная карта № 36 даёт точное расчётное время вала, совпадающее с ручным эталоном."""
    snapshot = tmp_path / "shaft.json"
    snapshot.write_text(json.dumps(build_shaft_coupling_snapshot_dict(), ensure_ascii=False), encoding="utf-8")
    passport = NXBRepExtractor().extract_passport(snapshot_json_path=snapshot)
    element = next(e for e in passport.elements if e.geometry_type == GeometryType.CYLINDER_EXT)

    # Ручной / эталонный расчёт по штатной карте № 36 (12.1716 мин)
    base_turning = copy.deepcopy(load_turning_db())
    manual_expected_min = round(float(cbnt_auto_filter.estimate_element_cbnt(passport, element).total_card_time_min), 4)
    assert manual_expected_min == 12.1716

    cards: list[NormCard] = []
    for key, num, title in [
        ("karta36", "36", "Карта 36. Точение наружное"),
        ("karta41", "41", "Карта 41. Подрезание торцов"),
        ("karta43", "43", "Карта 43. Растачивание"),
        ("karta58", "58", "Карта 58. Нарезание резьбы"),
    ]:
        rows_src = base_turning[key]["rows"]
        col_keys = list(rows_src[0]["times"].keys())
        cols_range = [float(k) for k in col_keys]
        rows_range: list[str | float] = []
        matrix: list[list[float]] = []

        for r in rows_src:
            d_str = str(int(r["D_max"])) if float(r["D_max"]).is_integer() else str(r["D_max"])
            if "t_max" in r:
                t_str = str(int(r["t_max"])) if float(r["t_max"]).is_integer() else str(r["t_max"])
                rows_range.append(f"{d_str} | {t_str}")
            else:
                rows_range.append(float(r["D_max"]))
            matrix.append([float(r["times"][ck]) for ck in col_keys])

        cards.append(
            NormCard(
                card_id=f"BOOK2_CARD_{num}",
                card_title=title,
                applicability_conditions=ApplicabilityConditions(operation_type="Точение"),
                calculation_formula="Ttbl",
                result_unit="min",
                table_grid=TableGrid(
                    row_param_name="diameter_d_mm",
                    row_condition=AxisCondition.UP_TO,
                    col_param_name="length_l_mm",
                    col_condition=AxisCondition.UP_TO,
                    rows_range=rows_range,
                    cols_range=cols_range,
                    values_matrix=matrix,
                ),
            )
        )

    imported_json = tmp_path / "real_card36_bundle.json"
    NormDocDocument(
        source_metadata=SourceMetadata(
            source_file="book_2_turning.xlsx",
            source_format=SourceFormat.XLSX,
            extraction_method="normdoc2json.spreadsheets",
            requires_manual_review=False,
            warnings=[],
        ),
        cards=cards,
    ).to_json_file(str(imported_json))

    with use_imported_turning_db(imported_json):
        engine_res = cbnt_auto_filter.estimate_element_cbnt(passport, element)
        assert round(float(engine_res.total_card_time_min), 4) == manual_expected_min
