import cv2
import numpy as np

from normdoc2json.image_io import ImagePage
from normdoc2json.ocr_engine import OCRWord
from normdoc2json.ocr_tables import GridCells, detect_grid, reconstruct_tables, recognize_cells
from normdoc2json.preprocessing import orient_page
from normdoc2json.partial_tables import split_aligned_rows


def test_aligned_numeric_lines_split_tall_inferred_row():
    image = np.full((240,400),255,np.uint8)
    xs = [0,100,200,300,400]
    for x in (10,110,210,310):
        cv2.putText(image,'8,5',(x,80),0,.8,0,2)
        cv2.putText(image,'11,0',(x,112),0,.8,0,2)
    ys = split_aligned_rows(image,xs,[0,40,160,200,240])
    assert len(ys)==6
    assert 80 <= ys[2] <= 96
    assert all(type(y) is int for y in ys)


def test_multiline_label_in_one_column_does_not_split_row():
    image = np.full((240,400),255,np.uint8)
    for y in (80,112):
        cv2.putText(image,'label',(5,y),0,.7,0,2)
    ys = [0,40,160,200,240]
    assert split_aligned_rows(image,[0,100,200,300,400],ys)==ys


def open_table(image, top=300):
    words = []
    for x in range(300,1301,200):
        cv2.line(image,(x,top),(x,top+650),0,2)
    for r in range(6):
        for c in range(5):
            if (r,c) == (2,2):
                continue
            x,y = 355+c*200, top+70+r*100
            text = str(10+r*5+c)
            cv2.putText(image,text,(x,y),cv2.FONT_HERSHEY_SIMPLEX,1,0,2)
            words.append(OCRWord(text,(x,y-24,x+40,y),.99,(r,1,1)))
    return words


def test_open_grid_recovers_rows_without_inventing_blank_values():
    image = np.full((1500,1800),255,np.uint8)
    words = open_table(image)
    regions,clean = detect_grid(image)
    tables,outside,warnings = reconstruct_tables(regions,words,clean)
    assert len(tables) == 1
    assert tables[0].values == [[None if (r,c)==(2,2) else str(10+r*5+c)
                                 for c in range(5)] for r in range(6)]
    assert not outside
    assert not tables[0].merged_ranges
    assert any('inferred' in warning for warning in warnings)


def test_separate_open_tables_do_not_join_across_page_whitespace():
    image = np.full((2400,1800),255,np.uint8)
    words = open_table(image,250) + open_table(image,1400)
    regions,clean = detect_grid(image)
    tables,_,_ = reconstruct_tables(regions,words,clean)
    assert len(tables) == 2
    assert all(len(t.values)==6 and len(t.values[0])==5 for t in tables)
    assert tables[0].bbox[3] < tables[1].bbox[1]


def test_open_outer_edge_retains_first_column():
    image = np.full((1500,1800),255,np.uint8)
    words = open_table(image)
    image[:,298:303] = 255
    cv2.line(image,(300,300),(1300,300),0,2)
    regions,clean = detect_grid(image)
    tables,outside,_ = reconstruct_tables(regions,words,clean)
    assert len(tables) == 1
    assert [r[0] for r in tables[0].values] == ['10','15','20','25','30','35']
    assert all(len(r)==5 for r in tables[0].values)
    assert not outside


def test_orientation_rotates_pixels_and_dpi_together():
    class Engine:
        def orientation(self,image):
            return 90, 8.
    image = np.zeros((60,100,3),np.uint8)
    image[10,20] = 255
    page = ImagePage('test',1,image,(200,300))
    oriented = orient_page(page,Engine())
    assert oriented.image.shape == (100,60,3)
    assert np.array_equal(oriented.image,np.rot90(image,-1))
    assert oriented.dpi == (300,200)
    assert oriented.warnings
    assert page.image.shape == (60,100,3)


def test_uncertain_orientation_keeps_original_page():
    class Engine:
        def orientation(self,image):
            return 90, 1.
    page = ImagePage('test',1,np.zeros((60,100,3),np.uint8),(300,300))
    assert orient_page(page,Engine()) is page


def test_large_table_ocr_uses_bounded_strips_without_losing_coordinates():
    image = np.full((18000,120),255,np.uint8)
    cells = []
    for y in range(0,18000,60):
        for x in (0,60):
            image[y+20:y+34,x+20:x+30] = 0
            cells.append((x,y,x+60,y+60))
    class Engine:
        shapes = []
        def recognize(self,strip,psm=6):
            self.shapes.append(strip.shape)
            assert max(strip.shape) < 32767
            _,_,stats,_ = cv2.connectedComponentsWithStats((strip<128).astype(np.uint8))
            return [OCRWord('7',(int(x),int(y),int(x+w),int(y+h)),1.,(1,1,i))
                    for i,(x,y,w,h,area) in enumerate(stats[1:])]
    engine = Engine()
    grid = GridCells(cells,[0,60,120],list(range(0,18001,60)),body_only=True)
    words = recognize_cells([((0,0,120,18000),grid)],image,engine)
    assert len(engine.shapes) == 2
    assert len(words) == len(cells)
    assert {tuple(w.bbox) for w in words} == {(x+20,y+20,x+30,y+34) for x,y,_,_ in cells}
