"""Failures must retain neighboring results and remain visible through the CLI."""
from pathlib import Path
import pymupdf
import pytest
from typer.testing import CliRunner
from norm_importer.cli import app, collect_input_files
from norm_importer.schema import NormDocDocument
from tests.test_ocr_real import sample


@pytest.mark.parametrize('strict,code', [(False, 0), (True, 1)])
def test_corrupt_file_keeps_good_batch_output(tmp_path, strict, code):
    source = tmp_path / 'input'
    source.mkdir()
    (source / 'a-broken.png').write_bytes(b'\x89PNG\r\n')
    (source / 'b-good.pdf').write_bytes(
        (Path(__file__).parent / 'fixtures/pdf_tables/ruled.pdf').read_bytes())
    output = tmp_path / 'output'
    result = CliRunner().invoke(app, ['-i', str(source), '-o', str(output)] +
                               (['--strict'] if strict else []))
    assert result.exit_code == code, result.output
    assert not (output / 'a-broken_png.json').exists()
    doc = NormDocDocument.model_validate_json((output / 'b-good_pdf.json').read_bytes())
    assert doc.cards[0].table_grid.values_matrix == [[.28, None], [0, .88]]
    assert 'a-broken.png' in result.output


def test_failed_pdf_page_keeps_later_page_and_debug_does_not_reenter_batch(tmp_path):
    source = tmp_path / 'input'
    source.mkdir()
    png = tmp_path / 'scan.png'
    sample().save(png, dpi=(300, 300))
    path = source / 'partial.pdf'
    with pymupdf.open() as pdf:
        pdf.new_page(width=2000, height=2000)  # exceeds 40M pixels at 300 DPI
        page = pdf.new_page(width=240, height=168)
        page.insert_image(page.rect, filename=str(png))
        pdf.save(path)
    output = tmp_path / 'output'
    args = ['-i', str(source), '-o', str(output), '--strict', '--debug-images']
    for _ in range(2):
        result = CliRunner().invoke(app, args)
        assert result.exit_code == 1, result.output
        doc = NormDocDocument.model_validate_json((output / 'partial_pdf.json').read_bytes())
        assert len(doc.cards) == 1
        assert '_P2_T1' in doc.cards[0].card_id
        assert doc.cards[0].table_grid.values_matrix == [[.28, 0], [.45, .88]]
        assert doc.source_metadata.requires_manual_review
        assert any('Page 1' in w and 'pixel limit' in w for w in doc.source_metadata.warnings)
        assert collect_input_files(source) == [path]
        assert len(list(output.glob('*.json'))) == 1
    debug = source / 'partial.pdf.debug'
    assert (debug / 'partial.pdf.page-0002.png').is_file()
    assert (debug / 'partial.pdf.page-0002.json').is_file()
