"""Read header pixels without guessing symbols from expected axis labels."""
from dataclasses import replace
import cv2
import numpy as np


def restore_comparison_bars(image, words):
    """Recover ≤/≥ only when a separate underline is visible below an angle.

    Tesseract fast rus/eng/Latin lack these characters. Never turn a bare
    comparison into an inclusive one based on the table's numeric values.
    """
    _, binary = cv2.threshold(image, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    _, _, stats, _ = cv2.connectedComponentsWithStats(binary)
    result = []
    for word in words:
        directions = [s for s in word.text if s in '<>']
        if len(directions) != 1 or '<=' in word.text or '>=' in word.text:
            result.append(word)
            continue
        x0, y0, x1, y1 = word.bbox
        height = y1 - y0
        margin = max(2, round(height * .3))
        nearby = [(int(x), int(y), int(w), int(h), int(area)) for x,y,w,h,area in stats[1:]
                  if x >= x0-margin and x+w <= x1+margin and y >= y0-margin
                  and y+h <= y1+margin and area >= 3]
        inclusive = any(
            h >= height*.45 and w >= height*.4
            and .55*w <= bw <= 1.4*w and bh <= height*.25 and bw >= 3*bh
            and abs(bx-x) <= w*.3 and 0 <= by-(y+h) <= height*.3
            and ba >= bw*bh*.65
            for x,y,w,h,_ in nearby for bx,by,bw,bh,ba in nearby
        )
        result.append(replace(word, text=word.text.replace(directions[0], '≤' if directions[0] == '<' else '≥'),
                              confidence=min(word.confidence, .79)) if inclusive else word)
    return result


def read_header(gray, box, engine):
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
        words = engine.recognize_header(padded,psm=6)
        count = sum(len(w.text) for w in words)
        score = sum(w.confidence*len(w.text) for w in words)/max(1,count)
        candidates.append((score,words,padded,candidate_scale))
        if score >= .93:
            break
    _, words, padded, scale = max(candidates,key=lambda item:item[0])
    words = restore_comparison_bars(padded, words)
    return [replace(w,bbox=(round(x0+inset+(w.bbox[0]-20)/scale),
                            round(y0+inset+(w.bbox[1]-20)/scale),
                            round(x0+inset+(w.bbox[2]-20)/scale),
                            round(y0+inset+(w.bbox[3]-20)/scale))) for w in words]
