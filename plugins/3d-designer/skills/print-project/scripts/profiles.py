#!/usr/bin/env python3
"""Official Bambu Studio system profiles: download, list, resolve inheritance.

  profiles.py update                         download the profiles of the latest release
  profiles.py printers                       printer models and nozzles
  profiles.py presets "P1S" 0.4              process and filament presets for a printer
  profiles.py show process "0.20mm Standard @BBL X1C" [key ...]
"""
import json, os, re, subprocess, sys
from pathlib import Path

REPO = "https://github.com/bambulab/BambuStudio.git"
CACHE = Path(os.environ.get("BAMBU_PROFILES", Path.home() / ".cache" / "bambu-profiles"))
META = {"type", "from", "setting_id", "instantiation", "include", "inherits", "name",
        "description", "url", "version", "is_custom_defined", "filament_id", "renamed_from"}


def _run(*args, cwd=None):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"Не удалось загрузить профили Bambu Studio: {r.stderr.strip()[-400:]}")
    return r.stdout


def update():
    tags = re.findall(r"refs/tags/(v\d+(?:\.\d+){3})$", _run("git", "ls-remote", "--tags", REPO), re.M)
    tag = max(tags, key=lambda t: [int(x) for x in t[1:].split(".")])
    dst = CACHE / tag
    if not (dst / "resources/profiles/BBL/machine").is_dir():
        CACHE.mkdir(parents=True, exist_ok=True)
        _run("git", "clone", "-q", "--depth", "1", "--filter=blob:none", "--sparse", "--branch", tag, REPO, str(dst))
        _run("git", "sparse-checkout", "set", "resources/profiles/BBL", cwd=dst)
    (CACHE / "current").write_text(tag)
    return tag


class Profiles:
    def __init__(self):
        cur = CACHE / "current"
        self.tag = cur.read_text().strip() if cur.exists() else update()
        self.root = CACHE / self.tag / "resources/profiles/BBL"
        self.raw = {}
        for kind in ("machine", "process", "filament"):
            self.raw[kind] = {}
            for f in (self.root / kind).rglob("*.json"):
                d = json.loads(f.read_text(encoding="utf-8"))
                self.raw[kind][d.get("name", f.stem)] = d

    def flat(self, kind, name, _seen=()):
        if name not in self.raw[kind]:
            raise KeyError(f"Нет профиля {kind}: {name!r}")
        if name in _seen:
            raise ValueError(f"Цикл наследования: {name}")
        d, out = self.raw[kind][name], {}
        if d.get("inherits"):
            out.update(self.flat(kind, d["inherits"], (*_seen, name)))
        inc = d.get("include", [])
        for i in [inc] if isinstance(inc, str) else inc:
            out.update({k: v for k, v in self.raw[kind].get(i, {}).items() if k not in META})
        out.update({k: v for k, v in d.items() if k not in META})
        if d.get("filament_id"):
            out["_filament_id"] = d["filament_id"]
        return out

    def usable(self, kind):
        return [n for n, d in self.raw[kind].items()
                if d.get("instantiation") == "true" and d.get("type") != "machine_model"]

    def machine_name(self, printer, nozzle):
        """'P1S', 'Bambu Lab P1S' or a full preset name -> the exact preset name."""
        names = self.usable("machine")
        want = printer.strip()
        if want in names:
            return want
        norm = lambda s: re.sub(r"bambu\s*lab|bambulab|[\s\-_]", "", s.lower())
        alias = {"x1c": "x1carbon"}
        w = alias.get(norm(want), norm(want))
        hits = [n for n in names if (m := re.match(r"(.*) ([\d.]+) nozzle$", n))
                and norm(m[1]) == w and float(m[2]) == float(nozzle)]
        if len(hits) != 1:
            raise ValueError(f"Принтер {printer!r} с соплом {nozzle} не найден. Есть: " + "; ".join(sorted(names)))
        return hits[0]

    def compatible(self, kind, machine):
        out = []
        for n in self.usable(kind):
            if machine in (self.flat(kind, n).get("compatible_printers") or []):
                out.append(n)
        return sorted(out)


def main(a):
    if not a or a[0] in ("-h", "--help"):
        return print(__doc__)
    if a[0] == "update":
        return print("Профили Bambu Studio", update())
    p = Profiles()
    if a[0] == "printers":
        print("\n".join(sorted(p.usable("machine"))))
    elif a[0] == "presets":
        m = p.machine_name(a[1], a[2] if len(a) > 2 else "0.4")
        f = p.flat("machine", m)
        print("Принтер:", m)
        print("Процесс по умолчанию:", f.get("default_print_profile"))
        print("Материал по умолчанию:", f.get("default_filament_profile"))
        for kind in ("process", "filament"):
            print(f"\n[{kind}]\n" + "\n".join(p.compatible(kind, m)))
    elif a[0] == "show":
        d = p.flat(a[1], a[2])
        print(json.dumps({k: v for k, v in d.items() if not a[3:] or k in a[3:]}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (KeyError, ValueError) as e:
        sys.exit(str(e.args[0]))
