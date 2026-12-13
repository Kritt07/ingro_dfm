# Спецификация формата выходных данных NormDoc2JSON (`JSON_SCHEMA_SPEC.md`)

**Версия схемы:** `1.0`

**Основание:** Техническое задание `ИНГРО.ТЗ.02-2026`, Приложение А (обязательное).

**Машиночитаемая JSON Schema (Draft 2020-12):** `norm_importer/normdoc_schema.json` (генерируется автоматически из Pydantic-модели `norm_importer.schema.NormDocDocument`).

**Кодировка файла:** UTF-8 без BOM (`.json`).

---

## 1. Структура корневого объекта (`NormDocDocument`)

| Поле | Тип | Обязательно | Описание |
| :--- | :--- | :---: | :--- |
| `schema_version` | `string` | Нет | Версия контракта выходного JSON (по умолчанию `"1.0"`). |
| `source_metadata` | `SourceMetadata` | Да | Метаданные исходного файла, метод извлечения и диагностика качества. |
| `cards` | `Array[NormCard]` | Да | Непустой массив распознанных нормировочных карт (`minItems: 1`). |

---

## 2. Метаданные источника (`SourceMetadata`)

| Поле | Тип | Обязательно | Описание |
| :--- | :--- | :---: | :--- |
| `source_file` | `string` | Да | Имя или относительный путь исходного файла (например, `"OUNV_Part1.pdf"`). |
| `source_format` | `enum` | Да | Определённый формат: `pdf_vector`, `pdf_scanned`, `pdf_hybrid`, `docx`, `doc`, `rtf`, `odt`, `txt`, `xlsx`, `xls`, `csv`, `ods`, `image`, `tiff`. |
| `page_number` | `integer \| null` | Нет | Номер страницы источника (начиная с `1`). |
| `extraction_method` | `string` | Да | Идентификатор использованного экстрактора (`normdoc2json.pdf`, `python-docx`, `normdoc2json.spreadsheets`, `ocr_tesseract` и др.). |
| `ocr_confidence_avg` | `number \| null` | Нет | Средняя уверенность распознавания OCR в диапазоне `[0.0, 1.0]` (`null` для не-OCR форматов). |
| `requires_manual_review` | `boolean` | Нет | Флаг необходимости ручной проверки технологом перед передачей в расчётное ядро (`true` при наличии предупреждений, пустых ячеек или низкой уверенности OCR). |
| `warnings` | `Array[string]` | Нет | Список диагностических сообщений, предупреждений парсера и замечаний валидации. |

---

## 3. Нормировочная карта (`NormCard`)

| Поле | Тип | Обязательно | Описание |
| :--- | :--- | :---: | :--- |
| `card_id` | `string` | Да | Уникальный код нормировочной карты (например, `"OUNV_MPC1_CARD_04"`). |
| `card_title` | `string` | Да | Полный заголовок карты из документа. |
| `applicability_conditions` | `ApplicabilityConditions` | Да | Условия технологической применимости карты. |
| `calculation_formula` | `string` | Да | Нормализованная расчётная формула карты (например, `"(Ttbl + Tvid) * Ktch * Kkotv * Kgest"`). |
| `result_unit` | `enum` | Нет | Единица измерения результата: `"min"` (минуты), `"hour"` (нормо-часы) или `"pct"` (проценты). По умолчанию `"min"`. |
| `table_grid` | `TableGrid` | Да | Двумерная или одномерная сетка нормативных значений с границами осей. |
| `notes_and_coefficients` | `Array[NoteCoefficientRule]` | Нет | Список правил поправочных коэффициентов и поправок, извлечённых из примечаний. |

---

## 4. Условия применимости (`ApplicabilityConditions`)

| Поле | Тип | Описание |
| :--- | :--- | :--- |
| `operation_type` | `string` | Вид технологической операции (`"Сверление"`, `"Точение"`, `"Фрезерование"`, `"Шлифование"` и др.). |
| `production_type` | `string \| null` | Тип производства (`"Единичное и мелкосерийное"`, `"Среднесерийное"`, `"Крупносерийное и массовое"`). |
| `material_group` | `string \| null` | Группа обрабатываемого материала с указанием твёрдости (например, `"Сталь 170...210 HB"`, `"Чугун серый, HB 1.76-2.15 ГПа"`). |
| `equipment_filter` | `string \| null` | Тип или модель оборудования (`"Вертикально- и радиально-сверлильные станки"`). |
| `tool_material` | `string \| null` | Марка материала режущей части инструмента (`"Р6М5"`, `"Т15К6"`, `"ВК8"`, `"CBN"`). |
| `extra_params` | `object` | Дополнительные параметры шапки: `roughness_ra`, `roughness_rz`, `it_grade`, `ld_ratio`, `hardness`. |

---

## 5. Нормативная таблица (`TableGrid`)

| Поле | Тип | Обязательно | Описание |
| :--- | :--- | :---: | :--- |
| `row_param_name` | `string` | Да | Каноническое имя параметра по строкам (`diameter_d_mm`, `length_l_mm`, `allowance_t_mm`, `mass_kg` и др.). |
| `row_condition` | `enum` | Нет | Условие интервала строк: `"up_to"` («до»), `"over"` («свыше»), `"exact"` («точно»). |
| `col_param_name` | `string \| null` | Нет | Имя параметра по столбцам (`null` для одномерных таблиц). |
| `col_condition` | `enum \| null` | Нет | Условие интервала столбцов (`"up_to"`, `"over"`, `"exact"`). |
| `rows_range` | `Array[number \| string]` | Да | Границы интервалов строк (`minItems: 1`). |
| `cols_range` | `Array[number \| string]` | Нет | Границы интервалов столбцов (пустой массив `[]` для одномерных таблиц). |
| `values_matrix` | `Array[Array[number \| [number, number] \| null]]` | Да | Прямоугольная матрица нормативов: число `float`, прочерк/пустота `null` или интервал `[min, max]`. Число строк строго равно `len(rows_range)`, ширина каждой строки равна `len(cols_range)` (или `1` при пустом `cols_range`). Значения `NaN` и `Inf` запрещены. |

---

## 6. Правила поправочных коэффициентов (`NoteCoefficientRule`)

| Поле | Тип | Описание |
| :--- | :--- | :--- |
| `note_id` | `string` | Идентификатор правила (`"NOTE_01"`, `"NOTE_02"`, ...). |
| `raw_text` | `string` | Исходный очищенный текст клаузы примечания. |
| `condition_key` | `string` | Ключ условия срабатывания (`is_blind_hole`, `l_to_d_ratio_gt_3`, `depth_mm_range`, `material_group` и др.). |
| `condition_value` | `boolean \| number \| string` | Целевое значение условия (`true`, `"5-10"`, `"cast_iron"` и т.д.). |
| `modifier_operation` | `enum` | Тип операции: `"multiply"`, `"add"`, `"subtract"`, `"override"`. |
| `target_variable` | `string` | Целевая переменная формулы (`"Ttbl"`, `"Tvu"`, `"Tvid"`). |
| `factor` | `number` | Числовой коэффициент или поправка времени (переведённая в `result_unit` карты). |
