"""Stream image/TIFF/PDF pages through OCR, retaining raw evidence."""
from dataclasses import asdict, dataclass, field
import json
import re
from typing import Literal, cast
from pathlib import Path
import logging
import numpy as np
import pymupdf
from PIL import Image, ImageDraw
from .image_io import ImagePage, iter_image_pages
from .preprocessing import preprocess_page, orient_page
from .ocr_engine import TesseractEngine, OCRWord
from .ocr_tables import OCRTable, detect_grid, reconstruct_tables, recognize_cells
from .rectification import rectify_table_plane
from .table_context import assign_table_context, ocr_text_lines

logger = logging.getLogger(__name__)


@dataclass
class OCRPage:
    """Evidence for one page; all rectangles refer to prepared-image pixels."""
    source_file: str
    page_number: int
    tables: list[OCRTable] = field(default_factory=list)
    blocks: list[OCRWord] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    confidence: float | None = None
    image_shape: tuple[int, int] | None = None

    @property
    def requires_manual_review(self):
        """Indicate incomplete or uncertain extraction."""
        return bool(self.warnings)


def _pages(path, max_pixels):
    if Path(path).suffix.lower() != '.pdf':
        yield from iter_image_pages(path)
        return
    with pymupdf.open(path) as document:
        if document.needs_pass:
            raise ValueError('Password-protected PDF')
        for index in range(len(document)):
            try:
                page = document[index]
                if page.rect.width*page.rect.height*(300/72)**2 > max_pixels:
                    raise ValueError('PDF page exceeds raster pixel limit')
                pix = page.get_pixmap(dpi=300, colorspace=pymupdf.csRGB, alpha=False)
                pixels = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height,pix.width,3)
                yield ImagePage(str(path),index+1,pixels,(300,300))
            except Exception as exc:
                yield ImagePage(str(path),index+1,None,warnings=[f'PDF rasterization: {exc}'])


def iter_ocr_pages(path, *, lang='rus+eng', engine=None, debug_dir=None,
                   max_pixels=40_000_000):
    """OCR all pages at 300 DPI; isolate failures and release each image in turn.

    Hybrid PDF pages are rendered once, avoiding duplicate text-layer/OCR data.
    A supplied engine must expose recognize(image, psm=6).
    """
    engine = engine or TesseractEngine(lang=lang)
    for page in _pages(path,max_pixels):
        result = OCRPage(str(path),page.page_number)
        if isinstance(engine, TesseractEngine) and engine.header_lang is None:
            result.warnings.append('Extended header OCR unavailable; install Latin with normdoc2json.setup_ocr')
        try:
            page = orient_page(page, engine)
            rectified = rectify_table_plane(page)
            prepared = preprocess_page(rectified,max_pixels=max_pixels,deskew=rectified is page)
            if prepared.image is not None:
                regions, clean = detect_grid(prepared.image)
                # An internal quadrilateral on a flat scan can look like the page
                # plane. Keep a substantially better resolved grid on the original.
                largest = max((len(cells) for _, cells in regions), default=0)
                if rectified is not page and largest < 24:
                    flat = preprocess_page(page, max_pixels=max_pixels)
                    if flat.image is not None:
                        flat_regions, flat_clean = detect_grid(flat.image)
                        if max((len(c) for _, c in flat_regions), default=0) >= max(24, 3 * largest):
                            prepared, regions, clean = flat, flat_regions, flat_clean
                            result.warnings.append('Used deskewed scan: perspective transform lost grid dividers')
                result.image_shape = prepared.image.shape
                try:
                    words = engine.recognize(clean)
                except Exception as exc:
                    words = []
                    result.warnings.append(f'Page text OCR failed: {exc}')
                outside=[]
                for word in words:
                    a,b,c,d=word.bbox
                    if not any(x0<=(a+c)/2<x1 and y0<=(b+d)/2<y1
                               for _,cells in regions for x0,y0,x1,y1 in cells):
                        outside.append(word)
                result.blocks=outside
                words=list(outside)
                for number,region in enumerate(regions,1):
                    try:
                        cell_words=recognize_cells([region],prepared.image,engine,
                                                   text_image=prepared.grayscale)
                        tables,unassigned,notes=reconstruct_tables([region],cell_words,clean)
                        result.tables.extend(tables)
                        result.blocks.extend(unassigned)
                        words.extend(cell_words)
                        result.warnings.extend(f'Region {number}: {n}' for n in notes)
                    except Exception as exc:
                        result.warnings.append(f'Table region {number} {region[0]} failed: {exc}')
                if not regions:
                    result.warnings.append('No closed table grid found; review structure')
                if words:
                    result.confidence = sum(w.confidence for w in words)/len(words)
                for word in result.blocks:
                    if word.confidence < .8:
                        result.warnings.append(f'Low confidence text at {word.bbox}: {word.text}')
                if debug_dir:
                    destination = Path(debug_dir)
                    destination.mkdir(parents=True,exist_ok=True)
                    canvas = Image.fromarray(prepared.image).convert('RGB')
                    draw = ImageDraw.Draw(canvas)
                    for table in result.tables:
                        for row in table.cell_bboxes:
                            for box in row:
                                if box:
                                    draw.rectangle(box,outline='red',width=2)
                    canvas.save(destination / f'{Path(path).name}.page-{page.page_number:04d}.png')
                    (destination / f'{Path(path).name}.page-{page.page_number:04d}.json').write_text(
                        json.dumps(asdict(result),ensure_ascii=False,indent=2),encoding='utf-8')
            result.warnings.extend(prepared.warnings)
        except Exception as exc:
            result.warnings.append(f'OCR page failed: {exc}')
        for warning in result.warnings:
            logger.warning('Page %s: %s',page.page_number,warning)
        yield result


