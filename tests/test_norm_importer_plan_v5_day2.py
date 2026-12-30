import copy
import json
from pathlib import Path
import openpyxl
from typer.testing import CliRunner

from calc_engine import cbnt_auto_filter
from cad_addons.nx_addon.nx_brep_extractor import NXBRepExtractor
from core_schema.part_passport import GeometryType
from database.loader import load_turning_db, use_imported_turning_db
from norm_importer.cli import app
from norm_importer.header_parser import parse_card_header
from norm_importer.schema import NormDocDocument
from tests.fixtures.cad_snapshots import build_shaft_coupling_snapshot_dict

runner = CliRunner()


def test_day2_plan_v5_header_grouping_and_schema_compatibility():
    """День 2 (25 дек.): разделение шапки карты на логические группы и обратная совместимость схемы."""
    parsed = parse_card_header(
        [
            "Карта 43. Точение наружное чистовое, Ra 2,5, 9...8 квалитет, 3<L/D<=10",
            "Тип производства: Единичное и мелкосерийное",
            "Оборудование: Токарно-винторезные станки",
            "Материал: Сталь 170...210 HB, резец Т15К6",
            "Формула: T = Ttbl * Ktv",
        ],
        fallback_stem="TOK_BOOK2",
        card_index=43,
    )

    groups = parsed.applicability.header_groups
    assert groups["card_identity"]["card_id"] == "TOK_BOOK2_CARD_43"
    assert groups["card_identity"]["card_number"] == "43"
    assert groups["process_and_production"]["operation_type"] == "Точение"
    assert groups["process_and_production"]["production_type"] == "Единичное и мелкосерийное"
    assert groups["workpiece_material"]["material_group"] == "Сталь 170...210 HB"
    assert groups["workpiece_material"]["hardness"] == "170...210 HB"
    assert "токарно-винторезные станки" in groups["machine_and_tooling"]["equipment_filter"].lower()
    assert groups["machine_and_tooling"]["tool_material"] == "Т15К6"
    assert groups["accuracy_and_geometry"]["roughness_ra"] == "2.5"
    assert groups["accuracy_and_geometry"]["it_grade"] == "9...8"
    assert groups["accuracy_and_geometry"]["ld_ratio"] == "3<L/D<=10"

    raw_dict = json.loads(
        NormDocDocument(
            source_metadata={
                "source_file": "legacy.xlsx",
                "source_format": "xlsx",
                "extraction_method": "openpyxl",
            },
            cards=[
                {
                    "card_id": "LEGACY_01",
                    "card_title": "Карта 01",
                    "applicability_conditions": {"operation_type": "Точение"},
                    "calculation_formula": "Ttbl",
                    "table_grid": {
                        "row_param_name": "diameter_d_mm",
                        "col_param_name": "length_l_mm",
                        "rows_range": [20.0],
                        "cols_range": [50.0],
                        "values_matrix": [[0.45]],
                    },
                }
            ],
        ).model_dump_json()
    )
    del raw_dict["cards"][0]["applicability_conditions"]["header_groups"]
    restored = NormDocDocument.model_validate(raw_dict)
    assert restored.cards[0].applicability_conditions.header_groups == {}


def test_day2_plan_v5_cli_to_core_end_to_end_vs_manual_calculation(tmp_path: Path):
    """День 2 (25 дек.): сквозной прогон реального документа (XLSX -> CLI -> JSON -> Ядро) и сверка с ручным эталоном."""
    snapshot = tmp_path / "shaft.json"
    snapshot.write_text(json.dumps(build_shaft_coupling_snapshot_dict(), ensure_ascii=False), encoding="utf-8")
    passport = NXBRepExtractor().extract_passport(snapshot_json_path=snapshot)
    element = next(e for e in passport.elements if e.geometry_type == GeometryType.CYLINDER_EXT)

    # Ручной / эталонный расчёт по штатной таблице (12.1716 мин)
    base_turning = copy.deepcopy(load_turning_db())
    manual_expected_min = round(float(cbnt_auto_filter.estimate_element_cbnt(passport, element).total_card_time_min), 4)
    assert manual_expected_min == 12.1716

    # Создаём реальный многолистовой XLSX-документ с токарными картами 36, 41, 43, 58
    xlsx_path = tmp_path / "turning_book2_export.xlsx"
    wb = openpyxl.Workbook()
    wb.remove(wb.active)

    for key, num, title in [
        ("karta36", "36", "Карта 36 Точение наружное"),
        ("karta41", "41", "Карта 41 Подрезание торцов"),
        ("karta43", "43", "Карта 43 Растачивание"),
        ("karta58", "58", "Карта 58 Нарезание резьбы"),
    ]:
        ws = wb.create_sheet(title=title)
        rows_src = base_turning[key]["rows"]
        col_keys = list(rows_src[0]["times"].keys())

        ws.append(["Тип производства: Единичное и мелкосерийное; Материал: Сталь 170...210 HB; Резец Т15К6"])
        ws.append(["Формула: T = Ttbl"])
        ws.append(["Диаметр D, мм", "Длина обработки L, мм, до"] + [""] * (len(col_keys) - 1))
        ws.append(["Диаметр D, мм"] + [float(k) for k in col_keys])

        for r in rows_src:
            d_str = str(int(r["D_max"])) if float(r["D_max"]).is_integer() else str(r["D_max"])
            if "t_max" in r:
                t_str = str(int(r["t_max"])) if float(r["t_max"]).is_integer() else str(r["t_max"])
                row_label = f"{d_str} | {t_str}"
            else:
                row_label = float(r["D_max"])
            ws.append([row_label] + [float(r["times"][ck]) for ck in col_keys])

    wb.save(str(xlsx_path))

    json_out = tmp_path / "turning_book2_parsed.json"
    cli_res = runner.invoke(app, ["-i", str(xlsx_path), "-o", str(json_out)])
    assert cli_res.exit_code == 0, cli_res.output
    assert json_out.exists()

    parsed_doc = NormDocDocument.model_validate_json(json_out.read_text(encoding="utf-8"))
    assert len(parsed_doc.cards) == 4
    assert parsed_doc.cards[0].applicability_conditions.header_groups["workpiece_material"]["material_group"] == "Сталь 170...210 HB"

    with use_imported_turning_db(json_out):
        core_res = cbnt_auto_filter.estimate_element_cbnt(passport, element)
        core_min = round(float(core_res.total_card_time_min), 4)

    assert core_min == manual_expected_min == 12.1716
