"""Inclusive comparisons require pixel evidence, never numeric context."""
import cv2
import numpy as np
import pytest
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
