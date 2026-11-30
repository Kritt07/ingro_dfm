"""Actual extractors and local OCR through the batch CLI, without extractor mocks."""
from typer.testing import CliRunner
from norm_importer.cli import app, build_batch_output_path
from norm_importer.schema import NormDocDocument
from tests.day6_corpus import prepare_corpus


def test_control_corpus_through_cli(tmp_path):
    source, output = tmp_path / 'inputs', tmp_path / 'outputs'
    entries = prepare_corpus(source)
    result = CliRunner().invoke(app, ['-i', str(source), '-o', str(output)])
    assert result.exit_code == 0, result.output
    assert len(list(output.glob('*.json'))) == len(entries)
    for entry in entries:
        path = build_batch_output_path(source / entry['file'], source, output)
        data = path.read_bytes()
        assert not data.startswith(b'\xef\xbb\xbf')
        doc = NormDocDocument.model_validate_json(data)
        assert len(doc.cards) == entry['pages'], entry['file']
        for card in doc.cards:
            assert card.table_grid.values_matrix == entry['values_matrix'], entry['file']
        assert doc.source_metadata.extraction_method != 'router_integrated_stub'
