"""Расчёт прочности сверяется с задачами, где ответ известен по формулам."""
import json, math

import pytest
from build123d import Axis, Box, Cylinder, Pos, Rot, export_step, fillet

from conftest import run

E, XY = 1540, 34     # PETG HF


def solve(d, shape, ok=True, **case):
    export_step(shape, str(d / "part.step"))
    base = dict(material="PETG HF", layer_axis="z", load_type="intermittent", critical=False, temperature=20)
    (d / "case.json").write_text(json.dumps({**base, **case}), encoding="utf-8")
    out = run("strength/scripts/strength.py", "run", d / "part.step", d / "case.json", d / "out", ok=ok)
    return json.loads((d / "out/case-report.json").read_text(encoding="utf-8")) if ok else out


BEAM = Pos(50, 0, 0) * Box(100, 10, 10)
ROOT = [{"axis": "x", "at": 0}]
TIP = [{"axis": "x", "at": 100, "force": [0, 0, -10]}]


def test_cantilever_matches_formula(tmp_path):
    r = solve(tmp_path, BEAM, fixed=ROOT, loads=TIP)
    assert r["deflection_mm"] == pytest.approx(10 * 100**3 / (3 * E * 10**4 / 12), rel=.03)
    assert r["used_percent"] == pytest.approx(100 * 10 * 100 * 6 / 10**3 / XY, rel=.12)
    assert r["mesh_converged"] and r["verdict"] == "проходит"
    assert (tmp_path / "out/case.png").stat().st_size > 20_000


def test_pressure_pushes_into_part(tmp_path):
    r = solve(tmp_path, BEAM, fixed=ROOT, loads=[{"axis": "z", "at": 5, "pressure": 0.01}])
    assert r["force_n"] == pytest.approx([0, 0, -10], abs=.01)
    assert r["deflection_mm"] == pytest.approx(10 * 100**3 / (8 * E * 10**4 / 12), rel=.03)


def test_hole_raises_stress(tmp_path):
    """Растянутая пластина с отверстием: коэффициент Хауленда 3,14 при d/W = 0,2."""
    r = solve(tmp_path, Box(100, 40, 4) - Cylinder(4, 10), loads=[{"axis": "x", "at": 50, "force": [800, 0, 0]}],
              fixed=[{"axis": "x", "at": -50}])
    assert r["used_percent"] == pytest.approx(100 * 3.14 * 800 / 160 / XY, rel=.12)
    assert abs(r["peak_at"][0]) < 1 and abs(abs(r["peak_at"][1]) - 4) < .3


def test_buckling_matches_euler_every_time(tmp_path):
    shape = Pos(0, 0, 60) * Box(10, 3, 120)
    for _ in range(2):
        r = solve(tmp_path, shape, fixed=[{"axis": "z", "at": 0}], loads=[{"axis": "z", "at": 120, "force": [0, 0, -10]}])
        assert r["buckling_factor"] == pytest.approx(math.pi**2 * E * 10 * 27 / 12 / (4 * 120**2) / 10, rel=.05)
        assert r["checks"]["устойчивость"] == "не проходит" and r["checks"]["прочность"] == "проходит"


def test_layers_are_weaker(tmp_path):
    along = solve(tmp_path, BEAM, fixed=ROOT, loads=TIP)
    across = solve(tmp_path, BEAM, fixed=ROOT, loads=TIP, layer_axis="x")
    assert across["weak_spot"] == "слои"
    assert across["used_percent"] == pytest.approx(along["used_percent"] * XY / 23, rel=.1)


def bracket(radius):
    b = Pos(20, 0, 2) * Box(40, 30, 4) + Pos(2, 0, 25) * Box(4, 30, 50)
    inner = [e for e in b.edges().filter_by(Axis.Y) if abs(e.center().X - 4) < .01 and abs(e.center().Z - 4) < .01]
    b = fillet(inner, radius) if radius else b
    for y in (-8, 8):
        b -= Pos(2, y, 38) * Rot(0, 90, 0) * Cylinder(2.5, 10)
    return b


HOLES = [{"hole": [2, 8, 38]}, {"hole": [2, -8, 38]}]


def test_sharp_corner_is_not_judged(tmp_path):
    back = [{"axis": "x", "at": 0}]
    load = [{"axis": "z", "at": 4, "force": [0, 0, -20]}]
    r = solve(tmp_path, bracket(0), fixed=back, loads=load)
    assert r["verdict"] == "не определено" and not r["mesh_converged"]
    assert r["peak_at"][0] == pytest.approx(4, abs=.2) and r["peak_at"][2] == pytest.approx(4, abs=.2)
    assert solve(tmp_path, bracket(4), fixed=back, loads=load)["mesh_converged"]


def test_duration_heat_and_deflection_change_verdict(tmp_path):
    r = solve(tmp_path, BEAM, fixed=ROOT, loads=TIP, load_type="continuous", max_deflection=5)
    assert r["verdict"] == "на грани" and r["allowed_percent"] == [10, 25]
    assert solve(tmp_path, BEAM, fixed=ROOT, loads=TIP, temperature=70)["verdict"] == "не проходит"
    assert solve(tmp_path, BEAM, fixed=ROOT, loads=TIP, max_deflection=1)["checks"]["прогиб"] == "не проходит"


def test_bolted_bracket(tmp_path):
    r = solve(tmp_path, bracket(4), fixed=HOLES, loads=[{"axis": "z", "at": 4, "at_point": [35, 0, 4], "radius": 4, "force": [0, 0, -5]}])
    assert r["mesh_converged"] and r["force_n"] == pytest.approx([0, 0, -5], abs=.01)


@pytest.mark.parametrize("change, words", [
    (dict(fixed=[{"axis": "x", "at": 0, "dof": "x"}]), "закреплена не полностью"),
    (dict(fixed=[{"axis": "x", "at": 3}]), "грань не найдена"),
    (dict(material="Nylon X"), "нет в таблице"),
    (dict(load_type="постоянная"), "load_type"),
    (dict(loads=[{"axis": "x", "at": 100}]), "force или pressure"),
])
def test_bad_case_is_refused(tmp_path, change, words):
    assert words in solve(tmp_path, BEAM, ok=False, **{**dict(fixed=ROOT, loads=TIP), **change})


def test_two_bodies_are_refused(tmp_path):
    assert "Считай каждую деталь" in solve(tmp_path, BEAM + Pos(0, 50, 0) * Box(5, 5, 5), ok=False, fixed=ROOT, loads=TIP)
