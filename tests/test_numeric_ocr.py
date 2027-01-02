import cv2
import numpy as np
import pytest

from normdoc2json.numeric_ocr import choose_read, refine_numeric_cells, retry_patch, scalar_text
from normdoc2json.ocr_engine import OCRWord
from normdoc2json.ocr_tables import GridCells, recognize_cells


def word(text, confidence=.95, bbox=(20,20,45,45)):
    return OCRWord(text, bbox, confidence, (1,1,1))


@pytest.mark.parametrize('second,expected', [('2,7', '2.7'), ('27', None), ('2,1', None)])
def test_separator_requires_visible_tail_and_agreeing_digits(second, expected):
    from normdoc2json.numeric_ocr import _read_low_separator
    patch = np.full((42, 105), 250, np.uint8)
    patch[9:35, 29:40] = patch[9:35, 57:70] = 15
    patch[31:39, 45:50] = 20
    class Engine:
        votes = iter(['2,7', second])

        def recognize(self, image, psm):
            return [word(next(self.votes))]

    assert _read_low_separator(patch, '27', Engine()) == expected
    patch[35:, :] = 250
    assert _read_low_separator(patch, '27', Engine()) is None


@pytest.mark.parametrize('text', ['8,3.', '13 _', '9,4 |', '1-2', '15/3', '1 2', 'мин'])
def test_scalar_does_not_silently_remove_non_numeric_content(text):
    assert scalar_text([word(text)]) is None


def test_noise_can_be_repaired_but_disagreement_remains_visible():
    result = choose_read([word('| 62', .5)], [[word('62')]])
    assert result[0].text == '62'
    assert result[0].confidence < .8
    result = choose_read([word('8,3.', .5)], [[word('8,3')]])
    assert result[0].text == '8,3'


def test_changed_digit_requires_two_agreeing_reads_not_just_confidence():
    baseline = [word('414', .4)]
    assert choose_read(baseline, [[word('114', .99)]])[0].text == '414'
    result = choose_read(baseline, [[word('114')], [word('114')]])
    assert result[0].text == '114' and result[0].confidence < .8
    assert choose_read(baseline, [[word('114')], [word('119')]])[0].text == '414'


def test_single_retry_cannot_drop_decimal_or_sign():
    assert choose_read([word('8,3.')], [[word('83')]])[0].text == '8,3.'
    assert choose_read([word('- 3')], [[word('3')]])[0].text == '- 3'
    assert choose_read([], [[word('123')]]) == []


def cell_image():
    image = np.full((300,160),255,np.uint8)
    for y in (0,100,200):
        cv2.putText(image, '62', (45,y+60), cv2.FONT_HERSHEY_SIMPLEX, 1, 0, 2)
    return image


@pytest.mark.parametrize("reads,expected", [
    (["2,9", "2.9"], "2.9"),
    (["29", "29"], "29"),
    (["2,9", "29"], "29"),
    (["2,8", "2,8"], "29"),
])
def test_sparse_decimal_column_with_one_pixel_jitter(reads, expected):
    class Engine:
        def recognize(self, patch, psm):
            assert psm == 7
            return [word(reads.pop(0))]

    image = cell_image()
    records = [(0, (0, 0, 160, 100)), (0, (1, 100, 159, 200)), (0, (0, 200, 160, 300))]
    result = refine_numeric_cells(records, [[word("1,7")], [word("29")], [word("—")]],
                                  image, image, Engine())
    assert not reads
    assert result[1][0].text == expected
    assert result[2][0].text == "—"
    if expected != "29":
        assert result[1][0].confidence < .8


def test_integer_column_is_not_reinterpreted_as_decimals():
    image = cell_image()
    records = [(0, (0, y, 160, y+100)) for y in (0, 100, 200)]
    readings = [[word("29")], [word("33")], [word("44")]]
    result = refine_numeric_cells(records, readings, image, image, object())
    assert [scalar_text(r) for r in result] == ["29", "33", "44"]


def test_nonempty_suspect_is_retried_and_keeps_cell_ownership():
    image = cell_image()
    cells = [(0,y,160,y+100) for y in (0,100,200)]
    grid = GridCells(cells,[0,160],[0,100,200,300],body_only=True)
    class Engine:
        calls = 0
        def recognize(self, patch, psm=6):
            self.calls += 1
            if psm == 7:
                return [word('62')]
            _,_,stats,_ = cv2.connectedComponentsWithStats((patch<128).astype(np.uint8))
            tops = []
            for y in sorted(int(y) for x,y,w,h,a in stats[1:] if h>10):
                if not tops or y-tops[-1] > 10:
                    tops.append(y)
            return [word('| 62' if i == 1 else '62', .5 if i == 1 else .99,
                         (20,y,60,y+20)) for i,y in enumerate(tops)]
    engine = Engine()
    words = recognize_cells([((0,0,160,300),grid)],image,engine)
    assert engine.calls == 2
    assert len(words) == 3
    assert [w.text for w in words] == ['62','62','62']
    assert 100 <= words[1].bbox[1] < words[1].bbox[3] < 200
    assert words[1].confidence < .8


@pytest.mark.parametrize('text', ['1-2', '1 / 2', 'мин', '10 20'])
def test_ranges_and_text_are_not_reinterpreted_as_scalars(text):
    image = cell_image()
    records = [(0,(0,y,160,y+100)) for y in (0,100,200)]
    readings = [[word('62')], [word(text,.2)], [word('63')]]
    class Engine:
        def recognize(self, *args, **kwargs):
            pytest.fail('must not OCR a range or text as a scalar')
    assert refine_numeric_cells(records,readings,image,None,Engine())[1][0].text == text


