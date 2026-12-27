"""Trace one original page of book 2. See docs/diagnostics/README.md."""
import argparse
import json
import logging
import sys
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
import pymupdf
from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "normatives"
REPORTS = ROOT / "reports" / "diagnostics"
sys.path.insert(0, str(ROOT))
import normdoc2json.ocr as ocr
import normdoc2json.ocr_tables as tables
import normdoc2json.numeric_ocr as numeric
from norm_importer.cli import process_single_file


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2,
                              default=lambda v: v.item()), encoding="utf-8")


def words(items):
    return [[w.text, round(w.confidence, 6)] for w in items]


def geometry_probe(grids, ref, by_box):
    """Page-specific control. Use contour positions only, never OCR text to align rows."""
    full = max(grids, key=lambda g: len(g["boxes"]))
    body = [box for box in full["boxes"] if box[1] > 530]
    diameters = sorted((b for b in body if b[0] < 300), key=lambda b: b[1])
    regular = sorted((b for b in body if b[0] >= 300), key=lambda b: b[1])
    width = len(ref["axis"]) + 1
    if len(regular) != width * len(ref["rows"]) or len(diameters)*2 != len(ref["rows"]):
        raise ValueError("Unexpected contour count for page 44 at 300 dpi")
    rows = [sorted(regular[i:i+width]) for i in range(0,len(regular),width)]
    slopes = [np.polyfit([b[0] for b in row], [b[1] for b in row], 1)[0] for row in rows]
    slope = float(np.median(slopes))
    corrected = [(x,round(y-slope*(x-525)),w,h) for x,y,w,h in body]
    def shape(boxes):
        return [len(tables._cell_anchors(boxes, axis))-1 for axis in (1,0)]
    comparisons = []
    for i, row in enumerate(rows):
        for j,(x,y,w,h) in enumerate([diameters[i//2], *row]):
            box = (x,y,x+w,y+h)
            item = by_box.get(box)
            expected = ref["rows"][i][j]
            text = " ".join(v[0] for v in item["after"]) if item else None
            try:
                number = float(text.replace(",", ".")) if text else None
            except ValueError:
                number = None
            status = ("no_exact_crop" if not item else "dash" if expected is None else
                      "ok" if number == expected else "mismatch")
            comparisons.append(dict(row=i+1,column=j+1,box=box,expected=expected,text=text,status=status))
    return dict(body_contours=len(body), body_only=shape(body), slope=slope,
                body_after_y_correction=shape(corrected), comparisons=comparisons)


def compare48(table, export, ref):
    rows = ref["rows"]
    matrix = export["values_matrix"]
    if np.shape(matrix) != (len(rows), len(ref["axis"])+1) or export["rows_range"] != [r[0] for r in rows]:
        raise ValueError("Check page 48 dimensions and diameter axis before positional comparison")
    offset = len(table.values)-len(rows)
    if [r[0] for r in table.values[offset:]] != [str(int(r[0])) for r in rows]:
        raise ValueError("OCR and reference diameters differ")
    comparisons = []
    for i, row in enumerate(rows):
        for j, expected in enumerate(row[1:]):
            actual = matrix[i][j]
            comparisons.append(dict(id=f"r{offset+i+1:02}_c{j+2:02}", diameter=row[0],
                length=ref["axis"][j-1] if j else None, field="time" if j else "depth",
                expected=expected, actual=actual, match=expected == actual))
    return dict(header_rows=offset, header_length_boxes=len(set(table.cell_bboxes[offset-2][2:])),
                body_length_boxes=len(set(table.cell_bboxes[-1][2:])),
                comparisons=comparisons)


def compare_body(table, region, export, ref, grids, images, out, number):
    """Compare global grid anchors with independent body contours."""
    diameters = [r[0] for r in ref["rows"]]
    if export["rows_range"] != diameters:
        raise ValueError("Unexpected diameter axis")
    indices = [i for i,row in enumerate(table.values) if row[0] in {str(int(d)) for d in diameters}]
    if [float(table.values[i][0]) for i in indices] != diameters:
        raise ValueError("OCR diameters differ from the reference")
    body = [table.cell_bboxes[i] for i in indices]
    top, bottom = body[0][0][1], body[-1][0][3]
    full = next(g for g in grids if list(g["xs"]) == list(region.xs))
    boxes = full["boxes"]
    body_boxes = [b for b in boxes if top < b[1]+b[3]/2 < bottom]
    anchors = tables._cell_anchors(body_boxes, 0)
    matrix = export["values_matrix"]
    if len(matrix) != len(body):
        raise ValueError("Export and OCR grid widths differ")
    # Never collapse equal numbers. Require the exact same physical rectangle
    # on both sides of a divider for every data row.
    duplicates = []
    canvas = cv2.cvtColor(images["gray"], cv2.COLOR_GRAY2RGB)
    for j,x in enumerate(region.xs[1:-1],1):
        if not all(row[j] and row[j] == row[j-1] for row in body):
            continue
        if j == 1 or any(abs(x-a) < 10 for a in anchors):
            raise ValueError("Duplicate candidate conflicts with body geometry")
        sources = [b for b in boxes if min(abs(b[0]-x),abs(b[0]+b[2]-x)) < 10]
        duplicates.append(dict(x=x, ocr_columns=[j,j+1], raw_columns=[j-1,j],
                               sources=sources, body_boxes=[row[j] for row in body],
                               pairs=[table.values[i][j-1:j+1] for i in indices]))
        cv2.line(canvas,(x,region.ys[0]),(x,bottom),(225,30,30),3)
    for x in anchors:
        cv2.line(canvas,(x,top),(x,bottom),(0,140,110),2)
    Image.fromarray(canvas).crop((region.xs[0]-25,region.ys[0]-25,region.xs[-1]+25,bottom+25)).save(out/"dividers.png")
    excluded = {item["raw_columns"][1] for item in duplicates}
    raw_width = len(region.xs)-2
    if not all(len(row) == raw_width-len(excluded) for row in matrix):
        raise ValueError("Export still differs from independent contour widths")
    projected = matrix
    expected = [r[1:] for r in ref["rows"]]
    retained = [j for j in range(1,raw_width+1) if j not in excluded]
    if len(retained) != len(expected[0]):
        raise ValueError("Body projection cannot be aligned to the reference")
    extra = {}
    if number == 50:
        from norm_importer import grid_mapper, schema
        from norm_importer.notes_parser import clean_ocr_numeric_token
        raw = table.values[indices[0]][1]
        tests = {}
        for token in (raw, "1..1,8", "1…1,8", "1–1,8"):
            result = dict(cleaned=clean_ocr_numeric_token(token),
                          interval_pattern=bool(grid_mapper.INTERVAL_PATTERN.fullmatch(token)))
            try:
                result["parsed"] = schema._parse_and_validate_cell(token)
            except ValueError as exc:
                result["error"] = str(exc)
            tests[token] = result
        extra.update(range_tests=tests,depth_boxes=len({r[1] for r in body}),
                     depth_text=[table.values[i][1] for i in indices])
        for r in expected:
            if isinstance(r[0],str):
                r[0] = [float(v) for v in r[0].split("..")]
    comparisons = []
    for i, row in enumerate(expected):
        for j,value in enumerate(row):
            col = retained[j]
            comparisons.append(dict(id=f"r{indices[i]+1:02}_c{col+1:02}",diameter=diameters[i],
                length=ref["axis"][j-1] if 1 <= j <= len(ref["axis"]) else None,
                expected=value,actual=projected[i][j],match=value==projected[i][j]))
    save(out/"projection.json",dict(diameters=diameters, projected=projected, expected=expected))
    header = table.cell_bboxes[indices[0]-2]
    length_boxes = {box for box in header if box and anchors[2] <= (box[0]+box[2])/2 < anchors[2+len(ref["axis"])]}
    if number in (43,50):
        _,y0,_,y1 = header[2]
        ink = 255-images["binary"]
        counts = {}
        for size in (max(40, ink.shape[0]//25),25):
            mask = cv2.morphologyEx(ink,cv2.MORPH_OPEN,np.ones((size,1),np.uint8))
            counts[size] = [x for x in anchors[3:-1] if tables._edge_support(mask,x,y0,y1,horizontal=False)>.7]
        extra.update(header_y=[y0,y1],header_dividers_by_kernel=counts)
    return dict(body_y=[top,bottom], body_anchors=anchors, duplicates=duplicates,
                width_ok=all(len(r)==len(expected[0]) for r in matrix),
                projected_shape=[len(projected),len(projected[0])], projected_matches=projected == expected,
                length_header_boxes=len(length_boxes), comparisons=comparisons, **extra)


def extract_page(out, number, pdf):
    page_id = f"b2_p{number:04}"
    if pdf is None:
        manifest = json.loads((FIXTURES / "manifest.json").read_text("utf8"))
        spec = next(p for p in manifest["pages"] if p["id"] == page_id)
        pdf = FIXTURES / spec["pdf"]
        number = spec["fixture_page"]
    source = out / "input.pdf"
    if pdf.resolve() == source.resolve():
        raise ValueError("Choose an output directory separate from the source PDF")
    with pymupdf.open(pdf) as book, pymupdf.open() as single:
        index = 0 if len(book) == 1 else number - 1
        if not 0 <= index < len(book):
            raise ValueError(f"Page {number} outside {pdf}")
        single.insert_pdf(book, from_page=index, to_page=index)
        single.save(source)
    return source


def main(out, number, pdf=None):
    key = f"b2_p{number:04}"
    ref = json.loads((HERE / "reference.json").read_text("utf8"))[key]
    out.mkdir(parents=True, exist_ok=True)
    source = extract_page(out, number, pdf)
    cells = out / "cells"
    cells.mkdir(exist_ok=True)
    save(out / "reference.json", dict(page=key, axis=ref["axis"], rows=ref["rows"]))
    images, grids, readings, pages, strips = {}, [], [], [], []
    preprocess, detect, refine = ocr.preprocess_page, ocr.detect_grid, tables.refine_numeric_cells
    iterate, recognize = ocr.iter_ocr_pages, ocr.TesseractEngine.recognize
    build = tables._grid_cells

    def prepare(*args, **kwargs):
        p = preprocess(*args, **kwargs)
        images.update(gray=p.grayscale, binary=p.image)
        return p

    def grid(contours, horizontal, vertical):
        result = build(contours, horizontal, vertical)
        grids.append(dict(xs=result.xs, ys=result.ys, boxes=[cv2.boundingRect(c) for c in contours]))
        return result

    def inspect_grid(image):
        regions, clean = detect(image)
        images["clean"] = clean
        images["regions"] = dict(regions)
        return regions, clean

    def read(engine, image, *args, **kwargs):
        result = recognize(engine, image, *args, **kwargs)
        # recognize_cells packs the wide header along with the numbers on page 48.
        if sys._getframe(1).f_locals.get("strip") is image:
            strips.append((image, result))
        return result

    def inspect_cells(records, initial, *args):
        before = [words(w) for w in initial]
        final = refine(records, initial, *args)
        for (_, box), b, a in zip(records, before, final):
            readings.append(dict(box=box, before=b, after=words(a)))
        return final

    def capture(*args, **kwargs):
        for page in iterate(*args, **kwargs):
            pages.append(page)
            yield page

    with (patch.object(ocr, "preprocess_page", prepare), patch.object(ocr, "detect_grid", inspect_grid),
          patch.object(tables, "_grid_cells", grid), patch.object(tables, "refine_numeric_cells", inspect_cells),
          patch.object(ocr, "iter_ocr_pages", capture), patch.object(ocr.TesseractEngine, "recognize", read)):
        doc = process_single_file(source, "rus+eng", False, logging.getLogger())
    doc.to_json_file(str(out / "export.json"))
    save(out / "trace.json", dict(page=asdict(pages[0]), grids=grids, readings=readings))
    table = pages[0].tables[0]
    region = images["regions"][table.bbox]
    export = json.loads((out / "export.json").read_text("utf8"))["cards"][0]["table_grid"]
    for name in ("gray", "binary", "clean"):
        Image.fromarray(images[name]).save(out / (name + ".png"))
    canvas = cv2.cvtColor(images["gray"], cv2.COLOR_GRAY2RGB)
    for x in region.xs:
        cv2.line(canvas, (x, region.ys[0]), (x, region.ys[-1]), (235, 45, 50), 1)
    for y in region.ys:
        cv2.line(canvas, (region.xs[0], y), (region.xs[-1], y), (0, 130, 220), 1)
    Image.fromarray(canvas).save(out / "grid.png")
    by_box = {tuple(r["box"]): r for r in readings}
    if number in (43,50,77):
        probe = compare_body(table, region, export, ref, grids, images, out, number)
    elif number == 44:
        probe = geometry_probe(grids, ref, by_box)
    else:
        probe = compare48(table, export, ref)
    if number == 48:
        # Count internal separators surviving vertical opening in the short length row.
        ink = 255-images["binary"]
        counts = {}
        for size in (max(40, ink.shape[0]//25), 25):
            mask = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((size,1),np.uint8))
            counts[size] = [x for x in region.xs[3:-1]
                if tables._edge_support(mask,x,803,839,horizontal=False) > .7]
            Image.fromarray(255-mask[790:850,580:1975]).save(out / f"vertical_{size}.png")
        probe["header_dividers_by_kernel"] = counts
    save(out / "geometry.json", probe)
    preview = Image.fromarray(images["gray"])
    if number == 44:
        preview = preview.crop((100,330,1900,1240)).resize((1170,592))
    elif number == 48:
        preview = preview.crop((175,735,1990,1280))
    elif number in (43,50):
        preview = preview.crop((region.xs[0]-20,region.ys[5]-20,region.xs[-1]+20,region.ys[-1]+20))
    else:
        preview = preview.crop((160,155,2330,1460))
    preview.save(out / "table.png")
    details = []
    for i, row in enumerate(table.cell_bboxes, 1):
        for j, box in enumerate(row, 1):
            if box is None:
                continue
            crop = region.ocr_boxes.get(box, box)
            item = by_box.get(tuple(crop))
            if item is None:
                continue
            name = f"r{i:02}_c{j:02}"
            x,y,u,v = crop
            interior = tables.cell_interior(images["binary"], crop)
            stages = [images[k][y:v,x:u] for k in ("gray","binary","clean")] + [interior]
            Image.fromarray(np.hstack(stages)).save(cells / (name + ".png"))
            details.append(dict(id=name, grid_box=box, **item))
    save(out / "cells.json", details)
    engine = ocr.TesseractEngine()
    for n,(strip, _) in enumerate(strips):
        Image.fromarray(strip).save(out / f"strip{n}.png")
    summary = dict(source=str(source), xs=region.xs, ys=region.ys,
                   geometry={k:v for k,v in probe.items() if k != "comparisons"},
                   expected=[len(ref["rows"]),len(ref["rows"][0])-1],
                   exported=[len(export["values_matrix"]),len(export["values_matrix"][0])], first_row=export["values_matrix"][0])
    if number == 44:
        target = next(d for d in details if d["box"][0] < 705 < d["box"][2] and d["box"][1] < 575 < d["box"][3])
        summary.update(target=target, tests=experiment(target, images, strips, engine, out))
    elif number in (43,48):
        lookup = {d["id"]:d for d in details}
        cases = []
        for check in probe["comparisons"]:
            # Include neighbouring correct decimals and a successful production retry.
            controls = {"r14_c05","r14_c10","r14_c12"} if number == 48 else {"r13_c07","r14_c07","r14_c08"}
            if check["match"] and check["id"] not in controls:
                continue
            target = lookup[check["id"]]
            folder = out / target["id"]
            folder.mkdir(exist_ok=True)
            tests = experiment(target, images, strips, engine, folder)
            if number == 43:
                # The comma can reach the last four rows. Avoid a fixed inset.
                cell = tables.cell_interior(images["binary"],target["box"])
                ys,xs = np.where(cell < 128)
                ink = cell[ys.min():ys.max()+1,xs.min():xs.max()+1]
                big = np.pad(cv2.resize(ink,None,fx=3,fy=3,interpolation=cv2.INTER_CUBIC),
                             20,constant_values=255)
                for size in (1,3,5):
                    thin = cv2.dilate(big,np.ones((size,size),np.uint8))
                    Image.fromarray(thin).save(folder / f"thin_{size}.png")
                    tests[f"thin_{size}"] = words(engine.recognize(thin,psm=7))
            else:
                tests["gray_variants"] = gray_variants(target, images["gray"], engine, folder)
            cases.append(dict(**check, target=target, tests=tests))
        summary.update(cases=cases)
    save(out / "summary.json", summary)
    print(out / "summary.json")
    return summary


def gray_variants(target, gray, engine, folder):
    """Keep the original tones and remove a fixed border on this 300 dpi table."""
    x,y,u,v = target["box"]
    crop = gray[y+6:v-6,x+6:u-6]
    tests = {}
    for scale in (2,4):
        enlarged = cv2.resize(crop,None,fx=scale,fy=scale,interpolation=cv2.INTER_CUBIC)
        for threshold in (None,110):
            image = enlarged if threshold is None else cv2.threshold(enlarged,threshold,255,cv2.THRESH_BINARY)[1]
            key = f"x{scale}_{threshold or 'gray'}"
            Image.fromarray(image).save(folder / (key+".png"))
            tests[key] = words(engine.recognize(image,psm=7))
    return tests


def experiment(target, images, strips, engine, out):
    x,y,u,v = target["box"]
    interior = tables.cell_interior(images["binary"], target["box"])
    top,left = np.argwhere(interior < 128).min(0)
    bottom,right = np.argwhere(interior < 128).max(0)+1
    glyph = interior[top:bottom,left:right]
    tests = {}
    for n,(strip, result) in enumerate(strips):
        if strip.shape[1] < glyph.shape[1] or strip.shape[0] < glyph.shape[0]:
            continue
        scores = cv2.matchTemplate(strip, glyph, cv2.TM_SQDIFF_NORMED)
        score,_,(a,b),_ = cv2.minMaxLoc(scores)
        h,w = glyph.shape
        if not np.array_equal(strip[b:b+h,a:a+w],glyph):
            continue
        tests["strip"] = dict(index=n,x=a,y=b, words=words([word for word in result if b <= (word.bbox[1]+word.bbox[3])/2 <= b+h]))
        isolated = strip[b-20:b+h+20,:]
        Image.fromarray(isolated).save(out / "isolated.png")
        for mode in (6,7,13):
            tests[f"isolated_{mode}"] = words(engine.recognize(isolated, psm=mode))
    for label in ("binary","gray"):
        retry = numeric.retry_patch(images[label][y:v,x:u])
        if retry:
            Image.fromarray(retry[0]).save(out / (label+"_retry.png"))
            tests[label] = words(engine.recognize(retry[0],psm=7))
    return tests

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--page",type=int,choices=(43,44,48,50,77),default=44)
    parser.add_argument("--check-width",action="store_true",help="Exit 1 on a matrix width mismatch")
    parser.add_argument("--out",type=Path)
    parser.add_argument("--input", type=Path, help="Original full book 2 PDF or single-page PDF")
    logging.disable(logging.WARNING)
    args = parser.parse_args()
    summary = main(args.out or REPORTS / f"results{args.page}", args.page, args.input)
    if args.check_width and summary["exported"][1] != summary["expected"][1]:
        raise SystemExit(f"Expected {summary['expected'][1]} columns after diameter, got {summary['exported'][1]}")
