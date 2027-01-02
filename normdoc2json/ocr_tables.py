"""Reconstruct ruled tables in prepared images; retain uncertain results."""
from dataclasses import dataclass, field
from itertools import groupby
import cv2
import numpy as np
import re
from .ocr_engine import OCRWord
from .numeric_ocr import glyph_height, refine_numeric_cells
from .cell_reads import run_cell_reads


@dataclass
class OCRTable:
    """Raw grid in prepared-image pixels; merged ranges are 1-based inclusive."""
    bbox: tuple[int, int, int, int]
    values: list[list[str | None]]
    cell_bboxes: list[list[tuple[int, int, int, int] | None]]
    confidences: list[list[float | None]]
    merged_ranges: list[tuple[int, int, int, int]] = field(default_factory=list)
    body_only: bool = False
    header_bbox: tuple[int, int, int, int] | None = None


def _anchors(values, tolerance: float = 6.0):
    groups = []
    for value in sorted(values):
        if groups and value - np.mean(groups[-1]) <= tolerance:
            groups[-1].append(value)
        else:
            groups.append([value])
    return [round(float(np.mean(g))) for g in groups]


class GridCells(list):
    """List-compatible cells sharing the detector's axes and diagnostics."""

    def __init__(self, cells, xs, ys, warnings=(), ocr_boxes=None, body_only=False, header_bbox=None):
        super().__init__(cells)
        self.xs, self.ys = xs, ys
        self.warnings = list(warnings)
        self.ocr_boxes = ocr_boxes or {}
        self.body_only = body_only
        self.header_bbox = header_bbox


def _cell_anchors(boxes, axis):
    """Snap slanted borders without ever collapsing a real cell's two sides."""
    tolerance = max(6., float(np.median([b[axis+2] for b in boxes]))*.15)
    edges = sorted((value, i) for i, box in enumerate(boxes)
                   for value in (box[axis], box[axis]+box[axis+2]))
    groups, owners = [], []
    for value, coincident in groupby(edges, key=lambda edge: edge[0]):
        edge_owners = {owner for _, owner in coincident}
        # Equal coordinates must move together, even when one narrow cell
        # forces a new cluster; splitting them could create a zero-width slot.
        if groups and not edge_owners & owners[-1] and value-np.mean(groups[-1]) <= tolerance:
            groups[-1].extend([value]*len(edge_owners))
            owners[-1].update(edge_owners)
        else:
            groups.append([value]*len(edge_owners))
            owners.append(edge_owners)
    return [round(float(np.mean(g))) for g in groups]


