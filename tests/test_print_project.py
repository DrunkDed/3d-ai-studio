import json, zipfile

import pytest
from conftest import run

BUILD, CHECK = "print-project/scripts/build_3mf.py", "print-project/scripts/check_3mf.py"


def config(path):
    return json.loads(zipfile.ZipFile(path).read("Metadata/project_settings.config"))


def set_filaments(d, *names):
    d["process"].pop("preset", None)
    d["filaments"] = [{"preset": n} for n in names]


def same_plate(d):
    set_filaments(d, "Bambu PLA Basic", "Bambu PETG HF")
    d["plates"] = [{"name": "A"}]
    for p in d["parts"]:
        p["plate"] = "A"


def h2d(d):
    same_plate(d)
    d["printer"] = "H2D"


def a1_mini(d):
    set_filaments(d, "Bambu PLA Basic", "Bambu PLA Matte")
    d["printer"] = "Bambu Lab A1 mini"


def x1c_06(d):
    set_filaments(d, "Bambu PLA Basic", "Generic PETG")
    d.update(printer="X1C", nozzle=0.6)


def many(d):
    for p in d["parts"]:
        p["count"] = 7


@pytest.mark.parametrize("change", [lambda d: None, same_plate, h2d, a1_mini, x1c_06, many])
def test_valid_projects(plan, tmp_path, change):
    out = tmp_path / "p.3mf"
    run(BUILD, plan(change), out)
    run(CHECK, out, tmp_path / "plates.png")


def test_core_3mf_is_strict(plan, tmp_path):
    lib3mf = pytest.importorskip("lib3mf")
    out = tmp_path / "p.3mf"
    run(BUILD, plan(), out)
    reader = lib3mf.Wrapper().CreateModel().QueryReader("3mf")
    reader.SetStrictModeActive(True)
    reader.ReadFromFile(str(out))
    assert reader.GetWarningCount() == 0


def test_changed_settings_are_declared(plan, tmp_path):
    """Studio resets every value that is not listed in different_settings_to_system."""
    def change(d):
        d["process"]["settings"] = {"outer_wall_speed": 150, "wall_loops": 5}
        d["filaments"][1]["settings"] = {"nozzle_temperature": 215}
    out = tmp_path / "p.3mf"
    run(BUILD, plan(change), out)
    c = config(out)
    process, fil1, fil2, printer = c["different_settings_to_system"]
    assert set(process.split(";")) == {"outer_wall_speed", "wall_loops"}
    assert (fil1, fil2, printer) == ("", "nozzle_temperature", "")
    assert c["outer_wall_speed"] == ["150", "150"]      # one value per extruder variant
    assert c["nozzle_temperature"][2:] == ["215", "215"]


def unknown_key(d): d["process"]["settings"] = {"infil_density": "20%"}
def bad_value(d): d["process"]["settings"] = {"sparse_infill_pattern": "giroid"}
def no_percent(d): d["process"]["settings"] = {"sparse_infill_density": 20}
def bad_filament(d): d["filaments"][0]["preset"] = "Nope"
def bad_printer(d): d["printer"] = "Nope"
def too_big(d): d["edge"] = 100
def wrong_bed(d):
    d["plates"][0]["bed_type"] = "Cool Plate"           # PETG HF


@pytest.mark.parametrize("change", [unknown_key, bad_value, no_percent, bad_filament, bad_printer, too_big, wrong_bed])
def test_bad_plans_are_refused(plan, tmp_path, change):
    out = tmp_path / "p.3mf"
    assert "ОШИБКА" in run(BUILD, plan(change), out, ok=False)
    assert not out.exists()


def test_parts_stay_inside_the_edge_margin(plan, tmp_path):
    """The free spot next to an excluded corner may lie outside the margin."""
    out = tmp_path / "p.3mf"
    run(BUILD, plan(lambda d: d.update(edge=40)), out)
    lay = json.loads(out.with_suffix(".layout.json").read_text(encoding="utf-8"))
    for p in (p for plate in lay["plates"] for p in plate["parts"]):
        assert p["x"] - p["w"] / 2 >= 40 - 0.01 and p["y"] - p["d"] / 2 >= 40 - 0.01


def test_schema_has_enum_values():
    from conftest import SKILLS
    schema = json.loads((SKILLS / "print-project/references/option_schema.json").read_text())
    enums = [k for s in schema.values() for k, o in s.items() if "Enum" in o["type"] and k != "filament_z_hop_types"]
    assert len(enums) > 30 and all(schema[s][k].get("values") for s in schema for k in enums if k in schema[s])
