"""Правка и сборка художественных STL."""
import json

import numpy as np
import pytest
import trimesh

from conftest import run

SCRIPT = "sculpt/scripts/sculpt.py"


@pytest.fixture
def item(tmp_path):
    """Снеговик в чужих единицах: тело и голова одним куском, нос отдельным файлом."""
    (tmp_path / "inputs").mkdir()
    (tmp_path / "src").mkdir()
    body, head = trimesh.creation.icosphere(4, 1.0), trimesh.creation.icosphere(4, .6)
    head.apply_translation([0, 0, 1.3])
    trimesh.boolean.union([body, head], engine="manifold").export(tmp_path / "inputs/body.stl")
    trimesh.creation.box([1, 1, 1]).export(tmp_path / "inputs/hat.stl")
    return tmp_path


BODY = {"file": "inputs/body.stl", "size": "z=29"}
HAT = {"file": "inputs/hat.stl", "size": "z=6", "at": [0, 0, 28]}


def sculpt(item, steps, stage="form", ok=True, meshes=None):
    steps = [{"on": "body", "why": "проба", "id": str(i), **s} for i, s in enumerate(steps)]
    (item / "src/sculpt.json").write_text(json.dumps({"meshes": meshes or {"body": BODY}, "steps": steps}), encoding="utf-8")
    out = run(SCRIPT, "run", item / "src/sculpt.json", stage, ok=ok)
    if not ok:
        return out
    listing = json.loads((item / f"out/{stage}/bodies.json").read_text(encoding="utf-8"))["bodies"]
    return out, listing, {n: trimesh.load(item / f"out/{stage}" / b["file"]) for n, b in listing.items()}


def test_size_place_and_source_untouched(item):
    before = (item / "inputs/body.stl").read_bytes()
    _, _, m = sculpt(item, [])
    assert m["body"].extents[2] == pytest.approx(29, abs=.01) and m["body"].bounds[0][2] == pytest.approx(0, abs=.01)
    assert (item / "inputs/body.stl").read_bytes() == before


def test_result_repeats_and_step_can_be_switched_off(item):
    turn = dict(do="scale", by=[1, 1, 1.3], pivot=[0, 0, 20], area={"above": {"z": 20}, "soft": 3})
    plain = sculpt(item, [])[2]["body"].volume
    sculpt(item, [turn])
    first = (item / "out/form/body.stl").read_bytes()
    changed = sculpt(item, [turn])[2]["body"].volume
    assert (item / "out/form/body.stl").read_bytes() == first and changed > plain * 1.02
    out, _, m = sculpt(item, [{**turn, "off": True}])
    assert "выключен" in out and m["body"].volume == pytest.approx(plain)


def test_local_edit_leaves_the_rest(item):
    source = sculpt(item, [])[2]["body"]
    moved = sculpt(item, [dict(do="move", by=[0, -2, 0], area={"center": [0, -8, 24], "radius": 2, "soft": 3})])[2]["body"]
    far = np.linalg.norm(source.vertices - [0, -8, 24], axis=1) > 5.01
    assert np.abs(moved.vertices - source.vertices)[far].max() < 1e-4
    assert np.abs(moved.vertices - source.vertices).max() == pytest.approx(2, abs=.05)


def test_rotate_keeps_distance_to_axis(item):
    a = sculpt(item, [])[2]["body"].vertices
    b = sculpt(item, [dict(do="rotate", axis="z", angle=40, pivot=[0, 0, 0], area={"above": {"z": 22}, "soft": 5})])[2]["body"].vertices
    assert np.hypot(*a[:, :2].T) == pytest.approx(np.hypot(*b[:, :2].T), abs=1e-3)
    top, low = a[:, 2] > 22.1, a[:, 2] < 16.9
    assert np.abs(a[low] - b[low]).max() < 1e-4 and np.abs(a[top] - b[top]).max() > 3


def test_other_shape_edits_stay_closed(item):
    area = {"center": [0, -9, 9], "radius": 3, "soft": 3}
    _, info, _ = sculpt(item, [dict(do="refine", edge=.8), dict(do="inflate", by=.5, area=area), dict(do="smooth", area=area),
                               dict(do="add", shape={"cone": [1.5, 6], "rotate": [90, 0, 0], "at": [0, -5, 24]}),
                               dict(do="subtract", shape={"box": [40, 40, 1], "at": [0, 0, 0]})])
    assert info["body"]["closed"] and info["body"]["pieces"] == 1 and info["body"]["crossings"] == 0


