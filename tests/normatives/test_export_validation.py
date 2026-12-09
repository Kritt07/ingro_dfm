"""Check the final-JSON oracle independently of expensive OCR."""
import json

import pytest

from .test_export import validate_export


def write_document(tmp_path, *, number=16, matrix=None):
    data = {
        'schema_version': '1.0',
        'source_metadata': {'source_file': 'input.pdf', 'source_format': 'pdf_scanned',
                            'extraction_method': 'test', 'requires_manual_review': False,
                            'warnings': []},
        'cards': [{'card_id': f'BOOK_CARD_{number:02d}_P1_T1',
                   'card_title': f'Карта {number}',
                   'applicability_conditions': {'operation_type': 'Фрезерование'},
                   'calculation_formula': 'Ttbl', 'result_unit': 'min',
                   'table_grid': {'row_param_name': 'size', 'rows_range': [1, 2],
                                  'cols_range': [10, 20],
                                  'values_matrix': matrix or [[1, 2], [3, 4]]},
                   'notes_and_coefficients': []}]}
    path = tmp_path / 'output.json'
    path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    return path, data


def test_final_json_matches_manual_fragment(tmp_path):
    path, _ = write_document(tmp_path)
    metrics, errors = validate_export(path, {'card_number': 16, 'numeric_rows': [[1, 2], [3, 4]]})
    assert not errors
    assert (metrics['numeric_correct'], metrics['numeric_total']) == (4, 4)


def test_empty_card_fails_even_alongside_valid_card(tmp_path):
    path, data = write_document(tmp_path)
    empty = json.loads(json.dumps(data['cards'][0]))
    empty['card_id'] = 'EMPTY_CARD_02'
    empty['table_grid']['values_matrix'] = [[None, None], [None, None]]
    data['cards'].append(empty)
    path.write_text(json.dumps(data), encoding='utf-8')
    _, errors = validate_export(path, {})
    assert errors == ['empty numeric matrix: EMPTY_CARD_02']


def test_wrong_card_cannot_borrow_numbers_from_another_card(tmp_path):
    path, _ = write_document(tmp_path, number=1)
    metrics, errors = validate_export(path, {'card_number': 16, 'numeric_rows': [[1, 2], [3, 4]]})
    assert errors
    assert metrics['numeric_correct'] == 0


def test_nulls_are_counted_as_numeric_errors(tmp_path):
    path, _ = write_document(tmp_path, matrix=[[None, 2], [3, 4]])
    metrics, errors = validate_export(path, {'numeric_rows': [[1, 2], [3, 4]]})
    assert errors
    assert (metrics['numeric_correct'], metrics['numeric_total']) == (3, 4)


def test_duplicate_ids_and_lost_tables_fail(tmp_path):
    path, data = write_document(tmp_path)
    data['cards'].append(data['cards'][0])
    data['source_metadata']['warnings'] = ['Table 2: semantic conversion failed: invalid matrix']
    path.write_text(json.dumps(data), encoding='utf-8')
    _, errors = validate_export(path, {})
    assert len(errors) == 3


def test_invalid_matrix_dimensions_fail(tmp_path):
    path, _ = write_document(tmp_path, matrix=[[1], [2]])
    with pytest.raises(ValueError):
        validate_export(path, {})
