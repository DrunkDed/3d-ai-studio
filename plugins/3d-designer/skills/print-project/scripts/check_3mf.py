#!/usr/bin/env python3
"""Check a Bambu Studio project the way Studio reads it, and draw the plates.

  check_3mf.py project.3mf [preview.png]

Works from the .3mf alone, so it also catches mistakes made by build_3mf.py.
"""
import json, math, sys, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from profiles import Profiles

NS = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"


def box(points):
    a = np.array([[float(c) for c in p.split("x")] for p in points])
    return (*a.min(0), *a.max(0)) if len(a) else None


def main(path, png=None):
    bad, ok = [], []
    def need(cond, text):
        (ok if cond else bad).append(text)
        return cond

    z = zipfile.ZipFile(path)
    names = set(z.namelist())
    for n in ("[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model",
              "Metadata/project_settings.config", "Metadata/model_settings.config"):
        if not need(n in names, f"есть {n}"):
            sys.exit("ОШИБКА: нет " + n)
    model = ET.fromstring(z.read("3D/3dmodel.model"))
    cfg = json.loads(z.read("Metadata/project_settings.config"))
    ms = ET.fromstring(z.read("Metadata/model_settings.config"))

    meta = {m.get("name"): m.text for m in model.iter(NS + "metadata")}
    need((meta.get("Application") or "").startswith("BambuStudio-"), "Studio примет настройки, а не только геометрию")
    types = {type(x).__name__ for v in cfg.values() for x in (v if isinstance(v, list) else [v])}
    need(types <= {"str"}, "все настройки записаны строками")

    # presets
    P, nf = Profiles(), len(cfg["filament_colour"])
    mach = cfg["printer_settings_id"]
    need(mach in P.usable("machine"), f"профиль принтера существует: {mach}")
    need(cfg["print_settings_id"] in P.compatible("process", mach), f"профиль печати подходит: {cfg['print_settings_id']}")
    fil = P.compatible("filament", mach)
    for f in cfg["filament_settings_id"]:
        need(f in fil, f"материал подходит: {f}")
    nv = len(cfg["filament_extruder_variant"])
    need(nv == len(cfg["filament_self_index"]) and nv >= nf, "варианты экструдера согласованы с материалами")
    need(len(cfg["filament_settings_id"]) == nf == len(cfg["filament_ids"]), "число материалов согласовано")
    need(len(cfg["different_settings_to_system"]) == nf + 2, "список изменённых настроек полный")
    if len(cfg["nozzle_diameter"]) > 1:
        need(len(cfg.get("extruder_type", [])) == len(cfg["nozzle_diameter"]), "описаны оба экструдера")
    # every value that differs from the system preset must be declared, or Studio resets it
    declared = [set(filter(None, d.split(";"))) for d in cfg["different_settings_to_system"]]
    base = P.flat("process", cfg["print_settings_id"])
    shared = set(P.flat("machine", mach)).union(*(P.flat("filament", f) for f in cfg["filament_settings_id"]))
    lost = [k for k, v in base.items() if k in cfg and k not in shared and cfg[k] != v and k not in declared[0] and k != "print_settings_id"]
    need(not lost, "изменения настроек не потеряются" + (f": {lost}" if lost else ""))

    # geometry
    meshes, comps = {}, {}
    for o in model.iter(NS + "object"):
        oid, m = o.get("id"), o.find(NS + "mesh")
        if m is not None:
            v = np.array([[float(q.get(a)) for a in "xyz"] for q in m.iter(NS + "vertex")])
            t = np.array([[int(q.get(a)) for a in ("v1", "v2", "v3")] for q in m.iter(NS + "triangle")])
            e = np.sort(np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), axis=1)
            _, c = np.unique(e, axis=0, return_counts=True)
            need((c == 2).all() and t.max() < len(v), f"сетка {oid} замкнута")
            meshes[oid] = (v, t)
        else:
            comps[oid] = [c.get("objectid") for c in o.iter(NS + "component")]
    info = {o.get("id"): {m.get("key"): m.get("value") for m in o.findall("metadata")} | {"parts": [p.get("id") for p in o.findall("part")],
               "own": [{m.get("key"): m.get("value") for m in p.findall("metadata")}.get("extruder") for p in o.findall("part")]}
            for o in ms.findall("object")}
    need(set(info) == set(comps) and all(info[i]["parts"] == comps[i] for i in comps), "части моделей и настройки связаны")
    used = {i: [int(own or o["extruder"]) for own in o["own"]] for i, o in info.items()}
    need(all(1 <= f <= nf for fs in used.values() for f in fs), "материалы деталей заданы верно")

    # plates: Studio puts an instance on a plate by its position
    plates = [{m.get("key"): m.get("value") for m in p.findall("metadata")} | {"n": len(p.findall("model_instance"))}
              for p in ms.findall("plate")]
    need([p["plater_id"] for p in plates] == [str(i + 1) for i in range(len(plates))], f"столов: {len(plates)}")
    bed = box(cfg["printable_area"])
    w, d = bed[2] - bed[0], bed[3] - bed[1]
    cols = math.ceil(math.sqrt(len(plates)))
    excl = cfg.get("bed_exclude_area") or []
    excl = [box(excl[i:i + 4]) for i in range(0, len(excl) - 3, 4)]
    on = [[] for _ in plates]
    for it in model.iter(NS + "item"):
        T = np.array([float(x) for x in it.get("transform").split()]).reshape(4, 3)
        v = np.concatenate([meshes[c][0] for c in comps[it.get("objectid")]]) @ T[:3] + T[3]
        start = np.cumsum([0] + [len(meshes[c][0]) for c in comps[it.get("objectid")]])
        t = np.concatenate([meshes[c][1] + s for c, s in zip(comps[it.get("objectid")], start)])
        paint = [cfg["filament_colour"][f - 1] for f, c in zip(used[it.get("objectid")], comps[it.get("objectid")])
                 for _ in range(len(meshes[c][1]))] if len(set(used[it.get("objectid")])) > 1 else None
        lo, hi = v.min(0), v.max(0)
        need(abs(lo[2]) < 1e-3, f"{info[it.get('objectid')]['name']}: стоит на столе")
        home = [i for i in range(len(plates)) if lo[0] >= bed[0] + i % cols * w * 1.2 and hi[0] <= bed[2] + i % cols * w * 1.2
                and lo[1] >= bed[1] - i // cols * d * 1.2 and hi[1] <= bed[3] - i // cols * d * 1.2]
        if need(len(home) == 1, f"{info[it.get('objectid')]['name']}: целиком на одном столе"):
            i = home[0]
            off = np.array([i % cols * w * 1.2, -(i // cols) * d * 1.2, 0])
            on[i].append((info[it.get("objectid")], lo - off, hi - off, v - off, t, paint))
    hmax = min([float(cfg["printable_height"])] + [float(h) for h in cfg.get("extruder_printable_height") or []])
    for i, items in enumerate(on):
        need(len(items) == plates[i]["n"] > 0, f"стол {i+1}: {len(items)} дет.")
        need(all(h[2] <= hmax for _, _, h, *_ in items), f"стол {i+1}: высота в пределах {hmax:.0f} мм")
        rs = [(l[0], l[1], h[0], h[1]) for _, l, h, *_ in items]
        cross = lambda a, b: a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]
        need(not any(cross(a, b) for x, a in enumerate(rs) for b in rs[x + 1:]), f"стол {i+1}: детали не пересекаются")
        need(not any(cross(a, b) for a in rs for b in excl), f"стол {i+1}: запретные зоны свободны")

    if png:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.collections import PolyCollection
        from matplotlib.colors import to_rgb
        from matplotlib.patches import Rectangle
        rows = math.ceil(len(plates) / cols)
        fig, axs = plt.subplots(rows, cols, figsize=(5.2 * cols, 5.4 * rows * d / w + .4), squeeze=False)
        for i, ax in enumerate(axs.flat):
            ax.axis("off")
            if i >= len(plates):
                continue
            ax.add_patch(Rectangle(bed[:2], w, d, fc="#f3f4f6", ec="#6b7280"))
            for e in excl:
                ax.add_patch(Rectangle(e[:2], e[2] - e[0], e[3] - e[1], fc="#fecaca", ec="none"))
            for o, lo, hi, v, t, paint in on[i]:
                top = np.where(np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])[:, 2] > 1e-9)[0]
                top = top[np.argsort(v[t[top]][:, :, 2].max(1))]
                up = t[top]
                q = (v[up][:, :, 2].mean(1) / max(hi[2], 1e-6))[:, None]
                c = np.array([[.36, .47, .62]]) * (1 - q) + np.array([[.70, .79, .90]]) * q
                if paint:      # multicolour part: filament colours, darker near the bed
                    c = np.array([to_rgb(paint[k]) for k in top]) * (.55 + .45 * q)
                ax.add_collection(PolyCollection(v[up][:, :, :2], facecolors=c, edgecolors=c, linewidths=.3))
                ax.add_patch(Rectangle(lo[:2], *(hi - lo)[:2], fill=False, ec="#1f2937", lw=.7))
                ax.text((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, o["name"], ha="center", va="center", fontsize=8,
                        bbox=dict(fc="white", ec="none", alpha=.8, pad=1.5))
            ax.set_xlim(bed[0] - 4, bed[2] + 4), ax.set_ylim(bed[1] - 4, bed[3] + 4), ax.set_aspect("equal")
            ax.set_title(f"Стол {i+1}: {plates[i]['plater_name']}\n{plates[i]['bed_type']}, {w:.0f}×{d:.0f} мм", fontsize=10)
        fig.tight_layout(), fig.savefig(png, dpi=130), plt.close(fig)

    print(f"Проверок пройдено: {len(ok)}, ошибок: {len(bad)}")
    for b in bad:
        print("ОШИБКА:", b)
    sys.exit(bool(bad))


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1].startswith("-"):
        sys.exit(__doc__)
    main(*sys.argv[1:3])
