import json
from pathlib import Path
import pytest

from database.loader import load_norm_cards_json
from norm_importer import NormDocDocument, UnsafeNormDocumentError, adapt_norm_doc_for_calc_engine
from norm_importer.schema import (
    ApplicabilityConditions,
    AxisCondition,
    NormCard,
    SourceFormat,
    SourceMetadata,
    TableGrid,
)

def test_day7_json_schema_generation_and_spec_files():
    """P2-07: проверка актуальности автогенерируемой JSON Schema и наличия документации поставки."""
    schema_dict = NormDocDocument.model_json_schema()
    assert schema_dict["title"] == "NormDocDocument"
    assert "cards" in schema_dict["properties"]
    assert "source_metadata" in schema_dict["properties"]

    spec_path = Path("JSON_SCHEMA_SPEC.md")
    req_path = Path("requirements.txt")
    assert spec_path.exists(), "Отсутствует обязательный файл JSON_SCHEMA_SPEC.md"
    assert req_path.exists(), "Отсутствует обязательный файл requirements.txt"

def test_day7_loader_and_calc_engine_uses_imported_values(tmp_path: Path):
    """P2-05 & P2-08: загрузка JSON контракта Приложения А через database.loader и расчёт по импортированным данным."""
    from calc_engine.cbnt_auto_filter import _lookup_k36

    imported_doc = NormDocDocument(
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
                card_title="Карта 36. Импортированное точение",
                applicability_conditions=ApplicabilityConditions(operation_type="Точение"),
                calculation_formula="Ttbl",
                table_grid=TableGrid(
                    row_param_name="diameter_d_mm",
                    row_condition=AxisCondition.UP_TO,
                    col_param_name="length_l_mm",
                    col_condition=AxisCondition.UP_TO,
                    rows_range=[30.0, 60.0],
                    cols_range=[2.0, 5.0],
                    values_matrix=[
                        [0.33, 0.44],
                        [0.55, 0.66],
                    ],
                ),
            )
        ],
    )

    json_file = tmp_path / "imported_karta36.json"
    imported_doc.to_json_file(str(json_file))

    loaded_db = load_norm_cards_json(json_file)
    assert "karta36" in loaded_db
    # Проверяем, что расчёт возвращает импортированное значение 0.33, а не штатное из базы
    assert _lookup_k36(loaded_db, 25, 1.5, 1) == 0.33