_CARD_TITLE = re.compile(r'^\s*[_|\W]*Карта\s*(?:№\s*)?(\d+[а-яa-z]?)\b', re.I)


def _internal_header_lines(table):
    """Read the title band, without feeding axes or numeric data to semantics."""
    rows = []
    seen = set()
    for r, row in enumerate(table.values):
        # A numeric row marks the end of the card's introductory band.
        if any(re.fullmatch(r'[+-]?\d+(?:[.,]\d+)?', str(v).strip())
               for v in row if v is not None):
            break
        lines = []
        for c, value in enumerate(row):
            if not value:
                continue
            owner = next(((r0, c0) for r0, c0, r1, c1 in table.merged_ranges
                          if r0 <= r + 1 <= r1 and c0 <= c + 1 <= c1), (r + 1, c + 1))
            box = (table.cell_bboxes[r][c] if r < len(table.cell_bboxes)
                   and c < len(table.cell_bboxes[r]) else None)
            key = (tuple(box) if box else owner, str(value))
            if key in seen:
                continue
            seen.add(key)
            for line in str(value).splitlines():
                line = ' '.join(line.split())
                if line and line not in lines:
                    lines.append(line)
        rows.append(lines)
    titles = [r for r, lines in enumerate(rows) if any(_CARD_TITLE.match(s) for s in lines)]
    if not titles:
        return []
    # Keep the introductory text through the title. Later rows may be axes,
    # regime groups or notes, even when they contain no standalone number.
    end = max(titles) + 1
    lines = [s for row in rows[:end] for s in row]
    for row in rows[end:]:
        # Explicit applicability sentences below the number belong to the
        # header; column labels and references do not.
        lines.extend(s for s in row if re.match(
            r'^(?:Для\s|Материал\b|Диаметр\s|Твердость\b|Твёрдость\b|'
            r'Оборудование\b|Тип производства\b)', s, re.I))
    return list(dict.fromkeys(lines))


def _retained_header(page, body):
    """Resolve the detector's explicit link only when its target is unique."""
    if not body.body_only or body.header_bbox is None:
        return None
    owners = [t for t in page.tables if not t.body_only and tuple(t.bbox) == tuple(body.header_bbox)]
    return owners[0] if len(owners) == 1 else None


def table_header_lines(page, table, contexts=None):
    """Select the header owned by this table, excluding preceding-table notes."""
    if contexts is None:
        contexts, _ = assign_table_context(page.tables, ocr_text_lines(page.blocks))
    external = next((context.header_lines for candidate, context in zip(page.tables, contexts)
                     if candidate is table), [])
    # Unassigned words can lie inside the detector's outer rectangle but above
    # its actual cells (open borders in the printed card header).
    cell_tops = [box[1] for r, row in enumerate(table.cell_bboxes)
                 for c, box in enumerate(row) if box and r < len(table.values)
                 and c < len(table.values[r]) and table.values[r][c]]
    internal_blocks = []
    if cell_tops:
        x0, y0, x1, y1 = table.bbox
        for block in ocr_text_lines(page.blocks):
            a, b, c, d = block.bbox
            if x0 <= (a+c)/2 < x1 and y0 <= b and d <= min(cell_tops):
                owners = [t for t in page.tables if t.bbox[0] <= (a+c)/2 < t.bbox[2]
                          and t.bbox[1] <= (b+d)/2 < t.bbox[3]]
                if len(owners) == 1 and owners[0] is table:
                    internal_blocks.append(block.text)
    lines = [*external, *internal_blocks, *_internal_header_lines(table)]
    owner = _retained_header(page, table)
    if owner is not None:
        lines.extend(table_header_lines(page, owner, contexts))
    return list(dict.fromkeys(lines))


