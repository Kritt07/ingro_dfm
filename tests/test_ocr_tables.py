import cv2
import numpy as np
import pytest
from normdoc2json.ocr_engine import OCRWord
from normdoc2json.ocr_tables import detect_grid, reconstruct_tables


@pytest.mark.parametrize("dividers,expected", [([60, 110], 3), ([60], 1), ([], 1)])
def test_short_header_requires_all_dividers(dividers, expected):
    image = np.full((300, 200), 255, np.uint8)
    for y in (10, 44, 104, 164):
        cv2.line(image, (10, y), (160, y), 0, 2)
    for x in (10, 60, 110, 160):
        cv2.line(image, (x, 104), (x, 164), 0, 2)
        if x in (10, 160) or x in dividers:
            cv2.line(image, (x, 10), (x, 44), 0, 2)
    for x in (10, 160):
        cv2.line(image, (x, 44), (x, 104), 0, 2)
    regions, _ = detect_grid(image)
    assert len([b for b in regions[0][1] if b[1] < 20]) == expected


def test_cell_border_removal_preserves_edge_minus_and_digits():
    from normdoc2json.ocr_tables import cell_interior
    image=np.full((200,300),255,np.uint8)
    cv2.rectangle(image,(0,0),(299,199),0,2)
    cv2.line(image,(2,90),(12,90),0,2)
    cv2.putText(image,'0,28',(16,100),0,1,0,2)
    result=cell_interior(image,(0,0,300,200))
    assert np.array_equal(result[70:110,2:100],image[70:110,2:100])
    assert np.all(result[0]==255)


def test_merged_header_blank_zero_and_confidence():
    image = np.full((400, 500), 255, np.uint8)
    for y in (50,150,250,350):
        cv2.line(image,(50,y),(450,y),0,2)
    for x in (50,250,450):
        cv2.line(image,(x,150 if x==250 else 50),(x,350),0,2)
    regions, clean = detect_grid(image)
    words = [OCRWord('Header',(90,80,200,110),.99,(1,1,1)),
             OCRWord('0',(90,190,110,210),.9,(2,1,1)),
             OCRWord('0,28',(290,190,360,210),.5,(3,1,1)),
             OCRWord('Note',(60,370,120,390),.95,(4,1,1))]
    tables, outside, warnings = reconstruct_tables(regions,words,clean)
    assert len(tables)==1
    assert tables[0].values == [['Header','Header'],['0','0,28'],[None,None]]
    assert tables[0].merged_ranges == [(1,1,1,2)]
    assert outside[0].text=='Note'
    assert any('low confidence' in w for w in warnings)


def test_unreadable_is_not_silent_blank():
    image = np.full((300,300),255,np.uint8)
    for p in (20,140,260):
        cv2.line(image,(20,p),(260,p),0,2)
        cv2.line(image,(p,20),(p,260),0,2)
    cv2.putText(image,'?',(50,80),0,1,0,2)
    regions,clean=detect_grid(image)
    _,_,warnings=reconstruct_tables(regions,[],clean)
    assert any('unreadable' in w for w in warnings)


def test_table_inside_nested_page_frames_is_found_once():
    image=np.full((600,600),255,np.uint8)
    for p in (150,300,450):
        cv2.line(image,(150,p),(450,p),0,2)
        cv2.line(image,(p,150),(p,450),0,2)
    for offset in (20,60):cv2.rectangle(image,(offset,offset),(600-offset,600-offset),0,2)
    regions,_=detect_grid(image)
    assert len(regions)==1
    assert len(regions[0][1])==4


def test_minimal_merged_table():
    image=np.full((400,400),255,np.uint8)
    for y in (50,200,350):cv2.line(image,(50,y),(350,y),0,2)
    for x in (50,200,350):cv2.line(image,(x,200 if x==200 else 50),(x,350),0,2)
    regions,clean=detect_grid(image)
    assert len(regions)==1
    words=[OCRWord('Header',(100,100,200,140),1,(1,1,1)),
           OCRWord('5',(90,250,110,280),1,(2,1,1)),
           OCRWord('0,28',(250,250,310,280),1,(3,1,1))]
    tables,_,warnings=reconstruct_tables(regions,words,clean)
    assert tables[0].values==[['Header','Header'],['5','0,28']]
    assert tables[0].merged_ranges==[(1,1,1,2)]
    assert not warnings


