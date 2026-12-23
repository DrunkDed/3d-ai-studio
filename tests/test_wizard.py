"""Карта визарда, блокировки, устаревание, согласования, несколько STL."""
import json
import sys

import pytest

from conftest import SKILLS, run

sys.path.insert(0, str(SKILLS / "start/scripts"))
from wizard_map import ITEMS, MODES  # noqa: E402

P = "start/scripts/project.py"


@pytest.fixture
def product(tmp_path):
    """Папка изделия и короткая запись команд."""
    class Product:
        root = tmp_path / "item"

        def __call__(self, *args, ok=True):
            return run(P, "-C", self.root, *args, ok=ok)

        def file(self, name, text="1"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            return name

        def state(self, id_):
            return json.loads(self("status", "--json"))["items"][id_]["state"]

        def to_drawing(self):
            self("init", "Кронштейн", "--mode", "engineering")
            for id_, value in (("goal", "держит полку"), ("printer", "P1S, 0,4"), ("size", "90 × 60"), ("material", "PETG"),
                               ("mating", "труба 25 мм"), ("loads", "50 Н вниз")):
                self("set", id_, value)
            self("set", "model", "корпус", "--files", self.file("models/model.py"))
            self("skip", "hardware", "--reason", "всё печатается")
            self("set", "strength", "запас 3")
            self("approve", "drawing", "--quote", "да, верно", "--files", self.file("drawings/a.pdf"))
    return Product()


def test_map_is_consistent():
    ids = [i["id"] for i in ITEMS]
    assert len(set(ids)) == len(ids)
    for n, item in enumerate(ITEMS):
        assert set(item["needs"]) <= set(ids[:n]), item["id"]   # раньше в списке, значит без циклов
        assert item["kind"] in ("data", "work", "gate")
        assert not (item["kind"] == "gate" and item.get("skip")), "согласование нельзя пропустить"
    for mode in MODES:
        shown = {i["id"]: i for i in ITEMS if mode in i["modes"]}
        gates = [i for i in shown if shown[i]["kind"] == "gate" and i != "release"]
        assert gates and set(gates) & set(shown["print"]["needs"])


def test_blocked_item_names_reason(product):
    product("init", "Кот")
    out = product("set", "size", "34 мм", ok=False)
    assert "Сначала: Цель и режим" in out
    assert "выбери режим" in product("set", "goal", "фигурка", ok=False)


def test_free_order(product):
    product("init", "Кот", "--mode", "mixed")
    product("set", "printer", "A1, 0,4")
    product("set", "goal", "фигурка на подставке")
    product("set", "colors", "рыжий, розовый")
    assert product.state("size") == "open" and product.state("material") == "open"


def test_change_marks_dependents_stale(product):
    product.to_drawing()
    assert product.state("print") == "open"
    out = product("set", "size", "90 × 70")
    assert "Устарело" in out
    assert [product.state(i) for i in ("model", "hardware", "strength", "drawing", "print")] == ["stale"] * 4 + ["blocked"]
    assert product.state("material") == "done"
    # Модель пересмотрена, но не изменилась: остальное снова действительно.
    product("set", "model", "корпус", "--files", "models/model.py")
    assert product.state("drawing") == "done"
    # А изменённая модель требует нового расчёта и согласования.
    product.file("models/model.py", "2")
    assert product.state("model") == "stale"
    product("set", "model", "корпус", "--files", "models/model.py")
    assert product.state("drawing") == "stale"
    assert "устарело" in product("set", "print", "готов", ok=False)


def test_project_from_before_hardware_stays_approved(product):
    product.to_drawing()
    path = product.root / "project.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["items"]["hardware"], data["items"]["drawing"]["basis"]["hardware"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert product.state("drawing") == "done" and product.state("hardware") == "skipped"
    product("set", "print", "готов")
    product("reopen", "hardware", "--note", "нужна втулка")
    product("set", "hardware", "втулка, штифт")
    assert product.state("drawing") == "stale"


def test_missing_file_is_stale(product):
    product.to_drawing()
    (product.root / "drawings/a.pdf").unlink()
    assert product.state("drawing") == "stale"
    assert "нет файла drawings/a.pdf" in product("status")


def test_gate_needs_user_words_and_files(product):
    product.to_drawing()
    assert "только пользователь" in product("set", "drawing", "ок", ok=False)
    assert "Молчание" in product("approve", "drawing", "--quote", " ", "--files", "drawings/a.pdf", ok=False)
    assert "не согласование" in product("approve", "size", "--quote", "да", "--files", "drawings/a.pdf", ok=False)
    product("reopen", "drawing", "--note", "сдвинуть вырез")
    assert product.state("drawing") == "open" and product.state("print") == "blocked"
    assert "сдвинуть вырез" in product("status")


def test_reopened_item_keeps_dependents_stale(product):
    product.to_drawing()
    product("set", "print", "готов", "--files", product.file("print/a.3mf"))
    product("reopen", "drawing", "--note", "другой цвет")
    assert product.state("print") == "stale"
    product("approve", "drawing", "--quote", "теперь да", "--files", "drawings/a.pdf")
    assert product.state("print") == "stale"


def test_mode_change_keeps_work_and_adds_gate(product):
    product("init", "Кот", "--mode", "art")
    product("set", "goal", "фигурка")
    product("set", "size", "34 мм")
    product("mesh", "body", "--file", product.file("inputs/cat.stl"), "--role", "фигура", "--size", "z=34")
    product("set", "meshes", "кот")
    product("approve", "form", "--quote", "да", "--files", "inputs/cat.stl")
    product("mode", "mixed")
    assert product.state("form") == "done" and product.state("zone") == "blocked"


def test_several_meshes(product):
    product("init", "Кот", "--mode", "art")
    product("set", "goal", "фигурка")
    product("mesh", "body", "--file", product.file("inputs/cat.stl"), "--role", "фигура", "--size", "z=34")
    product("mesh", "hat", "--file", product.file("inputs/hat.stl"), "--role", "шляпа")
    out = product("set", "meshes", "кот в шляпе", ok=False)
    assert "не указан размер «hat»" in out and "как «hat» соединяется" in out
    product("mesh", "hat", "--size", "z=8,5")
    product("join", "hat", "body", "--how", "pin", "--note", "штифт 3 мм")
    product("set", "meshes", "кот в шляпе")
    # Замена одного файла: стык и набор пересмотреть.
    product("mesh", "hat", "--file", product.file("inputs/hat2.stl", "2"))
    assert product.state("meshes") == "stale"
    assert "пересмотри стык body + hat" in product("set", "meshes", "кот в шляпе", ok=False)
    product("join", "body", "hat", "--how", "pin")
    product("set", "meshes", "кот в шляпе")
    assert product.state("meshes") == "done"
    assert "| hat | `inputs/hat2.stl` | шляпа | z=8.5 |" in (product.root / "design.md").read_text(encoding="utf-8")
    product("mesh", "hat", "--remove")
    product("set", "meshes", "кот")


def test_files_must_be_inside_product(product, tmp_path):
    product("init", "Кот", "--mode", "art")
    (tmp_path / "x.png").write_text("1")
    assert "вне папки" in product("set", "goal", "фигурка", "--files", tmp_path / "x.png", ok=False)


def test_design_md_keeps_text_written_by_hand(product):
    product("init", "Кронштейн", "--mode", "engineering")
    path = product.root / "design.md"
    path.write_text(path.read_text(encoding="utf-8") + "\nСтенка 3 мм из-за вибрации.\n", encoding="utf-8")
    product("decide", "Крышка на винтах", "--why", "нужно открывать")
    product("ask", "Какой кабель?")
    product("next", "Показать чертёж")
    text = path.read_text(encoding="utf-8")
    assert text.count("<!-- wizard:begin") == 1 and "из-за вибрации" in text and "Почему: нужно открывать" in text
    assert "Какой кабель?" in text and "Следующий шаг: Показать чертёж" in text
    product("answer", "1", "USB-C")
    assert "Какой кабель? USB-C" in path.read_text(encoding="utf-8")
