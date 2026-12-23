"""Скрипт среды ставит всё, что проверяет check_env.py."""
import sys

from conftest import ROOT, SKILLS, run

sys.path.insert(0, str(SKILLS / "start/scripts"))
from check_env import CHECKS, missing  # noqa: E402

PACKAGES = {"skimage": "scikit-image", "ccx": "calculix-ccx"}
SETUP = (ROOT / "environment/setup.sh").read_text(encoding="utf-8")
GUIDE = (ROOT / "environment/README.md").read_text(encoding="utf-8")


def test_setup_installs_everything_checked():
    for _, _, _, modules, programs in CHECKS.values():
        for name in [*modules, *programs]:
            package = PACKAGES.get(name, name)
            assert package in SETUP, package
            assert f"`{package}`" in GUIDE, package


def test_setup_fits_environment_form():
    lines = SETUP.splitlines()
    assert len(lines) <= 100 and max(len(x.encode()) for x in lines) <= 200 and "\r" not in SETUP


def test_missing_tool_is_named():
    assert missing(["json", "net_takogo_modulya"], ["net-takoy-programmy"]) == ["net_takogo_modulya", "net-takoy-programmy"]


def test_quick_check_runs():
    assert "Деталь и чертёж: установлено" in run("start/scripts/check_env.py", "--quick")