def test_repair_closes_hole_and_joins_shells(item):
    a, b = trimesh.creation.icosphere(3, 1), trimesh.creation.icosphere(3, 1)
    b.apply_translation([1, 0, 0])
    a.update_faces(np.arange(len(a.faces)) > 8)
    crumb = trimesh.creation.icosphere(1, .03)
    crumb.apply_translation([5, 0, 0])
    trimesh.util.concatenate([a, b, crumb]).export(item / "inputs/body.stl")
    out, info, _ = sculpt(item, [])
    assert "нужен шаг repair" in out and not info["body"]["closed"]
    _, info, m = sculpt(item, [dict(do="repair")], meshes={"body": {"file": "inputs/body.stl", "keep": True}})
    assert info["body"]["closed"] and info["body"]["pieces"] == 1
    assert m["body"].volume == pytest.approx(4 / 3 * np.pi * 2 - 4 / 3 * np.pi * 5 / 16, rel=.03)


def test_overlap_is_reported_then_merged_or_fitted(item):
    meshes = {"body": BODY, "hat": HAT}
    assert "занимают одно место" in sculpt(item, [], meshes=meshes)[0]
    out, info, _ = sculpt(item, [dict(do="fit", on="hat", to="body")], meshes=meshes)
    assert "ВНИМАНИЕ" not in out and len(info) == 2
    out, info, _ = sculpt(item, [dict(do="merge", **{"with": "hat"})], meshes=meshes)
    assert "ВНИМАНИЕ" not in out and list(info) == ["body"] and not (item / "out/form/hat.stl").exists()


def test_pin_fits_hole_with_gap(item):
    meshes = {"body": BODY, "hat": HAT}
    fit = dict(do="fit", on="hat", to="body")
    plain = sculpt(item, [fit], meshes=meshes)[2]
    pin = dict(do="pin", on="hat", to="body", at=[0, 0, 28], axis="z", radius=1.5, length=8, gap=.2)
    out, _, m = sculpt(item, [fit, pin], meshes=meshes)
    assert "ВНИМАНИЕ" not in out
    assert m["hat"].bounds[0][2] == pytest.approx(24, abs=.01) and m["body"].volume < plain["body"].volume - 25
    hole = m["body"].vertices[np.abs(m["body"].vertices[:, 2] - 23.6) < .01]
    assert np.hypot(*hole[:, :2].T).max() == pytest.approx(1.7, abs=.01)


def test_colour_split_keeps_volume(item):
    whole = sculpt(item, [])[2]["body"].volume
    out, info, m = sculpt(item, [dict(do="split", stage="detail", shape={"sphere": 5, "at": [0, -9, 9]}, into="belly", color="#FFFFFF"),
                                 dict(do="cut", stage="detail", axis="z", at=20, into="head")], stage="detail")
    assert "ВНИМАНИЕ" not in out and info["belly"]["color"] == "#FFFFFF" and set(info) == {"body", "belly", "head"}
    assert sum(x.volume for x in m.values()) == pytest.approx(whole, rel=1e-4)
    assert m["head"].bounds[0][2] == pytest.approx(20, abs=1e-3)


def test_detail_does_not_touch_form(item):
    sculpt(item, [])
    form = (item / "out/form/body.stl").read_bytes()
    sculpt(item, [dict(do="inflate", by=.3, stage="detail")], stage="detail")
    sculpt(item, [dict(do="inflate", by=.3, stage="detail")], stage="form")
    assert (item / "out/form/body.stl").read_bytes() == form


def test_size_comes_from_project(item):
    (item / "project.json").write_text(json.dumps({"meshes": {"body": {"file": "inputs/body.stl", "size": "z=50"}}}), encoding="utf-8")
    assert sculpt(item, [], meshes={"body": {}})[2]["body"].extents[2] == pytest.approx(50, abs=.01)
    assert "project.json разный" in sculpt(item, [], ok=False)


def test_own_script_step(item):
    (item / "src/own.py").write_text("def edit(mesh, step):\n    mesh.apply_translation([0, 0, step['up']])\n    return mesh\n")
    assert sculpt(item, [dict(do="script", file="src/own.py", up=5)])[2]["body"].bounds[0][2] == pytest.approx(5, abs=.01)


@pytest.mark.parametrize("step, words", [
    (dict(do="add", shape={"sphere": 1, "at": [0, 0, 60]}), "не касается"),
    (dict(do="smooth", area={"center": [90, 0, 0], "radius": 1}), "не попала"),
    (dict(do="split", shape={"sphere": 1, "at": [0, 0, 60]}, into="x"), "не пересекает"),
    (dict(do="melt"), "нет операции"),
    (dict(do="rotate", angle=5), "не хватает"),
    (dict(do="merge", **{"with": "cat"}), "Нет другого тела"),
])
def test_bad_step_is_named(item, step, words):
    assert words in sculpt(item, [step], ok=False)


