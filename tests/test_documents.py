from conftest import EXAMPLE, run
from openpyxl import load_workbook


def test_drawing(models, tmp_path):
    out = run("drawings/scripts/sheet.py", models / "korpus.step", tmp_path, EXAMPLE / "drawings/korpus.json")
    assert "90 × 60 × 30" in out and "стенка: 2,4" in out
    assert (tmp_path / "korpus.pdf").stat().st_size > 5000


def test_tables(plan, tmp_path):
    p, project, book = plan(), tmp_path / "p.3mf", tmp_path / "t.xlsx"
    run("print-project/scripts/build_3mf.py", p, project)
    run("tables/scripts/tables.py", p, project, book, EXAMPLE / "docs/purchased.json")
    wb = load_workbook(book)
    assert wb.sheetnames == ["Детали", "Покупные", "Столы", "Настройки"]
    assert [c.value for c in wb["Детали"][2]][1:3] == ["Корпус", 2]