def test_identical_preparations_do_not_vote_twice():
    image = cell_image()
    class Engine:
        calls = 0
        def recognize(self, *args, **kwargs):
            self.calls += 1
            return [word('114')]
    engine = Engine()
    result = refine_numeric_cells([(0,(0,0,160,100))], [[word('414',.4)]],
                                  image,image.copy(),engine)
    assert engine.calls == 1 and result[0][0].text == '414'


def test_retry_failure_preserves_baseline():
    class Engine:
        def recognize(self, *args, **kwargs):
            raise RuntimeError('retry failed')
    result = refine_numeric_cells([(0,(0,0,160,100))],[[word('62',.4)]],
                                  cell_image(),None,Engine())
    assert result[0][0].text == '62'


def test_retry_crop_preserves_minus_and_decimal():
    image = np.full((100,160),255,np.uint8)
    cv2.rectangle(image,(0,0),(159,99),0,2)
    cv2.putText(image, '-0,3', (15,60), cv2.FONT_HERSHEY_SIMPLEX, 1, 0, 2)
    patch,left,top,scale = retry_patch(image)
    assert 0 < left <= 15+8 and top > 2
    # Both the short minus and the detached comma survive border cleanup.
    _,_,stats,_ = cv2.connectedComponentsWithStats((patch<128).astype(np.uint8))
    assert len(stats)-1 == 4


def test_short_broken_edge_rules_are_removed_without_erasing_digits():
    image = np.full((90,160),255,np.uint8)
    cv2.putText(image, '62', (45,60), cv2.FONT_HERSHEY_SIMPLEX, 1, 0, 2)
    expected = retry_patch(image)[0]
    for left,right in ((0,20),(35,60),(80,105)):
        cv2.line(image,(left,2),(right,2),0,1)
    cv2.line(image,(1,25),(1,50),0,1)
    cv2.line(image,(158,58),(158,80),0,1)
    actual = retry_patch(image)[0]
    assert actual.shape == expected.shape
    ink, reference = actual < 128, expected < 128
    assert np.count_nonzero(ink & reference) / np.count_nonzero(ink | reference) > .98


def test_raw_line_retry_resolves_conflicting_preparations():
    image = cell_image()
    gray = image.copy()
    cv2.circle(gray,(60,35),2,0,-1)
    class Engine:
        calls = []
        def recognize(self, patch, psm=6):
            self.calls.append(psm)
            return [word('3,7',.59)] if len(self.calls)==1 else [word('1,7',.96)]
    # Two numeric neighbors establish that this unreadable token is in a
    # numeric column; neither a golden value nor a page identifier is used.
    records = [(0,(0,y,160,y+100)) for y in (0,100,200)]
    engine = Engine()
    result = refine_numeric_cells(records,[[word('i,?',.2)],[word('2')],[word('3')]],
                                  image,gray,engine)
    assert engine.calls == [7,7,13]
    assert result[0][0].text == '1,7' and result[0][0].confidence < .8


@pytest.mark.parametrize('digits', ['12', '1'])
def test_multiline_cell_is_not_squeezed_to_sixty_pixels(digits):
    image = np.full((250,200),255,np.uint8)
    for y in (60,120,180):
        cv2.putText(image, digits, (30,y), cv2.FONT_HERSHEY_SIMPLEX, 1, 0, 2)
    grid = GridCells([(0,0,200,250)],[0,200],[0,250],body_only=True)
    class Engine:
        def recognize(self, patch, psm=6):
            assert psm == 6 and patch.shape[0] > 160
            return [word('12',.99)]
    assert recognize_cells([((0,0,200,250),grid)],image,Engine())


def test_multiline_cell_is_not_retried_as_one_number():
    image = np.full((250,200),255,np.uint8)
    for y in (60,120,180):
        cv2.putText(image, '12', (30,y), cv2.FONT_HERSHEY_SIMPLEX, 1, 0, 2)
    class Engine:
        def recognize(self, *args, **kwargs):
            pytest.fail('must not collapse multiple printed lines')
    result = refine_numeric_cells([(0,(0,0,200,250))],[[word('12',.4)]],
                                  image,None,Engine())
    assert result[0][0].text == '12'


@pytest.mark.parametrize("original,reads,expected", [
    ("3.95", [("1,95", .95), ("1.95", .83)], "1.95"),
    ("3.95", [("1,95", .95), ("3,95", .96)], None),
    ("3.95", [("1,95", .95), ("1.95", .75)], None),
    ("3.95", [("1,96", .97)], None),
    ("-3.95", [], None),
    ("95", [("1,95", .99)], None),
])
def test_native_reads_require_consensus_and_preserve_suffix(original, reads, expected):
    from normdoc2json.numeric_ocr import _check_leading_one

    crop = np.full((40, 70), 245, np.uint8)
    crop[5:25, 10:15] = 15
    crop[21:29, 19:23] = 15
    crop[5:25, 27:39] = 15
    crop[5:25, 42:54] = 15

    class Engine:
        def recognize(self, patch, psm):
            assert psm == 7 and patch.shape == crop.shape
            return [word(*reads.pop(0))]

    assert _check_leading_one(crop, original, Engine()) == expected
    assert not reads
    crop[21:29, 19:23] = 245
    assert _check_leading_one(crop, original, Engine()) is None
