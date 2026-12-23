#!/usr/bin/env python3
"""Build a Bambu Studio project (.3mf): models, plates, layout and all print settings.

  build_3mf.py plan.json project.3mf

No slicing is done: Bambu Studio slices the project when it is opened.
See references/plan.md for the plan format.
"""
import json, math, sys, zipfile
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

import numpy as np
import trimesh

sys.path.insert(0, str(Path(__file__).parent))
from profiles import Profiles

SCHEMA = json.loads((Path(__file__).parent.parent / "references/option_schema.json").read_text())
# Bambu Studio reads project settings only from files that carry its application tag.
# A moderate version avoids the "newer version" dialog; values come from the installed presets.
APP_VERSION = "02.02.00.85"
BED_TEMP = {"Cool Plate": "cool_plate_temp", "Engineering Plate": "eng_plate_temp",
            "High Temp Plate": "hot_plate_temp", "Textured PEI Plate": "textured_plate_temp",
            "Supertack Plate": "supertack_plate_temp"}
PLATE_GAP = 1.2          # plates are laid out in Studio with a 20 % gap
TOWER = (70.0, 70.0)     # area kept free for the prime tower on multi-filament plates


class PlanError(Exception):
    pass


def rects(points):
    pts = [tuple(map(float, p.split("x"))) for p in points]
    for i in range(0, len(pts) - 3, 4):
        q = pts[i:i + 4]
        xs, ys = [p[0] for p in q], [p[1] for p in q]
        if max(xs) > min(xs) and max(ys) > min(ys):
            yield (min(xs), min(ys), max(xs), max(ys))


def text(v):
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v)


def check_option(section, key, value):
    opt = SCHEMA[section].get(key)
    if opt is None:
        near = [k for k in SCHEMA[section] if any(w in k for w in key.split("_") if len(w) > 3)][:8]
        raise PlanError(f"Неизвестная настройка {section}: {key}. Похожие: {', '.join(near) or 'нет'}")
    vals = [text(v) for v in (value if isinstance(value, list) else [value])]
    kind = opt["type"]
    for v in vals:
        if opt.get("values") and v not in opt["values"]:
            raise PlanError(f"{key}: значение {v!r} недопустимо. Можно: {', '.join(opt['values'])}")
        try:
            if kind in ("coFloat", "coFloats", "coInt", "coInts"):
                float(v)
            elif kind in ("coPercent", "coPercents"):
                if not v.endswith("%"):
                    raise ValueError
                float(v[:-1])
            elif kind in ("coFloatOrPercent", "coFloatsOrPercents"):
                float(v.rstrip("%"))
            elif kind in ("coBool", "coBools") and v not in ("0", "1"):
                raise ValueError
        except ValueError:
            raise PlanError(f"{key}: значение {v!r} не подходит по типу ({kind[2:]}"
                            + ("; нужен знак %)" if "Percent" in kind and "Or" not in kind else ")"))
    return vals, kind.endswith("s")


def apply_overrides(base, section, overrides):
    changed = []
    for k, v in (overrides or {}).items():
        vals, is_list = check_option(section, k, v)
        old = base.get(k)
        if is_list or isinstance(old, list):
            n = len(old) if isinstance(old, list) and old else 1
            if SCHEMA[section][k].get("variant"):
                n = max(n, len(base.get("filament_extruder_variant" if section == "filament"
                                        else "print_extruder_variant") or [1]))
            new = vals if len(vals) == n else [vals[0]] * n
        else:
            new = vals[0]
        if new != old:
            base[k] = new
            changed.append(k)
    return changed


def load_mesh(path, name):
    m = trimesh.load(path, force="mesh")
    if m.is_empty:
        raise PlanError(f"{name}: пустая модель {path}")
    m.merge_vertices()
    if not m.is_watertight:
        n = np.unique(np.sort(m.edges, axis=1), axis=0, return_counts=True)[1]
        why = f"открытых рёбер {int((n == 1).sum())}" if (n == 1).any() else \
              f"{int((n > 2).sum())} рёбер, где тела касаются по линии нулевой толщины"
        raise PlanError(f"{name}: сетка с дефектом ({why}). Исправьте модель до печати")
    if m.volume < 0:
        m.invert()
    return m