def _edge_support(mask, coordinate, start, end, *, horizontal):
    # Ignore intersections at the ends: these do not prove a divider exists.
    inset = min(5, max(1, (end-start)//4))
    if horizontal:
        band = mask[max(0, coordinate-5):coordinate+6, start+inset:end-inset]
        axis = 0
    else:
        band = mask[start+inset:end-inset, max(0, coordinate-5):coordinate+6]
        axis = 1
    return float(np.mean(np.any(band > 0, axis=axis))) if band.size else 0.


def _tilted_grid(contours, boxes, xs, ys):
    """Use repeated rows as the reference when tilt has split a horizontal rule."""
    if len(boxes) < 24:
        return None
    height = float(np.median([b[3] for b in boxes]))
    if min(np.diff(ys)) >= .3 * height:
        return None

    # Group only ordinary cells. A vertically merged label has its centre
    # between rows and would otherwise create a fictitious row of its own.
    regular = [b for b in boxes if .75 * height <= b[3] <= 1.25 * height]
    bands = []
    for box in sorted(regular, key=lambda b: b[1]):
        if not bands or box[1] - bands[-1][0][1] > .45 * height:
            bands.append([])
        bands[-1].append(box)
    dense = [row for row in bands if len(row) >= 6]
    if len(dense) < 4:
        return None
    tops = [float(np.median([b[1] for b in row])) for row in dense]
    if any(not .75 * height <= gap <= 1.25 * height for gap in np.diff(tops)):
        return None
    # Require consistent drift across multiple rows, not just a narrow header.
    drift = [max(row)[1] - min(row)[1] for row in dense]
    if abs(np.median(drift)) < .15 * height:
        return None
    start = tops[0] - .45 * height
    body = [b for b in boxes if b[1] >= start]
    columns = _cell_anchors(body, 0)
    bottoms = [float(np.median([b[1]+b[3] for b in row])) for row in dense]
    rows = [round(tops[0]), *[round((a+b)/2) for a,b in zip(bottoms, tops[1:])],
            round(bottoms[-1])]
    rows = [y for y in ys if y < start] + rows
    if len(columns) > len(xs) or len(rows) >= len(ys) or len(columns) < 3:
        return None

    # Snap the header to body columns only if every contour maps to a
    # rectangle and the rectangles tile the entire table exactly once.
    covered = np.zeros((len(rows)-1, len(columns)-1), dtype=bool)
    crops = {}
    for contour, (x, y, w, h) in zip(contours, boxes):
        width, rect_height = cv2.minAreaRect(contour)[1]
        if cv2.contourArea(contour) < .9 * width * rect_height:
            return None
        r, s = [min(range(len(rows)), key=lambda i: abs(rows[i]-v)) for v in (y, y+h)]
        c, d = [min(range(len(columns)), key=lambda i: abs(columns[i]-v)) for v in (x, x+w)]
        if (s <= r or d <= c or abs(rows[r]-y) > .45*height
                or abs(rows[s]-y-h) > .45*height or covered[r:s, c:d].any()):
            return None
        covered[r:s, c:d] = True
        crops[columns[c], rows[r], columns[d], rows[s]] = (x, y, x+w, y+h)
    if not covered.all():
        return None
    return GridCells(sorted(crops, key=lambda b: (b[1], b[0])), columns, rows,
                     ['Tilted grid aligned to body rows; review header'], crops)


def _grid_cells(contours, horizontal, vertical):
    """Partition real contour interiors, never their overlapping bounding boxes.

    A broken divider can connect several cells into an L-shaped hole. Its
    bounding rectangle is not a merged cell. Sample the hole on shared axes,
    respect surviving dividers, and only export rectangular components.
    """
    boxes = [cv2.boundingRect(c) for c in contours]
    xs = _cell_anchors(boxes, 0)
    ys = _cell_anchors(boxes, 1)
    rows, cols = len(ys)-1, len(xs)-1
    warnings = []
    if rows < 2 or cols < 2 or rows*cols > 100000:
        return GridCells([], xs, ys, ['invalid or oversized grid'])
    aligned = _tilted_grid(contours, boxes, xs, ys)
    if aligned is not None:
        return aligned
    labels = np.full((rows, cols), -1, dtype=np.int32)
    # Different holes of one contour tree cannot own the same interior point.
    for label, (contour, (x, y, w, h)) in enumerate(zip(contours, boxes)):
        first_row = max(0, int(np.searchsorted(ys, y))-1)
        last_row = min(rows, int(np.searchsorted(ys, y+h, side='right')))
        first_col = max(0, int(np.searchsorted(xs, x))-1)
        last_col = min(cols, int(np.searchsorted(xs, x+w, side='right')))
        for r in range(first_row, last_row):
            cy = (ys[r]+ys[r+1])/2
            if not y <= cy <= y+h:
                continue
            for c in range(first_col, last_col):
                cx = (xs[c]+xs[c+1])/2
                if x <= cx <= x+w and cv2.pointPolygonTest(contour, (cx, cy), False) > 0:
                    labels[r, c] = label
    h_edges = np.array([[_edge_support(horizontal, y, a, b, horizontal=True)
                         for a, b in zip(xs, xs[1:])] for y in ys])
    v_edges = np.array([[_edge_support(vertical, x, a, b, horizontal=False)
                         for x in xs] for a, b in zip(ys, ys[1:])])
    # Recover an open cell only with three independently supported sides.
    for r, c in zip(*np.where(labels < 0)):
        if min(xs[c+1]-xs[c], ys[r+1]-ys[r]) >= 10 and sum(v > .7 for v in
                (h_edges[r,c], h_edges[r+1,c], v_edges[r,c], v_edges[r,c+1])) >= 3:
            labels[r,c] = len(contours) + r*cols+c
            warnings.append(f'recovered open cell R{r+1}C{c+1}; review borders')
    seen = set()
    cells = []
    ocr_boxes = {}
    for r in range(rows):
        for c in range(cols):
            if labels[r,c] < 0 or (r,c) in seen:
                continue
            pending, component = [(r,c)], set()
            seen.add((r,c))
            while pending:
                a,b = pending.pop()
                component.add((a,b))
                neighbors = [(a-1,b,h_edges[a,b]), (a+1,b,h_edges[a+1,b]),
                             (a,b-1,v_edges[a,b]), (a,b+1,v_edges[a,b+1])]
                for nr,nc,support in neighbors:
                    if not (0 <= nr < rows and 0 <= nc < cols):
                        continue
                    if labels[nr,nc] != labels[r,c] or (nr,nc) in seen:
                        continue
                    if support < .15:
                        seen.add((nr,nc))
                        pending.append((nr,nc))
                    elif support < .7:
                        warnings.append(f'partial divider near R{a+1}C{b+1}; review structure')
            r0, r1 = min(a for a,b in component), max(a for a,b in component)+1
            c0, c1 = min(b for a,b in component), max(b for a,b in component)+1
            rectangular = len(component) == (r1-r0)*(c1-c0)
            # Connectivity can go around a partial divider. Such a component
            # must not be exported as a merge across that divider.
            divided = (np.any(h_edges[r0+1:r1,c0:c1] >= .15) or
                       np.any(v_edges[r0:r1,c0+1:c1] >= .15))
            if rectangular and not divided:
                box = (xs[c0],ys[r0],xs[c1],ys[r1])
                cells.append(box)
                label = labels[r,c]
                if label < len(contours) and np.count_nonzero(labels == label) == len(component):
                    x,y,w,h = boxes[label]
                    if cv2.contourArea(contours[label]) >= .9*(w-1)*(h-1):
                        # The canonical box is for topology. Keep a complete
                        # rectangular contour's original crop for edge glyphs
                        # on slightly slanted photographs.
                        ocr_boxes[box] = (x,y,x+w,y+h)
                continue
            warnings.append(f'nonrectangular/broken cell near R{r0+1}C{c0+1}; review structure')
            # Preserve every covered slot; coalesce only rectangular runs with
            # no surviving divider. No OCR is performed on the enclosing box.
            while component:
                a,b = min(component)
                end = b+1
                while (a,end) in component and v_edges[a,end] < .15:
                    end += 1
                bottom = a+1
                while bottom < rows and all((bottom,k) in component and
                        h_edges[bottom,k] < .15 for k in range(b,end)) and not np.any(
                            v_edges[bottom,b+1:end] >= .15):
                    bottom += 1
                component.difference_update((i,j) for i in range(a,bottom) for j in range(b,end))
                cells.append((xs[b],ys[a],xs[end],ys[bottom]))
    return GridCells(sorted(cells, key=lambda b: (b[1],b[0])), xs, ys,
                     sorted(set(warnings)), ocr_boxes)


def _extend_open_edges(cells, bbox, horizontal, vertical):
    """Include open outer rows/columns where several dividers reach the same edge."""
    x0, y0, x1, y1 = bbox
    # Measure open margins from physical contours, including slanted edges.
    if cells and len(cells.ocr_boxes) == len(cells):
        crops = cells.ocr_boxes.values()
        if (min(b[0] for b in crops)-x0 < 12 and min(b[1] for b in crops)-y0 < 12
                and x1-max(b[2] for b in crops) < 12 and y1-max(b[3] for b in crops) < 12):
            return cells
    xs, ys = cells.xs.copy(), cells.ys.copy()
    original = (xs[0], ys[0], xs[-1], ys[-1])
    for edges, low, high, cross, mask, is_horizontal in (
        (ys, y0, y1, xs, vertical, False),
        (xs, x0, x1, ys, horizontal, True),
    ):
        for boundary, anchor in ((low, edges[0]), (high, edges[-1])):
            a, b = sorted((boundary, anchor))
            if b - a < 12:
                continue
            supports = [_edge_support(mask, line, a, b, horizontal=is_horizontal)
                        for line in cross]
            if sum(s > .65 for s in supports) >= 3:
                edges.append(boundary)
        edges.sort()
    if xs == cells.xs and ys == cells.ys:
        return cells
    extra = []
    for top, bottom in zip(ys, ys[1:]):
        for left, right in zip(xs, xs[1:]):
            if (left >= original[0] and top >= original[1]
                    and right <= original[2] and bottom <= original[3]):
                continue
            sides = [_edge_support(horizontal, y, left, right, horizontal=True)
                     for y in (top, bottom)]
            sides.extend(_edge_support(vertical, x, top, bottom, horizontal=False)
                         for x in (left, right))
            if sum(s > .6 for s in sides) >= 2:
                extra.append((left, top, right, bottom))
    if not extra:
        return cells
    return GridCells([*cells, *extra], xs, ys,
                     [*cells.warnings, 'Open outer cells inferred from extended dividers; review borders'],
                     cells.ocr_boxes)


def _short_dividers(ink, regions):
    """Split a short merged band only if every interior grid anchor has a rule."""
    short = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((25, 1), np.uint8))
    for _, cells in regions:
        updated = []
        for box in cells:
            left, top, right, bottom = box
            anchors = [x for x in cells.xs if left < x < right]
            if len(anchors) < 2 or not 25 <= bottom-top < max(40, ink.shape[0]//25):
                updated.append(box)
                continue
            supported = [x for x in anchors if
                         np.mean(short[top:bottom, x-4:x+5].max(axis=1) > 0) >= .9]
            if len(supported) != len(anchors):
                if supported:
                    cells.warnings.append(f'Inconsistent short dividers at {box}; review header')
                updated.append(box)
                continue
            updated.extend((a, top, b, bottom)
                           for a, b in zip([left, *anchors], [*anchors, right]))
            cells.ocr_boxes.pop(box, None)
        cells[:] = updated


def detect_grid(image):
    """Find closed cell interiors and remove only long grid strokes for OCR."""
    ink = 255-image
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN,
                                 np.ones((1, max(40, image.shape[1]//25)), np.uint8))
    vertical = cv2.morphologyEx(ink, cv2.MORPH_OPEN,
                               np.ones((max(40, image.shape[0]//25), 1), np.uint8))
    lines = cv2.bitwise_or(horizontal, vertical)
    lines = cv2.morphologyEx(lines, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    contours, hierarchy = cv2.findContours(lines, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    regions = []
    if hierarchy is not None:
        for index, contour in enumerate(contours):
            # Even-depth contours are ink components; odd depths are holes.
            parent=int(hierarchy[0][index][3])
            depth=0
            while parent!=-1:
                depth+=1
                parent=int(hierarchy[0][parent][3])
            if depth%2:
                continue
            x, y, w, h = cv2.boundingRect(contour)
            cell_contours = []
            for j, child in enumerate(contours):
                if hierarchy[0][j][3] == index:
                    cx, cy, cw, ch = cv2.boundingRect(child)
                    if cw >= 10 and ch >= 10:
                        cell_contours.append(child)
            if len(cell_contours) >= 3:
                cells = _grid_cells(cell_contours, horizontal, vertical)
                if cells:
                    bbox = (x, y, x+w, y+h)
                    regions.append((bbox, _extend_open_edges(cells, bbox, horizontal, vertical)))
    _short_dividers(ink, regions)
    clean = image.copy()
    clean[cv2.dilate(lines,np.ones((3,3),np.uint8)) > 0] = 255
    from .partial_tables import recover_bodies
    bodies = recover_bodies(image)
    original_regions = regions
    recovered_any = False
    if bodies:
        # Closed holes in drawings are not cells. Only reject small candidates
        # with stroke-like interiors after a real text-supported body is found.
        def text_supported(region):
            box,cells = region
            if (box[2]-box[0])*(box[3]-box[1]) >= .10*image.size:
                return True
            glyphs, populated = 0, 0
            for cell in cells:
                interior = cell_interior(image,cell)
                if not interior.size:
                    continue
                _,_,stats,_ = cv2.connectedComponentsWithStats(255-interior)
                count = sum(10 <= h <= 70 and .25*h <= w <= 1.5*h and
                            area >= .28*w*h for x,y,w,h,area in stats[1:])
                glyphs += count
                populated += count > 0
            return glyphs >= 4 and populated >= 2
        regions = [r for r in regions if text_supported(r)]
    for bbox,xs,ys in bodies:
        candidate_cells = [(a,c,b,d) for c,d in zip(ys,ys[1:]) for a,b in zip(xs,xs[1:])]
        text_cells = 0
        for box in candidate_cells:
            crop = cell_interior(image,box)
            if not crop.size:
                continue
            _,_,stats,_ = cv2.connectedComponentsWithStats(255-crop)
            text_cells += any(10 <= h <= 70 and .25*h <= w <= 1.5*h and
                              area >= .28*w*h for x,y,w,h,area in stats[1:])
        if text_cells < .3*len(candidate_cells):
            continue
        overlaps = []
        for index,(old_box,old_cells) in enumerate(regions):
            x0,y0,x1,y1 = old_box
            intersection = max(0,min(x1,bbox[2])-max(x0,bbox[0])) * max(0,min(y1,bbox[3])-max(y0,bbox[1]))
            if intersection > .5*(bbox[2]-bbox[0])*(bbox[3]-bbox[1]):
                overlaps.append(index)
        # Preserve a sufficiently resolved closed grid. The fallback is for
        # missing body rows, not an alternate interpretation of every table.
        if any(len(regions[i][1].ys)-1 >= len(ys)-2 for i in overlaps):
            continue
        # Keep outer columns established by the closed grid. Text-supported
        # recovery can start at the first dense numeric column and miss labels.
        for i in overlaps:
            old_box,old_cells = regions[i]
            extra = [x for x in [old_box[0],*old_cells.xs,old_box[2]]
                     if x < xs[0]-8 or x > xs[-1]+8]
            xs = sorted(set(xs+extra))
        bbox = (xs[0],ys[0],xs[-1],ys[-1])
        candidate_cells = [(a,c,b,d) for c,d in zip(ys,ys[1:]) for a,b in zip(xs,xs[1:])]
        retained = []
        for i in overlaps:
            old_box,old_cells = regions[i]
            # Keep the header above the recovered body, with a shared boundary.
            upper = [(c[0],c[1],c[2],min(c[3],bbox[1])) for c in old_cells if c[1] < bbox[1]]
            if upper:
                retained.append(((old_box[0],old_box[1],old_box[2],max(c[3] for c in upper)),
                                 GridCells(upper,old_cells.xs,
                                           sorted({v for c in upper for v in (c[1],c[3])}))))
        regions = [r for i,r in enumerate(regions) if i not in overlaps] + retained
        cells = candidate_cells
        # These horizontal boundaries are whitespace estimates, not ink rules.
        # An inset can cut the first digit or comma in tightly spaced rows.
        crops = {c:(c[0]+4,c[1],c[2]-4,c[3]) for c in cells
                 if c[2]-c[0]>16 and c[3]-c[1]>12}
        regions.append((bbox,GridCells(cells,xs,ys,['Body rows inferred from aligned text; review structure'],
                                      crops,body_only=True,
                                      header_bbox=retained[0][0] if len(retained) == 1 else None)))
        recovered_any = True
    if not recovered_any:
        regions = original_regions
    return sorted(regions, key=lambda r: (r[0][1], r[0][0])), clean


def _split_multiline_numeric_row(cells, words):
    """Split an unruled body band only when independent columns repeat numeric lines."""
    heights = np.diff(cells.ys)
    if len(heights) < 2:
        return cells
    cuts = []
    for top, bottom in zip(cells.ys, cells.ys[1:]):
        if bottom - top < 1.5 * np.median(heights):
            continue
        boxes = [box for box in cells if box[1] == top and box[3] == bottom]
        evidence = []
        for word in words:
            if not re.fullmatch(r'[+-]?\d+(?:[.,]\d+)?', word.text):
                continue
            x, y, right, low = word.bbox
            cx, cy = (x + right) / 2, (y + low) / 2
            if not top <= cy < bottom:
                continue
            col = next((i for i, box in enumerate(boxes) if box[0] <= cx < box[2]), None)
            if col is not None:
                evidence.append((cy, col, low - y))
        if not evidence:
            continue
        tolerance = max(3, np.median([h for _, _, h in evidence]) * .6)
        bands = []
        for center, col, _ in sorted(evidence):
            if not bands or center - np.median([y for y, _ in bands[-1]]) > tolerance:
                bands.append([])
            bands[-1].append((center, col))
        columns = [{c for _, c in band} for band in bands]
        if (len(bands) < 3 or sum(len(s) >= 2 for s in columns) < 2
                or sum(sum(c in s for s in columns) >= 3 for c in set.union(*columns)) < 2):
            continue
        centers = [np.median([y for y, _ in band]) for band in bands]
        cuts.extend(round((a + b) / 2) for a, b in zip(centers, centers[1:]))
    if not cuts:
        return cells
    expanded = []
    for x, y, right, low in cells:
        edges = [y, *(cut for cut in cuts if y < cut < low), low]
        expanded.extend((x, a, right, b) for a, b in zip(edges, edges[1:]))
    return GridCells(expanded, cells.xs, sorted([*cells.ys, *cuts]),
                     [*cells.warnings, 'Unruled numeric rows inferred from OCR baselines; review alignment'],
                     cells.ocr_boxes, cells.body_only, cells.header_bbox)


def reconstruct_tables(regions, words: list[OCRWord], clean, threshold=.8):
    """Assign OCR words to cells, retaining blanks and confidence diagnostics."""
    tables, warnings, assigned = [], [], set()
    for table_index, (bbox, cells) in enumerate(regions, 1):
        if isinstance(cells, GridCells) and not cells.body_only:
            cells = _split_multiline_numeric_row(cells, words)
        xs = cells.xs if isinstance(cells, GridCells) else _anchors([v for c in cells for v in (c[0], c[2])])
        ys = cells.ys if isinstance(cells, GridCells) else _anchors([v for c in cells for v in (c[1], c[3])])
        warnings.extend(f'Table {table_index}: {w}' for w in getattr(cells, 'warnings', ()))
        rows, cols = len(ys)-1, len(xs)-1
        if rows < 2 or cols < 2 or rows*cols > 100000:
            warnings.append(f'Table {table_index}: invalid or oversized grid')
            continue
        table = OCRTable(bbox, [[None]*cols for _ in range(rows)],
                         [[None]*cols for _ in range(rows)], [[None]*cols for _ in range(rows)],
                         body_only=getattr(cells, 'body_only', False),
                         header_bbox=getattr(cells, 'header_bbox', None))
        occupied = np.zeros((rows, cols), dtype=bool)
        for box in cells:
            x0, y0, x1, y1 = box
            c0, c1 = [min(range(len(xs)), key=lambda i: abs(xs[i]-v)) for v in (x0,x1)]
            r0, r1 = [min(range(len(ys)), key=lambda i: abs(ys[i]-v)) for v in (y0,y1)]
            if r1 <= r0 or c1 <= c0:
                warnings.append(f'Table {table_index}: ambiguous cell {box}')
                continue
            if np.any(occupied[r0:r1,c0:c1]):
                warnings.append(f'Table {table_index}: conflicting cell {box}; not overwritten')
                continue
            occupied[r0:r1,c0:c1] = True
            crop_box = getattr(cells, 'ocr_boxes', {}).get(box, box)
            x0,y0,x1,y1 = crop_box
            matched = []
            for i, word in enumerate(words):
                if i in assigned:
                    continue
                a,b,c,d = word.bbox
                if x0 <= (a+c)/2 < x1 and y0 <= (b+d)/2 < y1:
                    matched.append(word)
                    assigned.add(i)
            matched.sort(key=lambda w: (w.line, w.bbox[0]))
            text = ' '.join(w.text for w in matched) or None
            confidence = min((w.confidence for w in matched), default=None)
            interior = clean[y0+3:max(y0+3,y1-3), x0+3:max(x0+3,x1-3)]
            if confidence is not None and confidence < threshold:
                warnings.append(f'Table {table_index} R{r0+1}C{c0+1}: low confidence {confidence:.2f}: {text} bbox={crop_box}')
            if not matched and np.count_nonzero(interior < 128) > 8:
                warnings.append(f'Table {table_index} R{r0+1}C{c0+1}: unreadable ink, stored null bbox={crop_box}')
            if r1-r0 > 1 or c1-c0 > 1:
                table.merged_ranges.append((r0+1,c0+1,r1,c1))
            for r in range(r0,r1):
                for c in range(c0,c1):
                    table.values[r][c] = text
                    table.cell_bboxes[r][c] = box
                    table.confidences[r][c] = confidence
        if any(b is None for row in table.cell_bboxes for b in row):
            warnings.append(f'Table {table_index}: missing cell borders; review structure')
        tables.append(table)
    outside = [w for i,w in enumerate(words) if i not in assigned]
    if not tables:
        warnings.append('No closed table grid found; borderless/perspective tables require review')
    return tables, outside, warnings


def cell_interior(image, box):
    """Remove long border strokes only; retain symbols near cell edges."""
    x0,y0,x1,y1=box
    crop=image[y0:y1,x0:x1].copy()
    if not crop.size:
        return crop
    h,w=crop.shape
    ink=(crop<128).astype(np.uint8)
    horizontal=cv2.morphologyEx(ink,cv2.MORPH_OPEN,np.ones((1,max(2,round(w*.7))),np.uint8))
    vertical=cv2.morphologyEx(ink,cv2.MORPH_OPEN,np.ones((max(2,round(h*.7)),1),np.uint8))
    band=max(2,round(min(h,w)*.08))
    horizontal[band:max(band,h-band)]=0
    vertical[:,band:max(band,w-band)]=0
    mask=cv2.bitwise_or(horizontal, vertical)
    # Start with the proven inner area, then restore complete compact glyphs
    # from the edge band. Long connected grid strokes remain excluded.
    count,labels,stats,_=cv2.connectedComponentsWithStats(ink)
    keep=np.zeros_like(crop,dtype=bool)
    keep[band:h-band,band:w-band]=True
    core=ink[band:h-band,band:w-band]
    points=np.argwhere(core)
    if points.size:
        top=int(points[:,0].min())+band
        bottom=int(points[:,0].max())+band+1
        for label in range(1,count):
            x,y,cw,ch,area=stats[label]
            if cw<.5*w and ch<.5*h and y+ch>=top and y<=bottom:
                keep[labels==label]=True
        core_left=int(points[:,1].min())+band
        core_right=int(points[:,1].max())+band
        if core_left<=2*band or core_right>=w-2*band:
            detached=ink.copy()
            detached[mask>0]=0
            count,labels,stats,_=cv2.connectedComponentsWithStats(detached)
            for label in range(1,count):
                x,y,cw,ch,area=stats[label]
                if cw<.2*w and ch<.5*h and y+ch>=top and y<=bottom:
                    keep[labels==label]=True
    crop[~keep]=255

    return crop


def clean_header_crop(crop):
    """Remove isolated photo specks, retaining punctuation near the text band."""
    result = crop.copy()
    _, labels, stats, _ = cv2.connectedComponentsWithStats((crop < 128).astype(np.uint8))
    h, w = crop.shape
    components = [(i, s) for i, s in enumerate(stats[1:], 1)
                  if s[4] >= 12 and s[3] >= 8 and s[2] < w * .8
                  and not (s[3] > h * .7 and s[2] < 5)]
    if not components:
        return result
    typical = float(np.percentile([s[3] for _, s in components], 80))
    letters = [s for _, s in components if s[3] >= typical * .65]
    top = min(s[1] for s in letters)
    bottom = max(s[1] + s[3] for s in letters)
    for i, (x, y, cw, ch, area) in enumerate(stats[1:], 1):
        edge = (ch > h * .7 and cw < 5) or (cw > w * .8 and ch < 5)
        speck = area < max(3, typical * typical * .012)
        outside = y + ch < top - typical * .15 or y > bottom + typical * .15
        if edge or speck or outside:
            result[labels == i] = 255
    return result


def recognize_cells(regions, image, engine, *, text_image=None):
    """OCR a packed strip of cell interiors in one engine call, retaining coordinates."""
    patches=[]
    records=[]
    header_words=[]
    for region_index, (bbox,cells) in enumerate(regions):
        crops = getattr(cells, 'ocr_boxes', {})
        body_only = getattr(cells, 'body_only', False)
        cells = [crops.get(box, box) for box in cells]
        header_bottom=bbox[1]+2*float(np.median([c[3]-c[1] for c in cells])) if cells else bbox[1]
        median_height = float(np.median([c[3]-c[1] for c in cells])) if cells else 0
        median_width = float(np.median([c[2]-c[0] for c in cells])) if cells else 0
        top_cells = [c for c in cells if c[1] < bbox[1]+median_height*.5]
        grouped = any(c[3]-c[1] > median_height*1.5 or c[2]-c[0] > median_width*1.5 for c in top_cells)
        extended_bottom = bbox[1] + median_height * (2 if grouped else 1)
        if body_only:
            header_bottom = extended_bottom = bbox[1]

        # Requests finish in different rounds. Preserve the detector's order.
        headers = [[] for _ in cells]

        def read_cell(index):
            x0,y0,x1,y1 = cells[index]
            if y0 < extended_bottom and getattr(engine, 'header_lang', None) and text_image is not None:
                from .header_ocr import header_reads
                enhanced = yield from header_reads(text_image, (x0,y0,x1,y1))
                # The two-row header heuristic also covers numeric cells in
                # single-row headers. Keep their proven numeric OCR path.
                quality = sum(w.confidence for w in enhanced)/max(1,len(enhanced))
                if quality >= .65 and re.search(r'[A-Za-zА-Яа-я]{2,}|[DLBHØ<>≤≥]', ' '.join(w.text for w in enhanced)):
                    headers[index].extend(enhanced)
                    return
            margin=0
            crop=cell_interior(image,(x0,y0,x1,y1))
            if not crop.size:
                return
            original_crop = crop
            if y0 < header_bottom:
                crop = clean_header_crop(crop)
            ink=np.argwhere(crop<128)
            if len(ink)<8:
                return
            top,left=ink.min(0);bottom,right=ink.max(0)+1
            patch=crop[top:bottom,left:right]
            if y0 < header_bottom:
                # Keep multi-line header resolution; do not mix its lines with other cells.
                # Normalise glyph size, not cell size: photos can contain very large
                # letters after perspective correction and DPI resampling.
                _, _, stats, _ = cv2.connectedComponentsWithStats((patch < 128).astype(np.uint8))
                heights = [h for x, y, w, h, area in stats[1:]
                           if h >= 8 and w >= 2 and area >= 12 and w < patch.shape[1] * .8]
                scale = min(2., max(.2, 48 / float(np.percentile(heights, 80)))) if heights else 1.
                patch = cv2.resize(patch, None, fx=scale, fy=scale,
                                   interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
                padded=np.pad(patch,20,constant_values=255)
                recognized_header = yield padded, 6
                if not recognized_header:
                    recognized_header = yield padded, 7
                if text_image is not None:
                    # Local Otsu sees the original tonal information rather than
                    # the adaptive mask used to detect table borders.
                    inset = max(3, round(min(x1-x0, y1-y0) * .08))
                    gray = text_image[y0+inset:y1-inset, x0+inset:x1-inset]
                    local = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY+cv2.THRESH_OTSU)[1]
                    local_words = yield np.pad(local, 20, constant_values=255), 6
                    if local_words:
                        recognized_header = local_words
                        top, left, scale = inset, inset, 1.
                # Compare independent image preparations; do not silently replace
                # a good baseline by a failed cleanup or resampling result.
                baseline = original_crop
                if baseline.shape[1] > 350 and min(baseline.shape) >= 7:
                    baseline = cv2.medianBlur(baseline, 7)
                points = np.argwhere(baseline < 128)
                disagreement = False
                if len(points) >= 8:
                    bt, bl = points.min(0)
                    bb, br = points.max(0) + 1
                    padded = np.pad(baseline[bt:bb, bl:br], 20, constant_values=255)
                    baseline_words = yield padded, 6
                    disagreement = (' '.join(w.text for w in baseline_words) !=
                                    ' '.join(w.text for w in recognized_header))
                    def score(words):
                        count = sum(len(w.text) for w in words)
                        return sum(w.confidence * len(w.text) for w in words) / max(1, count)
                    if score(baseline_words) >= score(recognized_header):
                        recognized_header = baseline_words
                        top, left, scale = bt, bl, 1.
                for word in recognized_header:
                    a,b,c,d=word.bbox
                    headers[index].append(OCRWord(word.text,
                        (round(x0+left+(a-20)/scale),round(y0+top+(b-20)/scale),
                         round(x0+left+(c-20)/scale),round(y0+top+(d-20)/scale)),
                        min(word.confidence, .79) if disagreement else word.confidence,word.line))
                return
            # Preserve multi-line glyph resolution instead of squeezing the
            # complete cell (possibly several lines) into sixty pixels.
            scale=min(1.,60/max(1.,glyph_height(patch)))
            patch=cv2.resize(patch,None,fx=scale,fy=scale)
            patches.append((patch,x0+margin+left,y0+margin+top,scale))
            records.append((region_index, (x0,y0,x1,y1)))

        run_cell_reads(range(len(cells)), read_cell, engine, limit=32)
        header_words.extend(word for words in headers for word in words)
    if not patches:
        return header_words
    width=max(p[0].shape[1] for p in patches)+40
    readings=[[] for _ in patches]
    recognized=set()
    # Tesseract rejects a side >=32767 even below the pixel-area limit.
    # Process bounded strips and keep placement indices across every batch.
    limit=min(30000,40_000_000//width)
    batches=[]; batch=[]; height=0
    for index,item in enumerate(patches):
        needed=item[0].shape[0]+40
        if needed>limit or width>=32767:
            raise ValueError('Cell OCR montage exceeds pixel limit')
        if batch and height+needed>limit:
            batches.append((batch,height));batch=[];height=0
        batch.append((index,item));height+=needed
    if batch:
        batches.append((batch,height))
    for batch,height in batches:
        strip=np.full((height,width),255,np.uint8)
        placements=[];offset=0
        for index,(patch,x,y,scale) in batch:
            h,w=patch.shape
            strip[offset+20:offset+20+h,20:20+w]=patch
            placements.append((index,offset+20,offset+20+h,x,y,scale))
            offset+=h+40
        for word in engine.recognize(strip,psm=6):
            a,b,c,d=word.bbox
            for index,top,bottom,x,y,scale in placements:
                if top <= (b+d)/2 <= bottom:
                    recognized.add(index)
                    readings[index].append(OCRWord(word.text,(round(x+(a-20)/scale),round(y+(b-top)/scale),
                        round(x+(c-20)/scale),round(y+(d-top)/scale)),word.confidence,(index,*word.line[1:])))
                    break
    def read_missing(index):
        patch,x,y,scale = patches[index]
        padded=np.pad(patch,20,constant_values=255)
        words = yield padded, 7
        for word in words:
            a,b,c,d=word.bbox
            readings[index].append(OCRWord(word.text,(round(x+(a-20)/scale),round(y+(b-20)/scale),
                round(x+(c-20)/scale),round(y+(d-20)/scale)),word.confidence,(100000+index,1,1)))
    run_cell_reads([i for i in range(len(patches)) if i not in recognized], read_missing, engine)
    readings=refine_numeric_cells(records,readings,image,text_image,engine)
    return header_words + [word for words in readings for word in words]
