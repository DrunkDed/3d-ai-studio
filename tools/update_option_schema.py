#!/usr/bin/env python3
"""Rebuild option_schema.json (setting names, types, allowed values) from Bambu Studio sources.

Run after a Bambu Studio release, then run the tests and review the diff.
"""
import json, re, subprocess, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "plugins/product-workflow/skills/print-project"
sys.path.insert(0, str(SKILL / "scripts"))
from profiles import REPO, update

tag = update()
with tempfile.TemporaryDirectory() as t:
    run = lambda *a: subprocess.run(a, cwd=t, check=True)
    run("git", "clone", "-q", "--depth", "1", "--filter=blob:none", "--no-checkout", "--branch", tag, REPO, "bs")
    src, pre = (subprocess.run(["git", "show", f"HEAD:src/libslic3r/{f}"], cwd=f"{t}/bs", check=True,
                               capture_output=True, text=True).stdout for f in ("PrintConfig.cpp", "Preset.cpp"))

def names(pattern, text):
    body = re.search(pattern + r"\s*=?\s*\{(.*?)\};", text, re.S)[1]
    body = re.sub(r"//.*", "", re.sub(r"/\*.*?\*/", "", body, flags=re.S))
    return re.findall(r'"(\w+)"', body)

enums = {m[1]: re.findall(r'\{\s*"([^"]+)"', m[2])
         for m in re.finditer(r"s_keys_map_(\w+)\s*=?\s*\{(.*?)\n\};", src, re.S)}
types = {}
for m in re.finditer(r'this->add(?:_nullable)?\("(\w+)",\s*(co\w+)\);(.*?)(?=this->add(?:_nullable)?\()', src, re.S):
    opt, e = {"type": m[2]}, re.search(r"s_keys_map_(\w+)|ConfigOptionEnum<(\w+)>::get_enum_values", m[3])
    if "Enum" in m[2] and e and enums.get(e[1] or e[2]):
        opt["values"] = enums[e[1] or e[2]]
    types.setdefault(m[1], opt)

def generated(key):
    """filament_* overrides of printer options are added in a loop in the sources."""
    if "types" in key:
        return "coEnums"
    if key.endswith("wipe_distance") or "before_wipe" in key:
        return "coFloats"
    return "coBools" if any(w in key for w in ("wipe", "when_changing", "long_retr", "enable")) else "coFloats"

out = {}
for section, opts, variants in (("process", "s_Preset_print_options", "print_options_with_variant"),
                                ("filament", "s_Preset_filament_options", "filament_options_with_variant")):
    var = set(names(variants, src))
    out[section] = {k: {**(types.get(k) or {"type": generated(k)}), **({"variant": 1} if k in var else {})}
                    for k in names(opts, pre)}
dst = SKILL / "references/option_schema.json"
old = json.loads(dst.read_text())
dst.write_text(json.dumps(out, separators=(",", ":"), sort_keys=True))
print(tag, {s: len(v) for s, v in out.items()})
for s in out:
    print(s, "добавлено:", sorted(set(out[s]) - set(old[s])), "убрано:", sorted(set(old[s]) - set(out[s])),
          "изменено:", sorted(k for k in set(out[s]) & set(old[s]) if out[s][k] != old[s][k]))
