import copy
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from contextvars import Context

from database.loader import (
    load_norm_cards_json,
    load_turning_db,
    use_imported_turning_db,
)
from norm_importer import NormDocDocument
from norm_importer.schema import (
    ApplicabilityConditions,
    AxisCondition,
    NormCard,
    SourceFormat,
    SourceMetadata,
    TableGrid,
)


def _build_karta36_doc(first_cell_value: float) -> NormDocDocument:
    """Создаёт валидный документ контракта Приложения А для карты №36 (D/L)."""
    return NormDocDocument(
        source_metadata=SourceMetadata(
            source_file="imported_karta36.docx",
            source_format=SourceFormat.DOCX,
            extraction_method="python-docx",
            requires_manual_review=False,
            warnings=[],
        ),
        cards=[
            NormCard(
                card_id="IMP_CARD_36",
                card_title="Карта 36. Точение наружное",
                applicability_conditions=ApplicabilityConditions(operation_type="Точение"),
                calculation_formula="Ttbl",
                result_unit="min",
                table_grid=TableGrid(
                    row_param_name="diameter_d_mm",
                    row_condition=AxisCondition.UP_TO,
                    col_param_name="length_l_mm",
                    col_condition=AxisCondition.UP_TO,
                    rows_range=[30.0, 60.0, 120.0],
                    cols_range=[20.0, 50.0, 100.0, 200.0],
                    values_matrix=[
                        [first_cell_value, 0.44, 0.55, 0.70],
                        [0.55, 0.66, 0.80, 0.95],
                        [0.75, 0.90, 1.10, 1.35],
                    ],
                ),
            )
        ],
    )


def test_day7_json_schema_generation_and_spec_files():
    """P2-07: проверка актуальности JSON Schema и наличия документации поставки."""
    schema_dict = NormDocDocument.model_json_schema()
    assert schema_dict["title"] == "NormDocDocument"
    assert "cards" in schema_dict["properties"]
    assert "source_metadata" in schema_dict["properties"]

    schema_file = Path("norm_importer/normdoc_schema.json")
    assert json.loads(schema_file.read_text(encoding="utf-8")) == schema_dict
    assert Path("JSON_SCHEMA_SPEC.md").exists()
    assert Path("requirements.txt").exists()


def test_day7_import_from_parent_directory(tmp_path: Path):
    """Пункт 1: запуск из родительского каталога (ingro_dfm.database.loader) на JSON конвертера возвращает karta36."""
    repo_dir = Path(__file__).resolve().parent.parent
    parent_dir = repo_dir.parent

    json_file = tmp_path / "parent_cwd_karta36.json"
    _build_karta36_doc(0.33).to_json_file(str(json_file))

    code = (
        "import json, sys; "
        "from ingro_dfm.database.loader import load_norm_cards_json; "
        f"db = load_norm_cards_json(r'{json_file}'); "
        "assert 'karta36' in db, list(db.keys()); "
        "print(db['karta36']['rows'][0]['times']['20'])"
    )
    env = os.environ.copy()
    env["PYTHONPATH"] = str(parent_dir)

    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(parent_dir),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert float(proc.stdout.strip()) == 0.33


def test_day7_cache_invalidates_on_file_overwrite(tmp_path: Path):
    """Пункт 3: повторная загрузка после перезаписи JSON в одном процессе читает новое значение без clear_database_cache()."""
    json_file = tmp_path / "cached_karta36.json"

    # Запись v1: значение 0.33
    _build_karta36_doc(0.33).to_json_file(str(json_file))
    db1_a = load_norm_cards_json(json_file)
    db1_b = load_turning_db(custom_path=json_file)
    assert db1_a["karta36"]["rows"][0]["times"]["20"] == 0.33
    assert db1_b["karta36"]["rows"][0]["times"]["20"] == 0.33

    # Перезаписываем файл по тому же пути со значением 0.99
    time.sleep(0.02)
    _build_karta36_doc(0.99).to_json_file(str(json_file))

    db2_a = load_norm_cards_json(json_file)
    db2_b = load_turning_db(custom_path=json_file)
    assert db2_a["karta36"]["rows"][0]["times"]["20"] == 0.99
    assert db2_b["karta36"]["rows"][0]["times"]["20"] == 0.99


