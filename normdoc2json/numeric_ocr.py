"""Conservative second reads of uncertain scalar cells, without guessing digits."""
from collections import Counter
from dataclasses import replace
import re
import subprocess

import cv2
import numpy as np

from .cell_reads import read_single, run_cell_reads


def scalar_text(words):
    """Only a complete single token is a scalar; never strip punctuation/signs."""
    if len(words) != 1:
        return None
    text = words[0].text.strip().replace(',', '.')
    return text if re.fullmatch(r'[+-]?\d+(?:\.\d+)?', text) else None


def glyph_height(patch):
    _, _, stats, _ = cv2.connectedComponentsWithStats((patch < 128).astype(np.uint8))
    heights = [h for x, y, w, h, area in stats[1:]
               if h >= 5 and w >= 2 and area >= 10 and w < 4*h]
    return float(np.median(heights)) if heights else float(patch.shape[0])


def retry_patch(crop):
    """Erase long edge strokes, retaining short signs and detached decimals."""
    if not crop.size or min(crop.shape) < 3:
        return None
    binary = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    ink = (binary < 128).astype(np.uint8)
    h, w = ink.shape
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN,
                                 np.ones((1, max(2, round(w * .75))), np.uint8))
    vertical = cv2.morphologyEx(ink, cv2.MORPH_OPEN,
                               np.ones((max(2, round(h * .8)), 1), np.uint8))
    by, bx = max(1, round(h * .2)), max(1, round(w * .15))
    horizontal[by:h-by] = 0
    vertical[:, bx:w-bx] = 0
    binary[(horizontal | vertical) > 0] = 255
    # Broken rules are shorter than the morphology kernels. Remove detached
    # edge fragments using their shape and position, not their OCR spelling.
    _, labels, stats, _ = cv2.connectedComponentsWithStats((binary < 128).astype(np.uint8))
    glyphs = [s for s in stats[1:] if s[3] >= 5 and s[2] >= 3
              and s[4] >= 10 and .15*s[3] <= s[2] <= 3*s[3]
              and s[0] > 2 and s[0]+s[2] < w-2]
    if glyphs:
        typical = float(np.median([s[3] for s in glyphs]))
        substantial = [s for s in glyphs if s[3] >= typical*.65]
        top = min(s[1] for s in substantial)
        bottom = max(s[1]+s[3] for s in substantial)
        for i,(x,y,cw,ch,area) in enumerate(stats[1:],1):
            edge_vertical = (x <= 2 or x+cw >= w-2) and cw <= max(2,typical*.12)
            outside_text = y+ch < top or y > bottom+typical*.2
            edge_horizontal = ch < typical*.25 and outside_text
            if edge_vertical or edge_horizontal:
                binary[labels == i] = 255
    points = np.argwhere(binary < 128)
    if len(points) < 8:
        return None
    top, left = points.min(0)
    bottom, right = points.max(0) + 1
    patch = binary[top:bottom, left:right]
    scale = min(3., max(.25, 40. / max(1., glyph_height(patch))))
    patch = cv2.resize(patch, None, fx=scale, fy=scale,
                       interpolation=cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA)
    return np.pad(patch, 20, constant_values=255), int(left), int(top), scale


def choose_read(baseline, attempts):
    """Require agreement to replace a valid number with a different number."""
    original = scalar_text(baseline)
    raw = ' '.join(w.text for w in baseline)
    fragments = re.findall(r'[+-]?\s*\d+(?:[.,]\d+)?', raw)
    hint = re.sub(r'\s+', '', fragments[0]).replace(',', '.') if len(fragments) == 1 else None
    valid = [words for words in attempts if scalar_text(words) is not None]
    votes = Counter(scalar_text(words) for words in valid)
    chosen = baseline
    if votes:
        value, count = votes.most_common(1)[0]
        candidates = [words for words in valid if scalar_text(words) == value]
        best = max(candidates, key=lambda words: words[0].confidence)
        # A single clean read may confirm the number surrounded by noise.
        # Changing digits, signs or decimal placement needs two preparations.
        if (count >= 2 and (original != value or not baseline)) or (
                original is None and len(votes) == 1 and value == hint and best[0].confidence >= .8):
            chosen = best
    changed = ' '.join(w.text for w in chosen) != ' '.join(w.text for w in baseline)
    disputed = any(' '.join(w.text for w in words) != ' '.join(w.text for w in baseline)
                   for words in attempts if words)
    if changed or disputed:
        return [replace(w, confidence=min(w.confidence, .79)) for w in chosen]
    return chosen


