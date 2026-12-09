"""Real PDF -> current preprocessing/detector/reconstruction.

Only the explicitly rotated fixture uses Tesseract OSD, as the production
pipeline does. Other cases still exercise geometry without text OCR.

Known defects fail normally. Never turn a historical bad grid into an expected grid.
"""
import numpy as np
import pymupdf
import pytest

from normdoc2json.image_io import ImagePage
from normdoc2json.preprocessing import preprocess_page, orient_page
from normdoc2json.ocr_engine import TesseractEngine
from normdoc2json.rectification import rectify_table_plane
from normdoc2json.ocr_tables import detect_grid, reconstruct_tables
from .support import ROOT, PAGES, GOLDEN, CONFLICT_PAGES, geometry_errors, manual_errors

TARGETS = sorted(set(CONFLICT_PAGES) | set(GOLDEN['pages']))


@pytest.fixture(scope='module', params=TARGETS)
def geometry(request):
    spec = PAGES[request.param]
    with pymupdf.open(ROOT / spec['pdf']) as pdf:
        pix = pdf[spec['fixture_page']-1].get_pixmap(dpi=300, colorspace=pymupdf.csRGB, alpha=False)
    pixels = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height,pix.width,3)
    page = ImagePage(spec['pdf'], spec['source_page'], pixels, (300,300))
    if GOLDEN['pages'].get(request.param, {}).get('orientation'):
        page = orient_page(page, TesseractEngine())
    rectified = rectify_table_plane(page)
    prepared = preprocess_page(rectified, deskew=rectified is page)
    assert prepared.image is not None, prepared.warnings
    regions, clean = detect_grid(prepared.image)
    tables, _, _ = reconstruct_tables(regions, [], clean)
    return request.param, tables, prepared.image.shape


def test_real_table_is_not_replaced_by_a_drawing(geometry, record_property):
    page_id, tables, shape = geometry
    errors = manual_errors(page_id, tables, shape)
    if not tables:
        errors.append('no table found on a known table page')
    record_property('page', page_id)
    record_property('category', 'table_detection')
    record_property('tables', len(tables))
    assert not errors, f'{page_id}: ' + '; '.join(errors)


def test_detected_cells_and_merges_do_not_overlap(geometry, record_property):
    page_id, tables, _ = geometry
    errors = geometry_errors(tables)
    record_property('page', page_id)
    record_property('category', 'grid_geometry')
    # Absence must not become a vacuous pass after a detector regression.
    assert tables, f'{page_id}: no grid to validate'
    assert not errors, f'{page_id}: ' + '; '.join(errors[:12])