def _captioned_figures(page):
    """Associate printed figure captions with the artwork above or beside them."""
    figures = []
    for line in ocr_text_lines(page.blocks):
        if not re.match(r'^\s*(?:рис\.?|ис)\s*\d', line.text, re.I):
            continue
        x, y, right, bottom = line.bbox
        height = max(1, bottom - y)
        candidates = []
        for table in page.tables:
            a, b, c, d = table.bbox
            overlap = min(c, right) - max(a, x)
            below = overlap > 0 and 0 <= y - d <= 6 * height
            beside = 0 <= a - right <= 3 * height and b < y and abs(d - bottom) <= 4 * height
            if below or beside:
                gap = y - d if below else a - right
                candidates.append((gap, -(c-a)*(d-b), table.bbox))
        if candidates:
            figures.append(min(candidates)[2])
    return figures


def _textual_body(table):
    # Distinct cells avoid counting a merged title once per covered slot.
    values = {str(v).strip() for row in table.values[1:] for v in row[1:] if v}
    words = [s for s in values if re.search(r'[А-Яа-яЁёA-Za-z]{3}', s)]
    return len(words) >= 4 and len(words) * 2 >= len(values)


def _has_numeric_rows(table):
    rows = table.values if table.body_only else table.values[1:]
    return sum(sum(bool(re.fullmatch(r'[+-]?\d+(?:[.,]\d+)?', str(cell).strip()))
                   for cell in row[1:]) >= 2 for row in rows) >= 2


def _index_in_row_gap(table, row, blocks):
    """Find an unassigned index label in a gap of the final detected row."""
    if row >= len(table.cell_bboxes):
        return False
    boxes = table.cell_bboxes[row]
    for word in blocks:
        if word.text.casefold() != 'индекс' or word.confidence < .8:
            continue
        x, y, right, bottom = word.bbox
        left_edge = any(b and b[2] <= x and b[1] <= y and bottom <= b[3] for b in boxes)
        right_edge = any(b and b[0] >= right and b[1] <= y and bottom <= b[3] for b in boxes)
        if left_edge and right_edge and not any(b and b[0] < right and x < b[2] for b in boxes):
            return True
    return False


def _body_columns(table, row_count, grid):
    """Exclude subdivisions confined to upper headers, never equal-valued cells."""
    width = len(grid.cols_range) + 1
    first = row_count - len(grid.values_matrix)
    boxes = table.cell_bboxes[:row_count]
    if (first < 3 or len(grid.values_matrix) < 3 or len(boxes) != row_count
            or any(len(row) != width for row in boxes)):
        return grid, []
    drop = []
    for c in range(2, width):
        # Both rows nearest the data must agree with the entire body.
        if not all(row[c] and row[c] == row[c-1] for row in boxes[first-2:]):
            continue
        if not any(row[c] and row[c-1] and row[c] != row[c-1] for row in boxes[:first-2]):
            continue
        if not all(row[c-1] == row[c-2] for row in grid.values_matrix):
            continue
        drop.append(c-1)
    if not drop:
        return grid, []
    data = grid.model_dump()
    data['cols_range'] = [v for i, v in enumerate(grid.cols_range) if i not in drop]
    data['values_matrix'] = [[v for i, v in enumerate(row) if i not in drop]
                             for row in grid.values_matrix]
    return type(grid).model_validate(data), [i+2 for i in drop]