def test_imported_db_is_local_to_calculation(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("INGRO_IMPORTED_TURNING_DB", raising=False)
    default = load_turning_db()
    path = tmp_path / "imported.json"
    _build_karta36_doc(0.33).to_json_file(str(path))
    with use_imported_turning_db(path):
        assert load_turning_db()["karta36"]["rows"][0]["times"]["20"] == 0.33
        assert Context().run(load_turning_db) == default
        with use_imported_turning_db(None):
            assert load_turning_db() == default
        assert load_turning_db() != default
    assert load_turning_db() == default


def _write_full_turning_bundle(out_path: Path, base_turning: dict, override_k36_value: float | None = None) -> Path:
    """Формирует полный комплект токарных карт в контракте Приложения А (karta36, karta41, karta43, karta58)."""
    cards: list[NormCard] = []
    for key, card_num, title in [
        ("karta36", "36", "Карта 36. Точение наружное"),
        ("karta41", "41", "Карта 41. Подрезание торцов"),
        ("karta43", "43", "Карта 43. Растачивание"),
        ("karta58", "58", "Карта 58. Нарезание резьбы"),
    ]:
        rows_src = base_turning[key]["rows"]
        unique_rows = []
        seen_d: set[float] = set()
        for r in rows_src:
            d_val = float(r["D_max"])
            if d_val not in seen_d:
                seen_d.add(d_val)
                unique_rows.append(r)

        rows_range = [float(r["D_max"]) for r in unique_rows]
        col_keys = list(unique_rows[0]["times"].keys())
        cols_range = [float(k) for k in col_keys]
        matrix = [[float(r["times"][ck]) for ck in col_keys] for r in unique_rows]

        if key == "karta36" and override_k36_value is not None:
            for r_i in range(len(matrix)):
                for c_i in range(len(matrix[r_i])):
                    matrix[r_i][c_i] = override_k36_value

        cards.append(
            NormCard(
                card_id=f"IMP_CARD_{card_num}",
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

    doc = NormDocDocument(
        source_metadata=SourceMetadata(
            source_file=out_path.name,
            source_format=SourceFormat.XLSX,
            extraction_method="normdoc2json.spreadsheets",
            requires_manual_review=False,
            warnings=[],
        ),
        cards=cards,
    )
    doc.to_json_file(str(out_path))
    return out_path


def test_day7_shaft_calculation_uses_imported_cards_and_reacts_to_cell_change(tmp_path: Path):
    """Пункт 2 (P2-05): штатный расчёт тестового вала через load_turning_db() использует импорт и реагирует на правку."""
    from calc_engine import cbnt_auto_filter
    from cad_addons.nx_addon.nx_brep_extractor import NXBRepExtractor
    from core_schema.part_passport import GeometryType
    from tests.fixtures.cad_snapshots import build_shaft_coupling_snapshot_dict

    snapshot = tmp_path / "shaft.json"
    snapshot.write_text(json.dumps(build_shaft_coupling_snapshot_dict(), ensure_ascii=False), encoding="utf-8")
    passport = NXBRepExtractor().extract_passport(snapshot_json_path=snapshot)
    element = next(e for e in passport.elements if e.geometry_type == GeometryType.CYLINDER_EXT)

    # Эталонный расчёт по штатной базе (в минутах)
    base_turning = copy.deepcopy(load_turning_db())
    baseline_res = cbnt_auto_filter.estimate_element_cbnt(passport, element)
    baseline_min = round(float(baseline_res.total_card_time_min), 4)
    assert baseline_min == 12.1716  # эталонная норма элемента вала, мин

    # 1. Импортированный комплект без изменения значений (ожидается совпадение с эталоном 12.1716 мин)
    bundle_path = tmp_path / "imported_turning_bundle.json"
    _write_full_turning_bundle(bundle_path, base_turning, override_k36_value=None)

    with use_imported_turning_db(bundle_path):
        imported_res_1 = cbnt_auto_filter.estimate_element_cbnt(passport, element)
        imported_min_1 = round(float(imported_res_1.total_card_time_min), 4)
    assert imported_min_1 == 12.1716  # совпадение с эталоном, мин

    # 2. Изменяем нормативы в импортированной karta36 на 2.00 мин/проход и перезаписываем тот же JSON
    time.sleep(0.02)
    _write_full_turning_bundle(bundle_path, base_turning, override_k36_value=2.0)

    with use_imported_turning_db(bundle_path):
        imported_res_2 = cbnt_auto_filter.estimate_element_cbnt(passport, element)
        imported_min_2 = round(float(imported_res_2.total_card_time_min), 4)

    # Расчёт использует импортированные значения, а не штатную базу (норма изменилась)
    print(f"imported_min_1={imported_min_1} min, imported_min_2={imported_min_2} min")
    assert imported_min_2 != imported_min_1
    assert imported_min_2 > imported_min_1