def _check_leading_one(crop, original, engine):
    return read_single(_leading_one_reads(crop, original), engine)


def _read_low_separator(gray, original, engine):
    return read_single(_separator_reads(gray, original), engine)


def _leading_one_reads(crop, original):
    """Check a narrow first glyph before enlargement distorts its strokes."""
    if not original or not re.fullmatch(r'\d+(?:\.\d+)?', original):
        return None
    binary = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    stats = cv2.connectedComponentsWithStats((binary < 128).astype(np.uint8))[2]
    parts = sorted(stats[1:].tolist())
    if len(parts) < 3:
        return None
    _, top, width, height, area = parts[0]
    if height < 12 or width > .38 * height or area < .6 * width * height:
        return None
    # Require one detached low separator and a single line of full digits.
    small = [i for i, part in enumerate(parts) if part[3] < .65 * height]
    if len(small) != 1 or small[0] == len(parts)-1:
        return None
    comma = small[0]
    _, y, w, h, _ = parts[comma]
    if y < top + .6*height or y+h < top+height or w > .45*height:
        return None
    if any(abs(y-top) > .25*height or abs(h-height) > .35*height
           for i, (_, y, _, h, _) in enumerate(parts) if i != comma):
        return None
    # Allow only a missing leading digit or a substitution at that position.
    # Neither the digit nor the decimal point is inserted by geometry alone.
    if np.array_equal(crop, binary):
        return None
    votes = []
    # In short cells the comma reaches the lower edge. Smoothing preserves
    # the tail better than thresholding when the margin is only two pixels.
    second = cv2.GaussianBlur(crop, (3, 3), 0) if crop.shape[0] < 40 else binary
    for patch in (crop, second):
        try:
            words = (yield patch, 7)
        except (RuntimeError, TimeoutError, subprocess.TimeoutExpired):
            return None
        value = scalar_text(words)
        if not value or words[0].confidence < .8 or not value.startswith('1'):
            return None
        if len(value) != len(parts) or value.find('.') != comma:
            return None
        if not (comma > 1 and original == value[1:].replace('.', '') or
                ('.' in original and original[1:] == value[1:])):
            return None
        votes.append(value)
    return votes[0] if votes[0] == votes[1] else None