def ocr_document(path, **kwargs):
    """Build Appendix A JSON model, carrying uncertain cells into diagnostics."""
    from norm_importer.schema import NormDocDocument, NormCard, SourceMetadata, SourceFormat, TableGrid, _parse_and_validate_cell
    from norm_importer.grid_mapper import map_raw_grid_to_table_grid, _is_numeric_row_label
    from norm_importer.header_parser import parse_card_header
    cards, warnings, confidences = [], [], []
    for page in iter_ocr_pages(path,**kwargs):
        warnings.extend(f'Page {page.page_number}: {w}' for w in page.warnings)
        if page.confidence is not None:
            confidences.append(page.confidence)
        contexts, context_warnings = assign_table_context(page.tables, ocr_text_lines(page.blocks))
        figures = _captioned_figures(page)
        warnings.extend(f'Page {page.page_number}: {w}' for w in context_warnings)
        header_boxes = {tuple(header.bbox) for body in page.tables
                        if (header := _retained_header(page, body)) is not None}
        for index, table in enumerate(page.tables,1):
            if not table.body_only and tuple(table.bbox) in header_boxes:
                continue  # Consumed as context when the linked body is exported.
            x, y, right, bottom = table.bbox
            if (any(a <= x and b <= y and right <= c and bottom <= d for a,b,c,d in figures)
                    and not _has_numeric_rows(table)
                    and not any(_CARD_TITLE.match(s) for s in table_header_lines(page, table, contexts))):
                warnings.append(f'Page {page.page_number} region {table.bbox}: captioned figure; '
                                'drawing dimensions are not a numeric table')
                continue
            try:
                raw_grid=[list(row) for row in table.values]
                merged_ranges = [tuple(span) for span in table.merged_ranges]
                data_started=table.body_only
                for r,row in enumerate(raw_grid):
                    if r and _is_numeric_row_label(str(row[0] or '')):
                        data_started=True
                    if not data_started:
                        continue
                    full_row_merge = (r + 1, 1, r + 1, len(row))
                    section = None
                    if full_row_merge in merged_ranges and re.match(
                            r'^[\s_|]*[ПФ]оправочные\s+коэффициенты\b', str(row[0] or ''), re.I):
                        section = 'coefficient section'
                    elif (not table.body_only and r == len(raw_grid) - 1
                          and (_index_in_row_gap(table, r, page.blocks) or
                               (str(row[0]).strip().casefold() == 'индекс'
                                and any(start == end == r + 1 and left == 1 and 1 < right < len(row)
                                        for start, left, end, right in merged_ranges)))):
                        section = 'column index row'
                    if section:
                        footer = json.dumps(raw_grid[r:], ensure_ascii=False)
                        warnings.append(f'Page {page.page_number} table {index} R{r+1}: '
                                        f'{section} requires manual review: {footer}')
                        raw_grid = raw_grid[:r]
                        merged_ranges = [span for span in merged_ranges if span[2] <= r]
                        break
                    if (full_row_merge in merged_ranges
                            and row[0] and not _is_numeric_row_label(str(row[0]))):
                        try:
                            _parse_and_validate_cell(row[0])
                        except (ValueError, TypeError):
                            warnings.append(f'Page {page.page_number} table {index} R{r+1}: '
                                            f'group condition requires semantic review: {row[0]}')
                            raw_grid[r] = [None] * len(row)
                            merged_ranges = [m for m in merged_ranges if m != full_row_merge]
                            continue
                    for c in range(0 if table.body_only else 1,len(row)):
                        # A detached vertical rule can precede a complete decimal token.
                        token = re.fullmatch(r'\|\s+([+-]?\d+[.,]\d+)', str(row[c]).strip())
                        if token:
                            warnings.append(f'Page {page.page_number} table {index} R{r+1}C{c+1}: '
                                            f'possible border in {row[c]!r}; verify numeric value')
                            row[c] = token.group(1)
                        if not table.body_only:
                            # The mapper identifies the final data cells after expanding merges.
                            continue
                        try:
                            _parse_and_validate_cell(row[c])
                        except (ValueError,TypeError):
                            warnings.append(f'Page {page.page_number} table {index} R{r+1}C{c+1}: '
                                            f'unrecognized numeric cell {row[c]!r}; stored null')
                            row[c]=None
                if table.body_only:
                    # The detector recovered cell positions without axis labels.
                    # Keep every position until the source axes are verified.
                    grid = TableGrid(
                        row_param_name='row_param', col_param_name='col_param',
                        rows_range=[f'row_{i+1}' for i in range(len(raw_grid))],
                        cols_range=[f'col_{i+1}' for i in range(len(raw_grid[0]))],
                        values_matrix=raw_grid,
                    )
                    notes = ['Recovered body without verified axes; positional labels require manual review']
                else:
                    grid, notes = map_raw_grid_to_table_grid(raw_grid, merged_ranges=merged_ranges)
                    grid, removed = _body_columns(table, len(raw_grid), grid)
                    if removed:
                        notes.append(f'Header-only subdivisions excluded at OCR columns {removed}; review axes')
                warnings.extend(f'Page {page.page_number} table {index}: {n}' for n in notes)
                if not any(v is not None for row in grid.values_matrix for v in row):
                    # The contour detector can split a wide illustration panel
                    # vertically through the drawing. Use the panel's row extent.
                    nested = any(
                        box and box[1] <= y and bottom <= box[3]
                        and min(right, box[2]) > max(x, box[0])
                        for outer in page.tables if outer.bbox != table.bbox
                        and outer.bbox[0] <= x and outer.bbox[1] <= y
                        and right <= outer.bbox[2] and bottom <= outer.bbox[3]
                        for row_boxes in outer.cell_bboxes for box in row_boxes
                    )
                    if nested:
                        warnings.append(f'Page {page.page_number} table {index}: nonnumeric contours '
                                        f'inside an enclosing table panel at {table.bbox}; review illustration')
                        continue
                    if _textual_body(table):
                        warnings.append(f'Page {page.page_number} table {index} at {table.bbox}: '
                                        'textual body without numeric norms; retained in OCR diagnostics')
                        continue
                    warnings.append(f'Page {page.page_number} table {index}: no numeric body found at '
                                    f'{table.bbox}; check source for illustration, reference text or OCR loss')
                    continue
                if (table.body_only and not table.header_bbox and len(page.tables) > 1
                        and len(raw_grid) >= 4 and len(raw_grid[0]) >= 4
                        and not _has_numeric_rows(table)):
                    # Busy drawing contours can produce a few isolated dimensions.
                    # Retain sparse grids of dashes and legitimate empty positions.
                    tokens = [str(v).strip() for row in table.values for v in row
                              if v and str(v).strip() not in {'-', '—', '–', '−'}]
                    numbers = sum(v is not None for row in grid.values_matrix for v in row)
                    words = sum(bool(re.fullmatch(r'[а-яёa-z]{3,}(?:\s+[а-яёa-z]+)*', s, re.I))
                                for s in tokens)
                    if len(tokens) >= 12 and numbers * 5 < len(tokens) and words < 2:
                        warnings.append(f'Page {page.page_number} table {index} at {table.bbox}: '
                                        'isolated numbers in unlabelled contours; review possible drawing')
                        continue
                header_text=table_header_lines(page,table,contexts)
                numbers = {m.group(1).upper() for line in header_text
                           if (m := _CARD_TITLE.match(line))}
                if not numbers:
                    warnings.append(f'Page {page.page_number} table {index}: card number not found; manual review required')
                if len(numbers) > 1:
                    warnings.append(f'Page {page.page_number} table {index}: conflicting card numbers: '
                                    + ', '.join(sorted(numbers)))
                    header_text = [line for line in header_text if not _CARD_TITLE.match(line)]
                if not header_text:
                    warnings.append(f'Page {page.page_number} table {index}: no local header found')
                header = parse_card_header(header_text,fallback_stem=Path(path).stem)
                warnings.extend(f'Page {page.page_number} table {index}: {warning}'
                                for warning in header.warnings)
                if header.result_unit not in {'min', 'hour', 'pct'}:
                    raise ValueError(f'Unsupported result unit: {header.result_unit}')
                result_unit = cast(Literal['min', 'hour', 'pct'], header.result_unit)
                cards.append(NormCard(card_id=f'{header.card_id}_P{page.page_number}_T{index}',
                    card_title=header.card_title,applicability_conditions=header.applicability,
                    calculation_formula=header.calculation_formula,result_unit=result_unit,
                    table_grid=grid))
                local_text = contexts[index - 1].header_lines + contexts[index - 1].note_lines
                if local_text:
                    warnings.append(f'Page {page.page_number} table {index}: surrounding text requires '
                                    'semantic review (notes parser handoff): ' + ' | '.join(local_text))
            except Exception as exc:
                warnings.append(f'Page {page.page_number} table {index}: semantic conversion failed: {exc}')
    if not cards:
        raise ValueError('No valid cards extracted: ' + '; '.join(warnings))
    suffix=Path(path).suffix.lower()
    kind = SourceFormat.TIFF if suffix in {'.tif','.tiff'} else SourceFormat.IMAGE
    if suffix == '.pdf':
        from .format_router import inspect_file
        detected=inspect_file(path).source_format
        kind=SourceFormat.PDF_VECTOR if detected=='pdf_text' else SourceFormat(detected)
    return NormDocDocument(source_metadata=SourceMetadata(source_file=str(path),source_format=kind,
        extraction_method='tesseract_tsv',ocr_confidence_avg=sum(confidences)/len(confidences) if confidences else None,
        requires_manual_review=bool(warnings),warnings=warnings),cards=cards)
