"""Read header pixels without guessing symbols from expected axis labels."""
from dataclasses import replace
from functools import lru_cache
import cv2
import numpy as np


def _normalized_ink(mask):
    y, x = np.nonzero(mask)
    return cv2.resize(mask[y.min():y.max()+1, x.min():x.max()+1].astype(np.float32),
                      (32, 32), interpolation=cv2.INTER_AREA)


@lru_cache(maxsize=1)
def _comparison_shapes():
    """Analytic stroke shapes, independent of fonts, documents and axis values."""
    shapes = []
    for direction in ('<', '>'):
        for inclusive in (False, True):
            variants = []
            for thickness in (4, 6, 8, 10):
                for bottom in (30, 34, 38):
                    for gap in (0, 4, 8):
                        mask = np.zeros((64, 64), np.uint8)
                        points = [(44, 12), (12, (12+bottom)//2), (44, bottom)]
                        if direction == '>':
                            points = [(56-x, y) for x, y in points]
                        cv2.polylines(mask, [np.array(points)], False, 1, thickness)
                        if inclusive:
                            cv2.line(mask, (12, bottom+gap), (44, bottom+gap), 1, thickness)
                        variants.append(_normalized_ink(mask))
            shapes.append(np.stack(variants))
    return np.stack(shapes)


def _joined_comparison(mask, direction):
    """Accept a fused angle/bar only with a clear advantage over a strict sign."""
    height, width = mask.shape
    if height < 8 or width < 6 or not .4 <= width / height <= 1.6:
        return None
    ink = _normalized_ink(mask)
    shapes = _comparison_shapes()
    scores = (np.minimum(ink, shapes).sum(axis=(-2, -1)) /
              np.maximum(ink, shapes).sum(axis=(-2, -1))).max(axis=1)
    best = int(scores.argmax())
    # Order: <, ≤, >, ≥. A dollar or a letter must not be accepted just because
    # it has a dark baseline; both the angle and the lower stroke must match.
    if best not in (1, 3) or scores[best] < .78:
        return None
    if scores[best] - max(np.delete(scores, best)) < .12:
        return None
    symbol = '≤' if best == 1 else '≥'
    if direction in '<>' and direction != ('<' if best == 1 else '>'):
        return None
    return symbol


def restore_comparison_bars(image, words):
    """Recover ≤/≥ from detached or fused strokes in the original gray crop.

    Tesseract fast rus/eng/Latin lack these characters. Never turn a bare
    comparison into an inclusive one based on the table's numeric values.
    """
    _, binary = cv2.threshold(image, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(binary)
    result = []
    for word in words:
        if not any(s in word.text for s in '<>$') or '<=' in word.text or '>=' in word.text:
            result.append(word)
            continue
        x0, y0, x1, y1 = word.bbox
        height = y1 - y0
        margin = max(2, round(height * .3))
        nearby = [(i, int(x), int(y), int(w), int(h), int(area))
                  for i, (x,y,w,h,area) in enumerate(stats[1:], 1)
                  if x >= x0-margin and x+w <= x1+margin and y >= y0-margin
                  and y+h <= y1+margin and area >= 3]
        glyphs = sorted((s for s in nearby if s[4] >= height*.45), key=lambda s: s[1])
        chars = list(word.text)
        # Do not guess character positions when letters touch or split. This
        # also handles <20 and multiple operators in one OCR token independently.
        if len(glyphs) != len(chars):
            result.append(word)
            continue
        for index, (char, (label, x, y, w, h, _)) in enumerate(zip(chars, glyphs)):
            if char not in '<>$':
                continue
            symbol = _joined_comparison(labels[y:y+h, x:x+w] == label, char)
            if symbol is None and char in '<>':
                detached = any(
                    w >= height*.4 and .55*w <= bw <= 1.4*w
                    and bh <= height*.25 and bw >= 3*bh
                    and abs(bx-x) <= w*.3 and 0 <= by-(y+h) <= height*.3
                    and ba >= bw*bh*.65
                    for _, bx, by, bw, bh, ba in nearby)
                if detached:
                    symbol = '≤' if char == '<' else '≥'
            if symbol:
                chars[index] = f' {symbol} '
        text = ' '.join(''.join(chars).split())
        result.append(replace(word, text=text, confidence=min(word.confidence, .79))
                      if text != word.text else word)
    return result


def read_header(gray, box, engine):
    """Recognize one header outside the table scheduler."""
    from .cell_reads import read_single
    return read_single(header_reads(gray, box), engine)


def header_reads(gray, box):
    """Keep the grayscale glyphs and map OCR rectangles back to page pixels."""
    x0,y0,x1,y1 = box
    inset = max(3, round(min(x1-x0, y1-y0)*.08))
    crop = gray[y0+inset:y1-inset, x0+inset:x1-inset]
    if not crop.size:
        return []
    _, ink = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY_INV+cv2.THRESH_OTSU)
    _, _, stats, _ = cv2.connectedComponentsWithStats(ink)
    heights = [h for x,y,w,h,a in stats[1:] if h >= 8 and w >= 3 and a >= 15
               and h < crop.shape[0]*.85 and w < crop.shape[1]*.5]
    typical = float(np.percentile(heights, 75)) if heights else 40.
    scale = min(1., 40./typical)
    # Local thresholding is necessary for shaded phone photographs: the OCR
    # engine's own page threshold can leave the background darker than glyphs.
    candidates = []
    for candidate_scale in dict.fromkeys((scale, 1.)):
        resized = cv2.resize(crop, None, fx=candidate_scale, fy=candidate_scale,
                             interpolation=cv2.INTER_AREA)
        local = cv2.threshold(resized,0,255,cv2.THRESH_BINARY+cv2.THRESH_OTSU)[1]
        padded = np.pad(local,20,constant_values=255)
        words = yield padded, 'header'
        count = sum(len(w.text) for w in words)
        score = sum(w.confidence*len(w.text) for w in words)/max(1,count)
        candidates.append((score,words,padded,candidate_scale))
        if score >= .93:
            break
    if .65 <= max(c[0] for c in candidates) < .93:
        # One bounded fallback for uneven light. Keep native resolution: reducing
        # a blurred character first can erase the distinction between а and з.
        block = max(3, round(typical*.7) | 1)
        local = cv2.adaptiveThreshold(crop, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                      cv2.THRESH_BINARY, block, 9)
        padded = np.pad(local, 20, constant_values=255)
        words = yield padded, 'header'
        count = sum(len(w.text) for w in words)
        score = sum(w.confidence*len(w.text) for w in words)/max(1, count)
        if words and min(w.confidence for w in words) >= .5:
            candidates.append((score, words, padded, 1.))
    _, words, padded, scale = max(candidates,key=lambda item:item[0])
    # Classify symbols before downsampling/thresholding loses their lower stroke.
    words = [replace(w, bbox=tuple(round((v-20)/scale) for v in w.bbox)) for w in words]
    words = restore_comparison_bars(crop, words)
    return [replace(w, bbox=(x0+inset+w.bbox[0], y0+inset+w.bbox[1],
                             x0+inset+w.bbox[2], y0+inset+w.bbox[3])) for w in words]