def load_part(part, name, here, nf):
    """Bodies of one part [(name, mesh, filament)], turned and centred together, and their union for checks."""
    listed = part.get("bodies") or [dict(part, name=name)]
    if part.get("bodies") and part.get("file"):
        raise PlanError(f"{name}: укажите что-то одно, file или bodies")
    bodies = []
    for b in listed:
        fi = int(b.get("filament", part.get("filament", 1)))
        if not 1 <= fi <= nf:
            raise PlanError(f"{name}: нет материала номер {fi}")
        label = b.get("name") or Path(b["file"]).stem
        bodies.append((label, load_mesh(here / b["file"], f"{name}, {label}" if part.get("bodies") else name), fi))
    meshes = [m for _, m, _ in bodies]
    for a, ax in zip(part.get("rotate", [0, 0, 0]), np.eye(3)):
        if a:
            for m in meshes:
                m.apply_transform(trimesh.transformations.rotation_matrix(math.radians(a), ax))
    lo, hi = np.min([m.bounds[0] for m in meshes], axis=0), np.max([m.bounds[1] for m in meshes], axis=0)
    for m in meshes:
        m.apply_translation(-(lo + hi) / 2)
    if len(meshes) == 1:
        return bodies, meshes[0]
    for i, a in enumerate(bodies):
        for b in bodies[i + 1:]:
            x = trimesh.boolean.intersection([a[1], b[1]], engine="manifold")
            if not x.is_empty and x.volume > .01:
                raise PlanError(f"{name}: тела {a[0]} и {b[0]} занимают одно место ({x.volume:.2f} мм³)")
    whole = trimesh.boolean.union(meshes, engine="manifold")
    if len(whole.split(only_watertight=False)) > max(len(m.split(only_watertight=False)) for m in meshes):
        raise PlanError(f"{name}: тела не касаются друг друга, задайте их отдельными деталями")
    return bodies, whole


def advice(mesh):
    """Bed contact and steep overhangs in the chosen orientation."""
    n, a, z = mesh.face_normals[:, 2], mesh.area_faces, mesh.triangles[:, :, 2]
    zmin = mesh.bounds[0][2]
    on_bed = (z.max(axis=1) < zmin + 0.05) & (n < -0.99)
    steep = (n < -math.sin(math.radians(45.5))) & ~on_bed
    return float(a[on_bed].sum()), float(a[steep].sum())


def arrange(items, area, blocked, gap):
    """Bounding-box packing. items: [(id, w, d)]. Returns {id: (x, y, turned)}, leftovers."""
    x0, y0, x1, y1 = area
    placed, out, left = [], {}, []
    hit = lambda r, o, g: r[0] < o[2] + g and r[2] > o[0] - g and r[1] < o[3] + g and r[3] > o[1] - g
    eps = 1e-6
    for iid, w, d in sorted(items, key=lambda i: -(i[1] * i[2])):
        best = None
        xs = [x0] + [r[2] + gap for r in placed] + [b[2] + 1 for b in blocked if b[2] + 1 > x0]
        ys = [y0] + [r[3] + gap for r in placed] + [b[3] + 1 for b in blocked if b[3] + 1 > y0]
        for turned, (a, b) in ((False, (w, d)), (True, (d, w))):
            for y in ys:
                for x in xs:
                    r = (x, y, x + a, y + b)
                    if r[2] > x1 + eps or r[3] > y1 + eps:
                        continue
                    if any(hit(r, o, gap - eps) for o in placed) or any(hit(r, o, 0) for o in blocked):
                        continue
                    everything = placed + [r]
                    score = (max(o[2] for o in everything) - x0) * (max(o[3] for o in everything) - y0)
                    if best is None or (score, y, x) < best[0]:
                        best = ((score, y, x), r, turned)
        if best is None:
            left.append(iid)
            continue
        placed.append(best[1])
        out[iid] = (*best[1], best[2])
    if placed:  # centre the group when nothing gets in the way
        dx = (x0 + x1 - min(r[0] for r in placed) - max(r[2] for r in placed)) / 2
        dy = (y0 + y1 - min(r[1] for r in placed) - max(r[3] for r in placed)) / 2
        for sx, sy in ((dx, dy), (dx, 0), (0, dy)):
            moved = [(r[0] + sx, r[1] + sy, r[2] + sx, r[3] + sy) for r in placed]
            if not any(hit(r, b, 0) for r in moved for b in blocked):
                out = {i: (r[0] + sx, r[1] + sy, r[2] + sx, r[3] + sy, r[4]) for i, r in out.items()}
                break
    return {i: ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2, r[4]) for i, r in out.items()}, left


