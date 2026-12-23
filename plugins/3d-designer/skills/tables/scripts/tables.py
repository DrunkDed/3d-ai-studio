#!/usr/bin/env python3
"""Workbook with the parts list, print plates and print settings.

  tables.py plan.json project.3mf out.xlsx [parts.json]

parts.json is the product contents of the hardware skill. A plain list of purchased items
also works: [{"name": "Саморез 3×12", "count": 4, "note": "..."}]
"""
import json, sys
from pathlib import Path

import trimesh
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def sheet(wb, title, head, rows, note=None):
    ws = wb.create_sheet(title)
    ws.append(head)
    for r in rows:
        ws.append(r)
    for c in ws[1]:
        c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="E5E7EB")
    for i, col in enumerate(ws.columns, 1):
        ws.column_dimensions[get_column_letter(i)].width = min(60, max(len(str(c.value or "")) for c in col) + 3)
    for row in ws.iter_rows():
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "A2"
    if note:
        ws.append([])
        ws.append([note])
        ws.cell(ws.max_row, 1).alignment = Alignment(wrap_text=False)
    return ws


def contents(wb, path, printed):
    """Sheets for everything that is not printed; returns nothing, stops on an incomplete list."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hardware/scripts"))
    import hardware
    d, errors = hardware.read(path)
    hardware.stop(errors)
    what = lambda x: hardware.describe(x) or printed.get(x["name"]) or printed.get(x["id"], "")
    sheet(wb, "Состав", ["Поз.", "Наименование", "Вид", "Обозначение, материал", "На изделие", "Всего", "Установка"],
          [[x["pos"], x["name"], hardware.KINDS[x["kind"]], what(x), x["count"], x["total"], x.get("install", "")] for x in d["items"]],
          f"Изделий: {d['products']}. Номера позиций те же, что на сборочном чертеже.")
    buy = [x for x in d["items"] if x["kind"] == "buy"]
    if buy:
        sheet(wb, "Покупные", ["Поз.", "Наименование", "Обозначение", "Материал", "На изделие", "Всего", "В наличии", "Докупить", "Примечание"],
              [[x["pos"], x["name"], x["spec"], x.get("material", ""), x["count"], x["total"],
                *(("проверить", "проверить") if x["have"] is None else (x["have"], x["total"] - x["have"])), x.get("note", "")] for x in buy])
    make = [x for x in d["items"] if x["kind"] == "make"]
    if make:
        sheet(wb, "На изготовление", ["Поз.", "Наименование", "Материал", "Обработка", "На изделие", "Всего", "Общие допуски",
                                      "Шероховатость", "Покрытие, кромки", "Сопряжение", "Задание"],
              [[x["pos"], x["name"], x["material"], x["process"], x["count"], x["total"], x["general_tolerance"], x.get("roughness", ""),
                x.get("finish", ""), x.get("fit", ""), f"make/{x['id']}/{x['id']}.pdf"] for x in make])


def main(plan_path, project, out, bought=None):
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    lay = json.loads(Path(project).with_suffix(".layout.json").read_text(encoding="utf-8"))
    here, rows = Path(plan_path).resolve().parent, []
    for i, p in enumerate(plan["parts"], 1):
        bodies = p.get("bodies") or [p]
        meshes = [trimesh.load(here / b["file"], force="mesh") for b in bodies]
        for m in meshes:
            m.merge_vertices()
        e = trimesh.util.concatenate(meshes).extents
        used = [lay["filaments"][int(b.get("filament", p.get("filament", 1))) - 1] for b in bodies]
        join = lambda values: ", ".join(dict.fromkeys(values))
        rows.append([i, p.get("name") or Path(bodies[0]["file"]).stem, int(p.get("count", 1)),
                     join(f["preset"].split(" @")[0] for f in used), join(f["color"] for f in used),
                     *(round(float(x), 2) for x in e), round(sum(abs(m.volume) for m in meshes) / 1000, 2),
                     join(Path(b["file"]).name for b in bodies)])
    wb = Workbook()
    wb.remove(wb.active)
    sheet(wb, "Детали", ["№", "Деталь", "Кол-во", "Материал", "Цвет", "X, мм", "Y, мм", "Z, мм", "Объём, см³", "Файл"], rows,
          "Объём указан для сплошного тела. Расход пластика и время покажет Bambu Studio после нарезки.")
    if bought:
        b = json.loads(Path(bought).read_text(encoding="utf-8"))
    if bought and isinstance(b, dict):
        contents(wb, bought, {k: r[3] for r in rows for k in (r[1], Path(r[9].split(", ")[0]).stem)})
    elif bought:
        sheet(wb, "Покупные", ["№", "Наименование", "Кол-во", "Примечание"],
              [[i, x["name"], x["count"], x.get("note", "")] for i, x in enumerate(b, 1)])
    prow = []
    for p in lay["plates"]:
        cnt = {}
        for x in p["parts"]:
            cnt[x["name"]] = cnt.get(x["name"], 0) + 1
        prow.append([p["plate"], p["name"], p["bed_type"], ", ".join(lay["filaments"][f - 1]["preset"].split(" @")[0] for f in p["filaments"]),
                     ", ".join(f"{k} × {v}" for k, v in cnt.items())])
    sheet(wb, "Столы", ["Стол", "Название", "Покрытие", "Материал", "Детали"], prow)
    flat = lambda v: ", ".join(dict.fromkeys(v)) if isinstance(v, list) else v
    ams = {True: "есть", False: "нет"}.get(lay.get("ams"), "не указано")
    conf = [["Принтер", lay["printer"], ""], ["AMS", ams, "настройки материалов берутся из катушек" if lay.get("ams") else ""],
            ["Профиль печати", lay["process"], ""]]
    conf += [[k, flat(v), "изменено относительно профиля"] for k, v in lay["process_changes"].items()]
    for i, f in enumerate(lay["filaments"], 1):
        conf.append([f"Материал {i}", f["preset"], f["color"]])
        conf += [[k, flat(v), f"изменено для материала {i}"] for k, v in f["changes"].items()]
    for p in plan["parts"]:
        conf += [[k, str(v), f"только для детали «{p.get('name')}»"] for k, v in (p.get("settings") or {}).items()]
    sheet(wb, "Настройки", ["Параметр", "Значение", "Примечание"], conf)
    wb.save(out)
    print("Готово:", out)


if __name__ == "__main__":
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    main(*sys.argv[1:5])