def _separator_reads(gray, original):
    """Recheck a detached low mark between digits before tight cropping."""
    if not original or not re.fullmatch(r'\d{2,}', original):
        return None
    crop = gray[3:-3, 3:-3]
    binary = cv2.threshold(crop, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    parts = sorted(cv2.connectedComponentsWithStats((binary < 128).astype(np.uint8))[2][1:].tolist())
    if len(parts) != len(original) + 1 or np.array_equal(crop, binary):
        return None
    height = max(p[3] for p in parts)
    small = [i for i, p in enumerate(parts) if p[3] < .6 * height]
    if height < 12 or len(small) != 1 or not 0 < small[0] < len(original):
        return None
    pos = small[0]
    x, y, w, h, area = parts[pos]
    if (w > .45 * height or area < 5 or x < parts[pos-1][0] + parts[pos-1][2]
            or x + w > parts[pos+1][0]):
        return None
    if any(hh < .75 * height or y < top + .6 * hh or y+h <= top+hh
           for i, (_, top, _, hh, _) in enumerate(parts) if i != pos):
        return None
    margin = round(.4 * height)
    left = max(0, parts[0][0] - margin)
    right = parts[-1][0] + parts[-1][2] + margin
    for source in (crop, binary):
        patch = np.pad(source[:, left:right], 12, constant_values=255)
        try:
            words = (yield patch, 7)
        except (RuntimeError, TimeoutError, subprocess.TimeoutExpired):
            return None
        value = scalar_text(words)
        if (not value or words[0].confidence < .8 or value.find('.') != pos
                or value.replace('.', '') != original):
            return None
    return value


def _gray_consensus(gray, baseline):
    """Keep the original word box and flag disputed readings for review."""
    if min(gray.shape) < 20 or gray.size > 200_000:
        return None
    original = scalar_text(baseline)
    candidate = yield from _separator_reads(gray, original)
    if candidate:
        return [replace(baseline[0], text=candidate, confidence=.79)]
    if baseline[0].confidence < .9:
        candidate = yield from _leading_one_reads(gray[6:-6, 6:-6], original)
        if candidate and candidate != original:
            return [replace(baseline[0], text=candidate, confidence=.79)]
    votes = []
    for scale in (2, 4):
        patch = cv2.resize(gray[6:-6, 6:-6], None, fx=scale, fy=scale,
                           interpolation=cv2.INTER_CUBIC)
        try:
            words = (yield patch, 7)
        except (RuntimeError, TimeoutError, subprocess.TimeoutExpired):
            return None
        value = scalar_text(words)
        if not value or words[0].confidence < .8:
            return None
        votes.append(value)
    if votes == [original, original]:
        return baseline
    candidate = votes[0]
    word = baseline[0]
    if (candidate == votes[1] and '.' in candidate and
            (original is None or candidate.replace('.', '') == original)):
        word = replace(word, text=candidate)
    return [replace(word, confidence=min(word.confidence, .79))]


def refine_numeric_cells(records, readings, image, text_image, engine):
    """Retry body scalars only; records keep region and original cell ownership."""
    columns = {}
    keys = []
    for index, (region, box) in enumerate(records):
        key = next(((region, x, u) for x in range(box[0]-1, box[0]+2)
                    for u in range(box[2]-1, box[2]+2) if (region, x, u) in columns),
                   (region, box[0], box[2]))
        keys.append(key)
        columns.setdefault(key, []).append(index)
    numeric_columns = set()
    decimal_columns = set()
    for key, indices in columns.items():
        nonempty = [readings[i] for i in indices if readings[i]]
        count = sum(scalar_text(words) is not None for words in nonempty)
        numeric_like = sum(bool(re.search(r'\d', ' '.join(w.text for w in words)))
                           and not re.search(r'[A-Za-zА-Яа-я]{2,}', ' '.join(w.text for w in words))
                           for words in nonempty)
        if count >= 2 and numeric_like >= .6 * len(nonempty):
            numeric_columns.add(key)
        # Sparse norm tables contain many dashes in the longest-length columns.
        if count >= 2 and any('.' in (scalar_text(words) or '') for words in nonempty):
            decimal_columns.add(key)

    def refine_cell(index):
        _, box = records[index]
        baseline = readings[index]
        text = ' '.join(w.text for w in baseline).strip()
        if text in {'-', '–', '—', '−'}:
            return
        value = scalar_text(baseline)
        x0, y0, x1, y1 = box
        confident = len(baseline) == 1 and baseline[0].confidence >= .8
        # Preserve the existing low-confidence path, which can recover missing
        # digits too. An apparent integer alone never determines decimal placement.
        suspect = (confident and re.fullmatch(r'\d{2,}', text)
                   or re.fullmatch(r'[а-яА-Яa-zA-Z]|\d+[,.][!|]', text)
                   or confident and value and '.' in value and baseline[0].confidence < .85)
        if (text_image is not None and len(baseline) == 1 and
                (confident and re.fullmatch(r'0\d+', text)
                 or keys[index] in decimal_columns and suspect)):
            result = yield from _gray_consensus(text_image[y0:y1, x0:x1], baseline)
            if result is not None:
                readings[index] = result
                return
            if value:
                readings[index] = [replace(baseline[0], confidence=min(.79, baseline[0].confidence))]
                return
        if (not confident and value and '.' in value and text_image is not None
                and 20 <= y1-y0 <= 43 and 20 <= x1-x0 <= 500):
            candidate = yield from _leading_one_reads(text_image[y0+2:y1-2, x0+2:x1-2], value)
            if candidate and candidate != value:
                readings[index] = [replace(baseline[0], text=candidate)]
                return
        if value is not None and min(w.confidence for w in baseline) >= .8:
            return
        # Do not reinterpret labels, ranges, formulas or several numbers as one.
        if re.search(r'[A-Za-zА-Яа-я]{2,}|\d\s*[-–—/]\s*\d|[=<>≤≥%]', text):
            return
        if len(re.findall(r'\d+(?:[.,]\d+)?', text)) > 1:
            return
        if value is None and keys[index] not in numeric_columns:
            return
        attempts = []
        # The grayscale source retains strokes erased by adaptive binarization.
        sources = [image] if text_image is None else [image, text_image]
        prepared_images = []
        retry_inputs = []
        for source in sources:
            prepared = retry_patch(source[y0:y1, x0:x1])
            if prepared is None:
                continue
            patch, left, top, scale = prepared
            # PSM 7 is a single-line read. Do not flatten multiple printed
            # values into a plausible but invented scalar.
            _, _, stats, _ = cv2.connectedComponentsWithStats((patch < 128).astype(np.uint8))
            typical = glyph_height(patch)
            centers = sorted(y+h/2 for x,y,w,h,area in stats[1:]
                             if h >= typical*.65 and area >= 10)
            if centers and centers[-1]-centers[0] > typical*.8:
                continue
            if any(np.array_equal(patch, previous) for previous in prepared_images):
                continue  # identical pixels are not an independent vote
            prepared_images.append(patch)
            try:
                words = (yield patch, 7)
            except (RuntimeError, TimeoutError, subprocess.TimeoutExpired):
                # An optional retry must not discard the entire table.
                readings[index] = [replace(w, confidence=min(w.confidence, .79)) for w in baseline]
                continue
            mapped = []
            for word in words:
                a, b, c, d = word.bbox
                mapped.append(replace(word, bbox=(
                    round(x0+left+(a-20)/scale), round(y0+top+(b-20)/scale),
                    round(x0+left+(c-20)/scale), round(y0+top+(d-20)/scale)),
                    line=(200000+index, 1, 1)))
            attempts.append(mapped)
            retry_inputs.append((prepared, mapped))
            if scalar_text(mapped) is not None and mapped[0].confidence >= .9:
                confirmed = choose_read(baseline, attempts)
                if scalar_text(mapped) == value or scalar_text(confirmed) == scalar_text(mapped):
                    # The read either confirms the existing scalar or confirms
                    # precisely its digits surrounded by border noise. More
                    # engine calls add cost without resolving a disagreement.
                    break
        chosen = choose_read(readings[index], attempts)
        if (len(attempts) >= 2 and scalar_text(chosen) == value
                and any(scalar_text(a) is not None and scalar_text(a) != value for a in attempts)):
            # Resolve disagreement with Tesseract's raw-line mode on the best
            # independently prepared candidate; never guess from the expected grid.
            candidates = [(p,words) for p,words in retry_inputs
                          if scalar_text(words) is not None and words[0].confidence >= .8]
            if candidates:
                (patch,left,top,scale), _ = max(candidates,key=lambda item:item[1][0].confidence)
                try:
                    extra = (yield patch, 13)
                except (RuntimeError, TimeoutError, subprocess.TimeoutExpired):
                    extra = []
                mapped = []
                for word in extra:
                    a,b,c,d = word.bbox
                    mapped.append(replace(word,bbox=(round(x0+left+(a-20)/scale),
                        round(y0+top+(b-20)/scale),round(x0+left+(c-20)/scale),
                        round(y0+top+(d-20)/scale)),line=(200000+index,1,1)))
                chosen = choose_read(readings[index],attempts+[mapped])
        readings[index] = chosen

    run_cell_reads(range(len(records)), refine_cell, engine)
    return readings
