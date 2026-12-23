import json, subprocess, sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "plugins/product-workflow/skills"
EXAMPLE = ROOT / "examples/sensor-box"


def run(script, *args, ok=True):
    r = subprocess.run([sys.executable, str(SKILLS / script), *map(str, args)], capture_output=True, text=True)
    out = r.stdout + r.stderr
    assert (r.returncode == 0) == ok, out
    return out


@pytest.fixture(scope="session")
def models(tmp_path_factory):
    d = tmp_path_factory.mktemp("models")
    (d / "model.py").write_text((EXAMPLE / "models/model.py").read_text(encoding="utf-8"), encoding="utf-8")
    subprocess.run([sys.executable, str(d / "model.py")], check=True)
    return d


@pytest.fixture
def plan(models, tmp_path):
    """Write a changed copy of the example plan and return its path."""
    def make(change=lambda d: None):
        d = json.loads((EXAMPLE / "print/plan.json").read_text(encoding="utf-8"))
        for p in d["parts"]:
            p["file"] = str(models / Path(p["file"]).name)
        change(d)
        f = tmp_path / "plan.json"
        f.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        return f
    return make
