from norm_importer.grid_mapper import map_raw_grid_to_table_grid
from norm_importer.schema import AxisCondition

def test_day3_plan_v5_units_and_bounds_for_length_depth_feed_pitch():
    """День 3 (26–28 дек.): сохранение границ и единиц измерения для длины, глубины, подачи и шага."""
    g_depth, w_depth = map_raw_grid_to_table_grid([
        ["Диаметр D, мм", "Глубина сверления H, мм, до", "", ""],
        ["Диаметр D, мм", "10", "25", "50"],
        ["6", "0,22", "0,35", "0,48"],
        ["12", "0,28", "0,42", "0,58"],
    ])
    assert w_depth == []
    assert g_depth.row_param_name == "diameter_d_mm"
    assert g_depth.row_unit == "mm"
    assert g_depth.col_param_name == "depth_h_mm"
    assert g_depth.col_unit == "mm"
    assert g_depth.col_condition == AxisCondition.UP_TO
    assert g_depth.rows_range == [6.0, 12.0]
    assert g_depth.cols_range == [10.0, 25.0, 50.0]

    g_pitch, w_pitch = map_raw_grid_to_table_grid([
        ["Подача S, мм/об", "Шаг резьбы P, мм", ""],
        ["Подача S, мм/об", "1,25", "1,75"],
        ["0,15", "0,40", "0,55"],
    ])
    assert w_pitch == []
    assert g_pitch.row_param_name == "feed_s_mm"
    assert g_pitch.row_unit == "mm/rev"
    assert g_pitch.col_param_name == "thread_pitch_mm"
    assert g_pitch.col_unit == "mm"

def test_day3_plan_v5_page77_13_columns_after_diameter_regimes_and_time():
    """День 3 (26–28 дек.): стр. 77 — проверка 13 столбцов после диаметра (5 столбцов режимов + 8 столбцов времени)."""
    top_row = [
        "Диаметр D, мм",
        "Режимы резания", "", "", "", "",
        "Время на поверхность T, мин, при длине L, мм, до", "", "", "", "", "", "", "",
    ]
    leaf_row = [
        "Диаметр D, мм",
        "t, мм", "i", "S, мм/об", "v, м/мин", "n, об/мин",
        "15", "20", "25", "30", "40", "50", "60", "75",
    ]
    data_row_1 = [
        "20",
        "2,0", "1", "0,35", "95", "1500",
        "3,10", "3,20", "3,30", "3,40", "3,50", "3,60", "3,75", "3,90",
    ]
    data_row_2 = [
        "30",
        "2,5", "1", "0,40", "90", "950",
        "3,30", "3,40", "3,50", "3,60", "3,70", "3,80", "3,90", "4,10",
    ]

    grid, warnings = map_raw_grid_to_table_grid([top_row, leaf_row, data_row_1, data_row_2])

    assert len(grid.cols_range) == 13
    assert len(grid.column_roles) == 13
    assert grid.column_roles[:5] == ["regime", "regime", "regime", "regime", "regime"]
    assert grid.column_roles[5:] == ["time"] * 8

    assert grid.rows_range == [20.0, 30.0]
    assert grid.row_unit == "mm"
    assert grid.values_matrix[0][0] == 2.0    
    assert grid.values_matrix[0][4] == 1500.0 
    assert grid.values_matrix[0][5] == 3.10   
    assert grid.values_matrix[0][12] == 3.90  
    assert grid.values_matrix[1][12] == 4.10  

    assert any("5 ст. режимов" in w and "8 ст. нормативов времени" in w for w in warnings)