@pytest.mark.parametrize('l_shaped', [False, True])
def test_broken_dividers_do_not_create_overlapping_enclosing_cells(l_shaped):
    image = np.full((450,450),255,np.uint8)
    for p in (50,150,250,350):
        cv2.line(image,(50,p),(350,p),0,2)
        cv2.line(image,(p,50),(p,350),0,2)
    # Three ordinary cells become one L-shaped contour. Both separators still
    # have substantial evidence; the bottom/right neighbors must survive.
    image[90:110,147:154] = 255
    if l_shaped:
        image[147:154,190:210] = 255
    regions, clean = detect_grid(image)
    words = [OCRWord(str(r*3+c),(80+100*c,80+100*r,100+100*c,100+100*r),1,(r,c,1))
             for r in range(3) for c in range(3)]
    tables, outside, _ = reconstruct_tables(regions,words,clean)
    assert len(tables) == 1
    assert tables[0].values == [['0','1','2'],['3','4','5'],['6','7','8']]
    assert not tables[0].merged_ranges
    assert not outside
    boxes = regions[0][1]
    for i,a in enumerate(boxes):
        for b in boxes[i+1:]:
            assert min(a[2],b[2]) <= max(a[0],b[0]) or min(a[3],b[3]) <= max(a[1],b[1])


def test_narrow_row_is_not_collapsed_by_large_neighboring_cells():
    image = np.full((550,450),255,np.uint8)
    for y in (50,200,215,365,515):
        cv2.line(image,(50,y),(350,y),0,2)
    for x in (50,200,350):
        cv2.line(image,(x,50),(x,515),0,2)
    regions,clean = detect_grid(image)
    tables,_,_ = reconstruct_tables(regions,[],clean)
    assert len(tables) == 1
    assert len(tables[0].values) == 4
    assert not tables[0].merged_ranges


def test_conflicting_input_cannot_overwrite_existing_cell():
    clean = np.full((300,300),255,np.uint8)
    regions = [((0,0,200,200),[(0,0,100,100),(100,0,200,100),
                              (0,100,100,200),(100,100,200,200),(0,0,200,200)])]
    words = [OCRWord('A',(20,20,40,40),1,(1,1,1)),
             OCRWord('B',(120,120,140,140),1,(2,1,1))]
    tables,_,warnings = reconstruct_tables(regions,words,clean)
    assert tables[0].values == [['A',None],[None,'B']]
    assert not tables[0].merged_ranges
    assert any('conflicting cell' in w and 'not overwritten' in w for w in warnings)


def test_vertical_merge_preserves_all_values_and_geometry():
    image = np.full((450,450),255,np.uint8)
    for x in (50,150,250,350):
        cv2.line(image,(x,50),(x,350),0,2)
    for y in (50,150,250,350):
        cv2.line(image,(150 if y==150 else 50,y),(350,y),0,2)
    regions,clean = detect_grid(image)
    words = [OCRWord('shared',(80,80,100,100),1,(1,1,1)),
             OCRWord('right',(180,180,200,200),1,(2,1,1))]
    tables,_,warnings = reconstruct_tables(regions,words,clean)
    table = tables[0]
    assert table.merged_ranges == [(1,1,2,1)]
    assert table.values == [['shared',None,None],['shared','right',None],[None,None,None]]
    assert table.cell_bboxes[0][0] == table.cell_bboxes[1][0]
    assert not warnings


def test_boundary_word_is_owned_once():
    regions = [((0,0,200,200),[(0,0,100,100),(100,0,200,100),
                              (0,100,100,200),(100,100,200,200)])]
    word = OCRWord('edge',(90,20,110,40),1,(1,1,1))
    tables,outside,_ = reconstruct_tables(regions,[word],np.full((200,200),255,np.uint8))
    assert tables[0].values == [[None,'edge'],[None,None]]
    assert not outside


def test_coincident_edges_cannot_split_into_duplicate_anchors():
    from normdoc2json.ocr_tables import _cell_anchors
    # Many wide cells share the far side of a narrow cell. Their multiplicity
    # must not drag its two sides into the same rounded coordinate.
    boxes = [(65, i*100, 150, 100) for i in range(100)] + [(200,10000,15,100)]
    assert _cell_anchors(boxes, 0) == [65,200,215]
    assert _cell_anchors(list(reversed(boxes)), 0) == [65,200,215]


@pytest.mark.parametrize("direction", [-1, 1])
def test_tilted_rows_keep_merged_label_and_original_crops(direction):
    from normdoc2json.ocr_tables import _grid_cells

    def rectangle(x, y, w, h):
        return np.array([[x, y], [x+w-1, y], [x+w-1, y+h-1], [x, y+h-1]], np.int32)

    contours = [rectangle(20, 20, 175, 50), rectangle(195, 20, 225, 50)]
    for row in range(6):
        top = 70 + row*50
        if row % 2 == 0:
            contours.append(rectangle(20, top, 50, 100))
        for col in range(7):
            contours.append(rectangle(70+col*50, top+direction*(col-3)*3, 50, 50))
    mask = np.zeros((400, 450), np.uint8)
    cells = _grid_cells(contours, mask, mask)
    assert len(cells.xs) == 9
    assert len(cells.ys) == 8
    assert len(cells.ocr_boxes) == len(contours)
    assert cells.ocr_boxes[(20, 70, 70, 170)] == (20, 70, 70, 170)
    assert cells.ocr_boxes[(70, 70, 120, 120)][1] == 70-direction*9
    incomplete = _grid_cells(contours[:-1], mask, mask)
    assert not any("Tilted grid" in w for w in incomplete.warnings)