def test_probe_and_view(item):
    sculpt(item, [])
    assert "наружу [0." in run(SCRIPT, "probe", item / "out/form/body.stl", "back", "-0.5,9").replace("-0.0", "0.0")
    pytest.importorskip("bpy")
    run(SCRIPT, "view", item / "out/form/bodies.json", item / "look.png", "--focus=0,0,20", "--span", "30")
    from matplotlib.image import imread
    picture = imread(item / "look.png")[..., :3]
    assert picture.std() > .02


@pytest.fixture
def node(item):
    """Штифт 6 мм с подставкой и вырез под него с зазором 0,2 мм."""
    (item / "models").mkdir()
    peg = trimesh.creation.cylinder(3, 9.5, sections=128)
    peg.apply_translation([0, 0, 4.75 + 1])
    base = trimesh.creation.box([20, 20, 3])
    base.apply_translation([0, 0, -.5])
    trimesh.boolean.union([peg, base], engine="manifold").export(item / "models/stand.stl")
    cut = trimesh.creation.cylinder(3.2, 12, sections=128)
    cut.apply_translation([0, 0, 5])
    cut.export(item / "models/cut.stl")
    return item


STAND = {"file": "models/stand.stl", "keep": True, "color": "#4B5563"}
FLAT = dict(do="subtract", shape={"box": [40, 40, 2]})


def socket(shift=0.0):
    return [FLAT, dict(do="move", stage="mix", by=[shift, 0, 0]), dict(do="subtract", stage="mix", shape={"file": "models/cut.stl"})]


def test_node_is_cut_only_in_mix(node):
    meshes = {"body": BODY, "stand": STAND}
    form = sculpt(node, socket(), stage="detail", meshes=meshes)[2]["body"]
    out, info, m = sculpt(node, socket(), stage="mix", meshes=meshes)
    assert "ВНИМАНИЕ" not in out and form.volume - m["body"].volume > 250
    hole = m["body"].vertices[np.abs(m["body"].vertices[:, 2] - 11) < .01]
    assert np.hypot(*hole[:, :2].T).max() == pytest.approx(3.2, abs=.01)
    assert m["stand"].bounds[1][2] == pytest.approx(10.5, abs=.01)


def test_gap_between_bodies_is_measured(node):
    lifted = [*socket(), dict(do="move", stage="mix", by=[0, 0, .5])]
    assert "наименьший зазор 0.20 мм" in sculpt(node, lifted, stage="mix", meshes={"body": BODY, "stand": STAND})[0]


def walls(item, least, *near):
    return run(SCRIPT, "walls", item / "out/mix/body.stl", least, *near)


def test_wall_around_node(node):
    near = ("--near", node / "models/cut.stl")
    sculpt(node, socket(), stage="mix")
    assert "Тоньше 1.6 мм ничего нет" in walls(node, 1.6, *near)
    sculpt(node, socket(5.8), stage="mix")
    out = walls(node, 1.6, *near)
    assert "мм² поверхности" in out
    assert float(out.split("Самое тонкое место ")[1].split()[0]) < 1.3


def test_wall_thickness_of_plate_and_far_cutter(node):
    trimesh.creation.box([30, 20, .7]).export(node / "out.stl")
    out = run(SCRIPT, "walls", node / "out.stl", "0.8")
    assert "Самое тонкое место 0.70 мм" in out and "Тоньше 0.5 мм ничего нет" in run(SCRIPT, "walls", node / "out.stl", "0.5")
    far = trimesh.creation.box([1, 1, 1])
    far.apply_translation([100, 0, 0])
    far.export(node / "far.stl")
    assert "Стенок не нашлось" in run(SCRIPT, "walls", node / "out.stl", "1", "--near", node / "far.stl", ok=False)


def test_section_shows_both_bodies(node):
    sculpt(node, socket(), stage="mix", meshes={"body": BODY, "stand": STAND})
    from matplotlib.image import imread
    for axis in "xyz":
        run(SCRIPT, "section", node / "out/mix/bodies.json", node / "cut.png", axis, "5" if axis == "z" else "0")
        picture = imread(node / "cut.png")[..., :3]
        for color in ("#B8B8B8", "#4B5563"):
            want = np.array([int(color[k:k + 2], 16) / 255 for k in (1, 3, 5)])
            assert (np.abs(picture - want).max(2) < .02).mean() > .01, (axis, color)
    assert "не пересекает" in run(SCRIPT, "section", node / "out/mix/bodies.json", node / "cut.png", "z", "-90", ok=False)
