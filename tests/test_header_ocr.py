"""Inclusive comparisons require pixel evidence, never numeric context."""
import cv2
import numpy as np
import pytest
from pathlib import Path
from normdoc2json.header_ocr import restore_comparison_bars
from normdoc2json.ocr_engine import OCRWord


@pytest.mark.parametrize('direction', ['<', '>'])
@pytest.mark.parametrize('bar', [False, True])
def test_comparison_bar_is_required(direction, bar):
    image = np.full((80,100),255,np.uint8)
    points = [(45,20),(25,32),(45,44)] if direction=='<' else [(25,20),(45,32),(25,44)]
    cv2.polylines(image,[np.array(points)],False,0,3)
    if bar:
        cv2.line(image,(25,50),(45,50),0,3)
    word=OCRWord(direction,(25,20,46,53),.95,(1,1,1))
    result=restore_comparison_bars(image,[word])[0]
    expected = ('≤' if direction=='<' else '≥') if bar else direction
    assert result.text == expected
    assert word.text == direction
    assert result.bbox == word.bbox
    if bar:
        assert result.confidence < .8


def test_neighbor_underline_is_not_part_of_comparison():
    image=np.full((100,150),255,np.uint8)
    cv2.polylines(image,[np.array([(45,20),(25,32),(45,44)])],False,0,3)
    cv2.line(image,(65,50),(100,50),0,3)
    word=OCRWord('<',(25,20,46,45),.95,(1,1,1))
    assert restore_comparison_bars(image,[word]) == [word]


def test_existing_ascii_inclusive_operator_is_preserved():
    image=np.full((80,100),255,np.uint8)
    cv2.polylines(image,[np.array([(45,20),(25,32),(45,44)])],False,0,3)
    cv2.line(image,(25,50),(45,50),0,3)
    word=OCRWord('<=20',(25,20,90,53),.95,(1,1,1))
    assert restore_comparison_bars(image,[word]) == [word]


FIXTURES = Path(__file__).parent / 'fixtures/header_ocr'


def load_photo(name):
    # imdecode also works with non-ASCII Windows workspace paths.
    return cv2.imdecode(np.frombuffer((FIXTURES/name).read_bytes(), np.uint8), 0)


def test_photo_mixed_bounds_and_inaccurate_ocr_box():
    image = load_photo('photo_mixed_comparisons.png')
    words = [OCRWord('<', (152,64,177,95), .95, (1,1,1)),
             OCRWord('$', (239,48,262,114), .80, (1,1,1))]
    actual = restore_comparison_bars(image, words)
    assert [w.text for w in actual] == ['<', '≤']
    assert actual[0] == words[0]
    assert actual[1].bbox == words[1].bbox
    assert actual[1].confidence <= .79


def test_two_comparisons_in_one_token_are_recovered_independently():
    image = load_photo('photo_mixed_comparisons.png')
    word = OCRWord('20<L$40мм', (62,55,461,105), .9, (1,1,1))
    actual = restore_comparison_bars(image, [word])[0]
    assert actual.text == '20<L ≤ 40мм'
    assert actual.bbox == word.bbox


@pytest.mark.parametrize('mirror', [False, True])
def test_photo_fused_bar_and_adjacent_digits(mirror):
    image = load_photo('photo_joined_comparison.png')
    if mirror:
        # Isolate and mirror the actual glyph; no font/template rendering here.
        image = np.fliplr(image[43:100,151:200]).copy()
        word = OCRWord('>', (0,0,49,57), .91, (1,1,1))
        expected = '≥'
    else:
        word = OCRWord('<20', (161,49,265,93), .91, (1,1,1))
        expected = '≤ 20'
    actual = restore_comparison_bars(image, [word])[0]
    assert actual.text == expected
    assert actual.bbox == word.bbox


@pytest.mark.parametrize('angle', [-7, 0, 7])
@pytest.mark.parametrize('direction', ['<', '>'])
def test_photo_strict_comparison_stays_strict(angle, direction):
    image = load_photo('photo_mixed_comparisons.png')[54:105,138:187]
    if direction == '>':
        image = np.fliplr(image).copy()
    image = np.pad(image, 15, constant_values=255)
    h, w = image.shape
    transform = cv2.getRotationMatrix2D((w/2,h/2), angle, 1.)
    image = cv2.warpAffine(image, transform, (w,h), borderValue=255)
    word = OCRWord(direction, (15,15,w-15,h-15), .92, (1,1,1))
    assert restore_comparison_bars(image, [word]) == [word]


@pytest.mark.parametrize('text', ['$', 'S', '5', '4', '2'])
def test_non_comparison_glyph_is_not_rewritten(text):
    image = np.full((100,100),255,np.uint8)
    cv2.putText(image, text, (20,70), cv2.FONT_HERSHEY_SIMPLEX, 2, 0, 3)
    y,x = np.nonzero(image < 128)
    word = OCRWord('$', (int(x.min()),int(y.min()),int(x.max()+1),int(y.max()+1)),
                   .9, (1,1,1))
    assert restore_comparison_bars(image, [word]) == [word]