def build(plan_path, out_path):
    plan = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    here = Path(plan_path).resolve().parent
    P = Profiles()
    notes = []
    for k in ("printer", "filaments", "parts"):
        if not plan.get(k):
            raise PlanError(f"В плане нет поля {k}")
    ams = plan.get("ams")
    if ams is None:
        notes.append("в плане не указано, стоит ли на принтере AMS (поле ams). Спросите пользователя")
    elif not isinstance(ams, bool):
        raise PlanError("ams: укажите true или false")

    # ---- presets -------------------------------------------------------------------------
    mname = P.machine_name(plan["printer"], plan.get("nozzle", 0.4))
    machine = P.flat("machine", mname)
    model = P.raw["machine"].get(machine.get("printer_model"), {})
    proc = plan.get("process") or {}
    pname = proc.get("preset") or machine["default_print_profile"]
    ok_proc, ok_fil = P.compatible("process", mname), P.compatible("filament", mname)
    if pname not in ok_proc:
        raise PlanError(f"Профиль печати {pname!r} не подходит к {mname}. Можно: {'; '.join(ok_proc)}")
    process = P.flat("process", pname)
    diff_proc = apply_overrides(process, "process", proc.get("settings"))

    fils, diff_fil = [], []
    for f in plan["filaments"]:
        n = f["preset"]
        # syncing with the AMS replaces every filament by the stock preset and colour of its spool
        if ams and f.get("settings"):
            raise PlanError(f"{n}: с AMS настройки материала берутся из катушки, и правки пропадут при синхронизации: "
                            f"{', '.join(f['settings'])}. Уберите settings у материала")
        if ams and not f.get("color"):
            raise PlanError(f"{n}: с AMS нужен цвет катушки (color), по нему студия находит слот")
        if n not in ok_fil:
            stem = n.split(" @")[0]
            hits = [x for x in ok_fil if x.split(" @")[0].lower() == stem.lower()]
            if len(hits) != 1:
                raise PlanError(f"Материал {n!r} не подходит к {mname}. Можно: {'; '.join(ok_fil)}")
            n = hits[0]
        c = P.flat("filament", n)
        diff_fil.append(apply_overrides(c, "filament", f.get("settings")))
        c["_name"], c["_colour"] = n, f.get("color", "#808080").upper()
        fils.append(c)
    nf = len(fils)

    # ---- plates and parts ------------------------------------------------------------------
    bed_default = model.get("default_bed_type") or "Textured PEI Plate"
    asked = {p["name"]: p for p in plan.get("plates", [])}
    objects, queue = [], {}
    for idx, part in enumerate(plan["parts"]):
        name = part.get("name") or Path(part.get("file") or part["bodies"][0]["file"]).stem
        bodies, mesh = load_part(part, name, here, nf)
        fi, colours = bodies[0][2], {b[2] for b in bodies}
        obj_cfg = {}
        for k, v in (part.get("settings") or {}).items():
            vals, _ = check_option("process", k, v)
            obj_cfg[k] = ",".join(vals)
        if part.get("plate") and asked and part["plate"] not in asked:
            raise PlanError(f"{name}: стол {part['plate']!r} не описан в plates")
        objects.append(dict(name=name, mesh=mesh, bodies=bodies, filament=fi, filaments=colours, cfg=obj_cfg, n=0))
        supports = obj_cfg.get("enable_support", process.get("enable_support", "0")) == "1"
        contact, steep = advice(mesh)
        if contact < 100:
            notes.append(f"{name}: опора на стол всего {contact:.0f} мм², проверьте ориентацию или добавьте кайму")
        if steep > 20 and not supports:
            notes.append(f"{name}: нависания круче 45° ({steep:.0f} мм²) без поддержек")
        # different materials go to different plates unless the plan puts them together
        key = part.get("plate") or (f"__auto{fi}" if len(colours) == 1 else f"__part{idx}")
        queue.setdefault(key, []).extend((idx, c) for c in range(int(part.get("count", 1))))

    ax0, ay0, ax1, ay1 = next(rects(machine["printable_area"]), None) or (_ for _ in ()).throw(
        PlanError("Принтеры с непрямоугольным столом не поддерживаются"))
    bed_w, bed_d = ax1 - ax0, ay1 - ay0
    # on two-nozzle printers stay inside the area both nozzles can reach
    ux0, uy0, ux1, uy1 = ax0, ay0, ax1, ay1
    for a in machine.get("extruder_printable_area") or []:
        for r in rects(a.split(",")):
            ux0, uy0, ux1, uy1 = max(ux0, r[0]), max(uy0, r[1]), min(ux1, r[2]), min(uy1, r[3])
    hmax = min([float(machine["printable_height"])] + [float(h) for h in machine.get("extruder_printable_height") or []])
    excl = list(rects(machine.get("bed_exclude_area") or []))
    edge, gap = float(plan.get("edge", 5)), float(plan.get("spacing", 5))
    if process.get("print_sequence") == "by object" or any(
            p.get("print_sequence") == "by object" for p in asked.values()):
        gap = max(gap, float(machine.get("extruder_clearance_max_radius", machine.get("extruder_clearance_radius", 68))))
        notes.append(f"Печать по одной детали: зазор увеличен до {gap:.0f} мм; высоту деталей проверьте в Studio")

    plates = []
    order = [n for n in asked if n in queue] + [n for n in queue if n not in asked]
    for key in order:
        cfg = asked.get(key, {})
        rest, part_no = queue[key], 0
        used = set().union(*(objects[i]["filaments"] for i, _ in rest))
        blocked = list(excl)
        if len(used) > 1:
            blocked.append((ux0, uy1 - TOWER[1], ux0 + TOWER[0], uy1))
        while rest:
            part_no += 1
            dims = {it: objects[it[0]]["mesh"].extents for it in rest}
            for it, e in dims.items():
                if e[2] > hmax:
                    raise PlanError(f"{objects[it[0]]['name']}: высота {e[2]:.1f} мм больше допустимых {hmax:.0f} мм")
            pos, left = arrange([(it, dims[it][0], dims[it][1]) for it in rest],
                                (ux0 + edge, uy0 + edge, ux1 - edge, uy1 - edge), blocked, gap)
            if not pos:
                it = left[0]
                raise PlanError(f"{objects[it[0]]['name']}: {dims[it][0]:.1f}×{dims[it][1]:.1f} мм не помещается на стол "
                                f"{ux1-ux0-2*edge:.0f}×{uy1-uy0-2*edge:.0f} мм. Разделите деталь или выберите другой принтер")
            title = (fils[int(key[6:]) - 1]["_name"].split(" @")[0] if key.startswith("__auto") else
                     objects[int(key[6:])]["name"] if key.startswith("__part") else key)
            if part_no > 1:
                title += f" ({part_no})"
            bed = cfg.get("bed_type", bed_default)
            if bed not in BED_TEMP or bed in (model.get("not_support_bed_type") or "").split(";"):
                raise PlanError(f"Покрытие стола {bed!r} не поддерживается. Есть: {', '.join(BED_TEMP)}")
            for fi in set().union(*(objects[i]["filaments"] for i, _ in pos)):
                t = fils[fi - 1].get(BED_TEMP[bed])
                if t and float(t[0] if isinstance(t, list) else t) == 0:
                    raise PlanError(f"{fils[fi-1]['_name']} нельзя печатать на покрытии {bed}")
            plates.append(dict(name=title, bed=bed, seq=cfg.get("print_sequence"), pos=pos,
                               fils=sorted(set().union(*(objects[i]["filaments"] for i, _ in pos)))))
            rest = left
    if ams is False:
        for i, pl in enumerate(plates, 1):
            if len(pl["fils"]) > len(machine["nozzle_diameter"]):
                notes.append(f"Стол {i} «{pl['name']}»: материалов {len(pl['fils'])}, а AMS нет, катушки придётся менять вручную")
    if len(plates) > 36:
        raise PlanError(f"Нужно {len(plates)} столов, а в проекте может быть не больше 36")

    # ---- project settings --------------------------------------------------------------------
    clean = lambda d: {k: v for k, v in d.items() if not k.startswith("_") and v not in (None, [])}
    conf = {**clean(process), **clean(machine)}
    conf.pop("compatible_printers", None)
    counts = [len(f.get("filament_extruder_variant") or ["Direct Drive Standard"]) for f in fils]
    for k in sorted(set().union(*(clean(f) for f in fils)) - {"compatible_printers", "compatible_prints"}):
        vals = [f.get(k) for f in fils]
        if nf == 1:
            conf[k] = vals[0]
            continue
        touched = any(k in d for d in diff_fil)
        if any(v in (None, []) for v in vals) or not all(isinstance(v, list) for v in vals):
            if all(v == vals[0] for v in vals) and not isinstance(vals[0], list):
                conf[k] = vals[0]
            elif touched:
                raise PlanError(f"{k}: при нескольких материалах задайте эту настройку для каждого")
            continue
        variant = SCHEMA["filament"].get(k, {}).get("variant") or k == "filament_extruder_variant"
        joined = []
        for v, n in zip(vals, counts):
            joined += (v + [v[-1]] * n)[:n] if variant else v[:1]
        if variant or all(len(v) == 1 for v in vals):
            conf[k] = joined
    if "filament_extruder_variant" not in conf:
        conf["filament_extruder_variant"] = ["Direct Drive Standard"] * sum(counts)
    cols = math.ceil(math.sqrt(len(plates)))
    base_bed = plates[0]["bed"]
    conf.update({
        "name": "project_settings", "from": "project", "version": APP_VERSION, "inherits": "",
        "printer_settings_id": mname, "print_settings_id": pname,
        "filament_settings_id": [f["_name"] for f in fils],
        "filament_ids": [f.get("_filament_id", "") for f in fils],
        "filament_colour": [f["_colour"] for f in fils],
        "filament_self_index": [str(i + 1) for i, n in enumerate(counts) for _ in range(n)],
        "filament_map": ["1"] * nf, "filament_map_mode": "Auto For Flush",
        "nozzle_volume_type": machine.get("default_nozzle_volume_type") or ["Standard"],
        "inherits_group": [""] * (nf + 2),
        "different_settings_to_system": [";".join(diff_proc)] + [";".join(d) for d in diff_fil] + [""],
        "print_compatible_printers": process.get("compatible_printers", []),
        "curr_bed_type": base_bed,
        "wipe_tower_x": [text(ux0 + 15.0)] * len(plates),
        "wipe_tower_y": [text(uy1 - TOWER[1] + 10)] * len(plates),
    })

    # ---- geometry and plates ------------------------------------------------------------------
    title = plan.get("title") or Path(out_path).stem
    build_items, plate_xml, summary, ident = [], [], [], 100
    number = 0
    for o in objects:        # meshes first, then the object that joins them
        o["ids"] = [number + i + 1 for i in range(len(o["bodies"]))]
        o["id"] = number = number + len(o["bodies"]) + 1
    for pi, pl in enumerate(plates):
        ox, oy = (pi % cols) * bed_w * PLATE_GAP, -(pi // cols) * bed_d * PLATE_GAP
        inst = []
        for (oi, _), (x, y, turned) in sorted(pl["pos"].items()):
            o = objects[oi]
            rot = "0 1 0 -1 0 0" if turned else "1 0 0 0 1 0"
            build_items.append(f'  <item objectid="{o["id"]}" transform="{rot} 0 0 1 {x+ox:.6f} {y+oy:.6f} '
                               f'{o["mesh"].extents[2]/2:.6f}"/>')
            ident += 1
            inst.append(f'    <model_instance>\n      <metadata key="object_id" value="{o["id"]}"/>\n'
                        f'      <metadata key="instance_id" value="{o["n"]}"/>\n'
                        f'      <metadata key="identify_id" value="{ident}"/>\n    </model_instance>')
            o["n"] += 1
        seq = f'    <metadata key="print_sequence" value={quoteattr(pl["seq"])}/>\n' if pl["seq"] else ""
        plate_xml.append(f'  <plate>\n    <metadata key="plater_id" value="{pi+1}"/>\n'
                         f'    <metadata key="plater_name" value={quoteattr(pl["name"])}/>\n'
                         f'    <metadata key="locked" value="false"/>\n'
                         f'    <metadata key="bed_type" value={quoteattr(pl["bed"])}/>\n{seq}'
                         + "\n".join(inst) + "\n  </plate>")
        summary.append(dict(plate=pi + 1, name=pl["name"], bed_type=pl["bed"], filaments=pl["fils"], origin=[ox, oy],
                            parts=[dict(name=objects[i]["name"], x=round(x, 2), y=round(y, 2), turned=t,
                                        w=round(float(objects[i]["mesh"].extents[1 if t else 0]), 2),
                                        d=round(float(objects[i]["mesh"].extents[0 if t else 1]), 2),
                                        h=round(float(objects[i]["mesh"].extents[2]), 2))
                                   for (i, _), (x, y, t) in sorted(pl["pos"].items())]))
    res, cfg_xml = [], []
    for o in objects:
        parts_xml = []
        for mid, (label, m, fi) in zip(o["ids"], o["bodies"]):
            v = "\n".join(f'     <vertex x="{a:.6f}" y="{b:.6f}" z="{c:.6f}"/>' for a, b, c in m.vertices)
            t = "\n".join(f'     <triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in m.faces)
            res.append(f'  <object id="{mid}" type="model">\n   <mesh>\n    <vertices>\n{v}\n    </vertices>\n'
                       f'    <triangles>\n{t}\n    </triangles>\n   </mesh>\n  </object>')
            own = f'      <metadata key="extruder" value="{fi}"/>\n' if len(o["bodies"]) > 1 else ""
            parts_xml.append(f'    <part id="{mid}" subtype="normal_part">\n'
                             f'      <metadata key="name" value={quoteattr(label)}/>\n{own}'
                             f'      <metadata key="matrix" value="1 0 0 0 0 1 0 0 0 0 1 0 0 0 0 1"/>\n'
                             f'      <mesh_stat face_count="{len(m.faces)}" edges_fixed="0" degenerate_facets="0" '
                             f'facets_removed="0" facets_reversed="0" backwards_edges="0"/>\n    </part>')
        links = "\n".join(f'    <component objectid="{i}"/>' for i in o["ids"])
        res.append(f'  <object id="{o["id"]}" type="model" name={quoteattr(o["name"])}>\n   <components>\n{links}\n'
                   f'   </components>\n  </object>')
        extra = "".join(f'    <metadata key="{k}" value={quoteattr(x)}/>\n' for k, x in o["cfg"].items())
        cfg_xml.append(f'  <object id="{o["id"]}">\n    <metadata key="name" value={quoteattr(o["name"])}/>\n'
                       f'    <metadata key="extruder" value="{o["filament"]}"/>\n{extra}'
                       + "\n".join(parts_xml) + "\n  </object>")
    today = date.today().isoformat()
    head = '<?xml version="1.0" encoding="UTF-8"?>\n'
    files = {
        "[Content_Types].xml": head + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
            '<Default Extension="config" ContentType="text/plain"/></Types>',
        "_rels/.rels": head + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Target="/3D/3dmodel.model" Id="rel-1" '
            'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>',
        "3D/3dmodel.model": head + '<model unit="millimeter" xml:lang="en-US" '
            'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02" '
            'xmlns:BambuStudio="http://schemas.bambulab.com/package/2021">\n'
            f' <metadata name="Application">BambuStudio-{APP_VERSION}</metadata>\n'
            ' <metadata name="BambuStudio:3mfVersion">1</metadata>\n'
            f' <metadata name="Title">{escape(title)}</metadata>\n'
            f' <metadata name="Description">{escape("Подготовлено плагином 3d-designer")}</metadata>\n'
            f' <metadata name="CreationDate">{today}</metadata>\n'
            f' <metadata name="ModificationDate">{today}</metadata>\n'
            ' <resources>\n' + "\n".join(res) + "\n </resources>\n <build>\n" + "\n".join(build_items) + "\n </build>\n</model>\n",
        "Metadata/project_settings.config": json.dumps(conf, ensure_ascii=False, indent=4, sort_keys=True),
        "Metadata/model_settings.config": head + "<config>\n" + "\n".join(cfg_xml + plate_xml) + "\n</config>\n",
    }
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in files.items():
            z.writestr(n, d)
    report = dict(printer=mname, ams=ams, process=pname, process_changes={k: process[k] for k in diff_proc},
                  filaments=[dict(preset=f["_name"], color=f["_colour"], changes={k: f[k] for k in d})
                             for f, d in zip(fils, diff_fil)],
                  bed=[ax0, ay0, ax1, ay1], excluded=excl, plates=summary, notes=notes, profiles=P.tag)
    Path(out_path).with_suffix(".layout.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    try:
        r = build(sys.argv[1], sys.argv[2])
    except (PlanError, KeyError, ValueError) as e:
        sys.exit("ОШИБКА: " + str(e.args[0]))
    print(f"Готово: {sys.argv[2]}\n{r['printer']} | {r['process']} | изменено: {r['process_changes'] or 'ничего'}")
    for p in r["plates"]:
        print(f"Стол {p['plate']} «{p['name']}», {p['bed_type']}: " + ", ".join(x["name"] for x in p["parts"]))
    for n in r["notes"]:
        print("ВНИМАНИЕ:", n)
