"""Непечатные детали: состав, сборка, задание мастеру, таблицы."""
import json
import subprocess
import sys

import pytest
from conftest import run
from openpyxl import load_workbook

H = "hardware/scripts/hardware.py"


@pytest.fixture
def change(hinge):
    def edit(id_=None, **fields):
        path = hinge / "docs/parts.json"
        d = json.loads(path.read_text(encoding="utf-8"))
        target = next(x for x in d["items"] if x["id"] == id_) if id_ else d
        for k, v in fields.items():
            target.pop(k, None) if v is None else target.update({k: v})
        path.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        return path
    return edit


def check(hinge, ok=True):
    return run(H, "check", hinge / "docs/parts.json", hinge / "print/plan.json", ok=ok)


def test_example_is_complete(hinge):
    out = check(hinge)
    assert "печать 2, покупная 2, изготовить 1" in out and "ВНИМАНИЕ" not in out


def test_incomplete_items_are_refused(hinge, change):
    change("bush", material=None, general_tolerance=None)
    change("pin", spec=None)
    change("anchor", count=3)
    out = check(hinge, ok=False)
    for text in ("не указано material", "не указано general_tolerance", "не указано spec", "в сборке 2 шт., в составе 3"):
        assert text in out
    assert "не указано material" in run(H, "tasks", hinge / "docs/parts.json", hinge / "make", ok=False)


def test_part_outside_the_assembly_needs_a_reason(hinge, change):
    path = change()
    d = json.loads(path.read_text(encoding="utf-8"))
    d["items"].append({"id": "glue", "kind": "buy", "name": "Клей", "count": 1, "spec": "эпоксидный, 5 г"})
    path.write_text(json.dumps(d), encoding="utf-8")
    assert "в сборке 0 шт." in check(hinge, ok=False)
    change("glue", outside="расходный материал")
    assert "нет в сборке: расходный материал" in check(hinge)


def test_hardware_does_not_go_to_print(hinge):
    path = hinge / "print/plan.json"
    d = json.loads(path.read_text(encoding="utf-8"))
    d["parts"][1]["count"] = 1
    d["parts"].append({"name": "Втулка", "file": "../models/bush.stl", "count": 2, "filament": 1})
    path.write_text(json.dumps(d), encoding="utf-8")
    out = check(hinge, ok=False)
    assert "«Втулка с фланцем» не печатается" in out and "в плане печати 1 шт., нужно 2" in out


def test_interference_must_be_explained(hinge, change):
    model = hinge / "models/model.py"
    model.write_text(model.read_text(encoding="utf-8").replace("Circle(BUSH_D / 2), 60", "Circle(BUSH_D / 2 - .1), 60"), encoding="utf-8")
    subprocess.run([sys.executable, str(model)], check=True)
    assert "«Рычаг» и поз. 3 «Втулка с фланцем» пересекаются" in check(hinge, ok=False)
    change("bush", overlap="натяг 0,1 на сторону")
    assert "Заявлено намеренным" in check(hinge)


def test_stock_is_shared_between_items(hinge, change):
    change(stock=[{"id": "box", "name": "Коробка", "count": 3}, {"id": "bag", "name": "Пакет без счёта"}])
    change("pin", stock="box")
    change("anchor", stock="box")
    out = check(hinge)
    assert "«Штифт цилиндрический»: в наличии" not in out and "в наличии 1 шт. из 4, остальное докупить" in out
    change("anchor", stock="bag")
    assert "количество в наличии неизвестно" in check(hinge)
    change("anchor", stock="drawer")
    assert "в наличии нет «drawer»" in check(hinge, ok=False)


def test_old_step_of_a_made_part_is_found(hinge):
    (hinge / "models/bush.step").write_bytes((hinge / "models/lever.step").read_bytes())
    assert "отличается от bush.step" in check(hinge, ok=False)


def test_assembly_sheet(hinge):
    out = run(H, "assembly", hinge / "docs/parts.json", hinge / "drawings")
    assert "ВНИМАНИЕ" not in out      # каждая позиция видна
    assert (hinge / "drawings/assembly.pdf").stat().st_size > 5000


def test_task_for_the_machinist(hinge, change):
    old = hinge / "make/bush/old.step"
    old.parent.mkdir(parents=True)
    old.write_text("1")
    out = run(H, "tasks", hinge / "docs/parts.json", hinge / "make")
    assert "8 +0,06/+0,03" in out and "ВНИМАНИЕ" not in out
    assert sorted(p.name for p in (hinge / "make").rglob("*.*")) == ["bush.pdf", "bush.png", "bush.step"]
    sheet = json.loads((hinge / "drawings/bush.json").read_text(encoding="utf-8"))
    sheet["dims"] = [{k: v for k, v in d.items() if k != "tol"} for d in sheet["dims"][1:]]
    (hinge / "drawings/bush.json").write_text(json.dumps(sheet), encoding="utf-8")
    change("bush", roughness=None)
    out = run(H, "tasks", hinge / "docs/parts.json", hinge / "make")
    assert "ни у одного размера нет допуска" in out and "нет диаметров Ø14" in out and "не указано roughness" in out


def test_tables_list_parts_to_make_separately(hinge):
    book = hinge / "docs/t.xlsx"
    run("print-project/scripts/build_3mf.py", hinge / "print/plan.json", hinge / "print/p.3mf")
    run("tables/scripts/tables.py", hinge / "print/plan.json", hinge / "print/p.3mf", book, hinge / "docs/parts.json")
    wb = load_workbook(book)
    assert wb.sheetnames == ["Детали", "Состав", "Покупные", "На изготовление", "Столы", "Настройки"]
    cells = lambda name: [[c.value for c in r] for r in wb[name].iter_rows(min_row=2)]
    assert [r[:6] for r in cells("На изготовление")] == [[3, "Втулка с фланцем", "латунь ЛС59-1", "токарная", 1, 2]]
    assert [(r[0], *r[5:8]) for r in cells("Покупные")] == [(4, 2, 2, 0), (5, 4, 0, 4)]
    assert cells("Состав")[0][3] == "Bambu PETG HF"
