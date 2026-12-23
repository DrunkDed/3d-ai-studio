"""Каталог плагинов и команда установки из README указывают на то, что есть в репозитории."""
import json
import re

from conftest import ROOT

MARKET = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))


def test_marketplace_sources_exist():
    for plugin in MARKET["plugins"]:
        manifest = ROOT / plugin["source"] / ".claude-plugin/plugin.json"
        assert manifest.is_file(), manifest
        assert json.loads(manifest.read_text(encoding="utf-8"))["name"] == plugin["name"]


def test_readme_install_command():
    commands = re.findall(r"/plugin install (\S+?)@([\w-]+)", (ROOT / "README.md").read_text(encoding="utf-8"))
    assert commands
    names = {p["name"] for p in MARKET["plugins"]}
    for plugin, market in commands:
        assert plugin in names and market == MARKET["name"]


def test_environment_named_after_plugin():
    text = (ROOT / "environment/README.md").read_text(encoding="utf-8")
    name = re.search(r"^\| Имя \| `([^`]+)` \|", text, re.M).group(1)
    assert name in {p["name"] for p in MARKET["plugins"]}
