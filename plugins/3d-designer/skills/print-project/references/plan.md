# План печати (plan.json)

```json
{
  "title": "Корпус датчика",
  "printer": "P1S",
  "nozzle": 0.4,
  "process": {
    "preset": "0.20mm Standard @BBL X1C",
    "settings": {"wall_loops": 3, "sparse_infill_density": "20%", "sparse_infill_pattern": "gyroid"}
  },
  "filaments": [
    {"preset": "Bambu PETG HF", "color": "#2F6DB5"},
    {"preset": "Bambu PLA Matte", "color": "#F2F2F2", "settings": {"nozzle_temperature": 215}}
  ],
  "plates": [
    {"name": "Корпуса", "bed_type": "Textured PEI Plate"},
    {"name": "Крышки"}
  ],
  "parts": [
    {"name": "Корпус", "file": "../models/korpus.stl", "count": 2, "filament": 1, "plate": "Корпуса"},
    {"name": "Крышка", "file": "../models/kryshka.stl", "count": 2, "filament": 2, "plate": "Крышки",
     "rotate": [180, 0, 0], "settings": {"top_shell_layers": 5}}
  ],
  "spacing": 5,
  "edge": 5
}
```

| Поле | Обязательно | Значение |
|---|---|---|
| `printer`, `nozzle` | да / 0.4 | Модель Bambu Lab и диаметр сопла |
| `process.preset` | нет | Профиль печати; без него берётся профиль принтера по умолчанию |
| `process.settings` | нет | Отличия от профиля для всего проекта |
| `filaments[]` | да | Материалы по порядку. `preset` можно без части после `@` |
| `plates[]` | нет | Столы по порядку. `bed_type`: `Textured PEI Plate`, `Cool Plate`, `Engineering Plate`, `High Temp Plate`, `Supertack Plate`. `print_sequence`: `by layer` или `by object` |
| `parts[]` | да | `file` относительно плана (STL), `count`, `filament` (номер с 1), `plate`, `rotate` в градусах по X, Y, Z, `settings` только для этой детали |
| `parts[].bodies[]` | вместо `file` | Многоцветная деталь: `file`, `filament`, `name` на каждое тело. Тела касаются, но не пересекаются, и сохраняют взаимное положение из файлов |
| `spacing`, `edge` | нет | Зазор между деталями и отступ от края, мм |

- Не поместившееся переносится на следующий стол с тем же именем и номером: «Корпуса (2)».
- Имена настроек такие же, как в профилях Bambu Studio. Список допустимых имён и значений лежит в `option_schema.json`; неизвестное имя или значение останавливает сборку.
- Проценты пиши со знаком: `"20%"`. Логические значения: `true` и `false`.
- На столе с несколькими материалами слева сзади оставляется место под башню очистки.
- Раскладка считает детали прямоугольниками. Если нужна плотнее, пользователь нажмёт «Авторазмещение» в студии.
