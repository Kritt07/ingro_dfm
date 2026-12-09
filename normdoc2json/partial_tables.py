"""Recover ruled table bodies using repeated text bands and surviving rules.

No document names or expected row counts participate in detection. Inferred
boundaries are evidence requiring review, never a claim of semantic correctness.
"""
import cv2
import numpy as np


def _runs(mask):
    changes = np.diff(np.pad(np.asarray(mask, dtype=np.int8), 1))
    return list(zip(np.flatnonzero(changes == 1), np.flatnonzero(changes == -1)))


def _vertical_rules(image):
    scale = min(1., 1600 / max(image.shape))
    small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    lines = cv2.HoughLinesP(cv2.Canny(small, 50, 150), 1, np.pi/360, 40,
                            minLineLength=max(40, small.shape[0]//10), maxLineGap=15)
    segments = []
    # Hough is probabilistic and may return only one of two disjoint rules at
    # the same x. Include long straight components so a second table survives.
    mask = cv2.morphologyEx((small<128).astype(np.uint8),cv2.MORPH_CLOSE,np.ones((3,1),np.uint8))
    mask = cv2.morphologyEx(mask,cv2.MORPH_OPEN,
                            np.ones((max(40,small.shape[0]//10),1),np.uint8))
    _,_,stats,_ = cv2.connectedComponentsWithStats(mask)
    for x,y,w,h,area in stats[1:]:
        if w < .04*h and .12*small.shape[1] < x+w/2 < .90*small.shape[1]:
            segments.append(((x+w/2)/scale,y/scale,(y+h)/scale))
    for x0, y0, x1, y1 in (() if lines is None else lines.reshape(-1, 4)):
        if abs(y1-y0) <= 25*abs(x1-x0):
            continue
        x = (x0+x1)/2
        if not .12*small.shape[1] < x < .90*small.shape[1]:
            continue
        yy = np.linspace(y0, y1, max(2, abs(y1-y0))).astype(int)
        xx = np.rint(np.linspace(x0, x1, len(yy))).astype(int)
        sample = np.stack([small[yy, np.clip(xx+d, 0, small.shape[1]-1)] for d in (-2,-1,0,1,2)])
        if np.mean(np.min(sample, axis=0) < 128) < .8:
            continue
        segments.append((x/scale, min(y0,y1)/scale, max(y0,y1)/scale))
    groups = []
    tolerance = max(6, image.shape[1]*.006)
    for segment in sorted(segments):
        if groups and segment[0]-np.median([s[0] for s in groups[-1]]) < tolerance:
            groups[-1].append(segment)
        else:
            groups.append([segment])
    return [(round(float(np.median([s[0] for s in g]))),
             [(round(s[1]), round(s[2])) for s in g]) for g in groups]


def recover_bodies(image):
    """Return (bbox, x boundaries, y boundaries) for text-supported bodies."""
    rules = _vertical_rules(image)
    if len(rules) < 4:
        return []
    height, width = image.shape
    support = np.zeros((height, len(rules)), np.uint8)
    for c, (_, spans) in enumerate(rules):
        for a,b in spans:
            support[a:b+1,c] = 1
    # Heal interruptions of a rule, not gaps between separate table bodies.
    support = cv2.morphologyEx(support, cv2.MORPH_CLOSE,
                               np.ones((max(3, height//45),1), np.uint8))
    active = np.sum(support, axis=1) >= 4
    active = cv2.morphologyEx(active.astype(np.uint8)[:,None], cv2.MORPH_CLOSE,
                              np.ones((max(3,height//60),1), np.uint8))[:,0]
    ink = 255-image
    horizontal = cv2.morphologyEx(ink, cv2.MORPH_OPEN,
                                  np.ones((1,max(40,width//25)),np.uint8))
    vertical = cv2.morphologyEx(ink, cv2.MORPH_OPEN,
                                np.ones((max(40,height//25),1),np.uint8))
    repaired_vertical = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, np.ones((7,1),np.uint8))
    repaired_vertical = cv2.morphologyEx(repaired_vertical, cv2.MORPH_OPEN,
                                         np.ones((max(40,height//30),1),np.uint8))
    clean = ink.copy()
    clean[cv2.dilate(horizontal | vertical, np.ones((3,3),np.uint8))>0] = 0
    result = []
    for top,bottom in _runs(active):
        if bottom-top < max(80,height*.04):
            continue
        xs = [x for c,(x,_) in enumerate(rules) if np.mean(support[top:bottom,c]) > .35]
        if len(xs) < 4:
            continue
        peaks = _runs(np.mean(repaired_vertical[top:bottom] > 0,axis=0) > .20)
        extension = min(width*.08,float(np.median(np.diff(xs)))*1.2)
        projected = [(a+b)//2 for a,b in peaks if xs[0]-width*.04 <= (a+b)/2 <= xs[-1]+extension]
        groups = []
        for x in projected:
            if groups and x-np.mean(groups[-1]) < max(6,width*.006):
                groups[-1].append(x)
            else:
                groups.append([x])
        if len(groups) >= 4:
            xs = [round(float(np.mean(g))) for g in groups]
        # Long horizontal rules also supply open outer edges. Restrict their
        # vertical neighborhood to this body; scanner borders are excluded.
        near = horizontal[max(0,top-height//10):min(height,bottom+height//20)]
        n,_,stats,_ = cv2.connectedComponentsWithStats(near)
        spans = [(x,x+w) for x,y,w,h,area in stats[1:] if w > .7*(xs[-1]-xs[0])
                 and x < xs[1] and x+w > xs[-2] and w < .96*width
                 and x > .02*width and x+w < .98*width]
        if spans:
            left = int(min(a for a,b in spans))
            right = int(max(b for a,b in spans))
            pitch = float(np.median(np.diff(xs)))
            old_left,old_right = xs[0],xs[-1]
            if xs[0]-left > max(8,pitch*.1):
                xs.insert(0,left)
            if right-xs[-1] > max(8,pitch*.1):
                xs.append(right)
            extra = [int((a+b)//2) for a,b in peaks
                     if (xs[0]+8 < (a+b)/2 < old_left-8 or
                         old_right+8 < (a+b)/2 < xs[-1]-8)]
            for x in extra:
                if all(abs(x-old) > max(6,width*.006) for old in xs):
                    xs.append(x)
            xs.sort()
        # A vote is a text band in a column, not the number of black pixels.
        row_evidence = []
        textual = max(np.diff(xs)) > 2.5*float(np.median(np.diff(xs)))
        for column,(a,b) in enumerate(zip(xs,xs[1:])):
            inset = max(4,round((b-a)*.06))
            crop = clean[top:bottom,a+inset:b-inset]
            if not crop.size:
                continue
            if textual:
                _,_,stats,_ = cv2.connectedComponentsWithStats(crop)
                mask = np.zeros_like(crop)
                for x,y,w,h,area in stats[1:]:
                    if 6 <= h <= height*.025 and 2 <= w <= (b-a)*.9 and area >= 8:
                        mask[y:y+h,x:x+w] = 1
                present = np.sum(mask,axis=1) >= 3
            else:
                present = np.sum(crop > 0,axis=1) >= max(4,min(10,(b-a)*.04))
            present = cv2.morphologyEx(present.astype(np.uint8)[:,None],cv2.MORPH_CLOSE,
                                        np.ones((3,1),np.uint8))[:,0]
            row_evidence.extend((a+top,b+top,column) for a,b in _runs(present)
                                if 8 <= b-a <= height*.025)
        if not row_evidence:
            continue
        tolerance = max(4,float(np.median([b-a for a,b,c in row_evidence]))*.45)
        clusters = []
        for item in sorted(row_evidence,key=lambda t:(t[0]+t[1])/2):
            center = (item[0]+item[1])/2
            if clusters and center-np.median([(a+b)/2 for a,b,c in clusters[-1]]) < tolerance:
                clusters[-1].append(item)
            else:
                clusters.append([item])
        bands = [(round(float(np.median([a for a,b,c in g]))),
                  round(float(np.median([b for a,b,c in g])))) for g in clusters
                 if len({c for a,b,c in g}) >= max(2 if textual else 3,int((len(xs)-1)*.35))]
        if len(bands) < 3:
            continue
        # Join small holes within a glyph, but retain whitespace between lines.
        merged = []
        for a,b in bands:
            if merged and a-merged[-1][1] <= 2:
                merged[-1] = (merged[-1][0],b)
            else:
                merged.append((a,b))
        if len(merged) < 3:
            continue
        median = float(np.median([b-a for a,b in merged]))
        ys = [max(0, round(merged[0][0]-median*.25))]
        ys += [round((b+c)/2) for (_,b),(c,_) in zip(merged,merged[1:])]
        ys += [min(height,round(merged[-1][1]+median*.25))]
        ys = split_aligned_rows(image, xs, ys)
        if len(ys)*len(xs) > 100000:
            continue
        result.append(((xs[0],ys[0],xs[-1],ys[-1]),xs,ys))
    return result


def split_aligned_rows(image, xs, ys):
    """Split tall inferred rows only when multiple columns show separate lines.

    Pixel projections can join adjacent text lines through noise or broken
    vertical rules. Independent compact glyphs supply a second geometric vote.
    """
    pitch = float(np.median(np.diff(ys)))
    cuts = []
    for top,bottom in zip(ys,ys[1:]):
        if bottom-top < pitch*1.5:
            continue
        evidence = []
        for column,(left,right) in enumerate(zip(xs,xs[1:])):
            inset = max(4,round((right-left)*.06))
            crop = (image[top:bottom,left+inset:right-inset] < 128).astype(np.uint8)
            if not crop.size:
                continue
            _,_,stats,_ = cv2.connectedComponentsWithStats(crop)
            for x,y,w,h,area in stats[1:]:
                if 8 <= h <= min(70,pitch*.85) and 2 <= w <= 2*h and area >= 10:
                    evidence.append((top+y,top+y+h,column))
        if not evidence:
            continue
        glyph = float(np.median([b-a for a,b,c in evidence]))
        groups = []
        for item in sorted(evidence,key=lambda s:(s[0]+s[1])/2):
            center = (item[0]+item[1])/2
            if groups and center-np.median([(a+b)/2 for a,b,c in groups[-1]]) < glyph*.5:
                groups[-1].append(item)
            else:
                groups.append([item])
        bands = [(min(a for a,b,c in g),max(b for a,b,c in g)) for g in groups
                 if len({c for a,b,c in g}) >= max(3,round((len(xs)-1)*.35))]
        for (_,a),(b,_) in zip(bands,bands[1:]):
            if b-a >= 0:
                cuts.append(int((a+b)//2))
    return sorted(set(ys+cuts))
