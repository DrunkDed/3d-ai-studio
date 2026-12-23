#!/usr/bin/env python3
"""Правка и сборка художественных STL по списку шагов. Исходные файлы не меняются.

  sculpt.py inspect inputs/cat.stl                 размер, замкнутость, части, дефекты
  sculpt.py probe out/form/cat.stl front 0,21.5    точка поверхности, если смотреть спереди на x=0, z=21,5
  sculpt.py run src/sculpt.json form               выполнить шаги этапа form, записать out/form/
  sculpt.py run src/sculpt.json detail             шаги form и detail, записать out/detail/
  sculpt.py view out/form/bodies.json look.png     четыре вида; несколько файлов дают несколько рядов

Формат списка шагов и все операции: references/steps.md. Миллиметры, градусы, вверх ось Z, перёд смотрит на -Y.
"""
import argparse, importlib.util, json, math, sys
from pathlib import Path

import numpy as np
import trimesh

AX = "xyz"
STAGES = ("form", "detail")
SIDES = {"front": (1, 1), "back": (1, -1), "left": (0, 1), "right": (0, -1), "top": (2, -1), "bottom": (2, 1)}
VIEWS = [("спереди", 0, 0), ("три четверти", 40, 20), ("сбоку", 90, 0), ("сзади", 180, 0)]


class Problem(Exception):
    pass


# ---------- Чтение и проверка сеток ----------

def read(path):
    if not Path(path).exists():
        raise Problem(f"Нет файла {path}")
    m = trimesh.load(path, force="mesh")
    if m.is_empty:
        raise Problem(f"{path}: пустая модель")
    m.merge_vertices()
    m.update_faces(m.nondegenerate_faces())
    m.remove_unreferenced_vertices()
    if m.is_watertight and m.volume < 0:
        m.invert()
    return trimesh.Trimesh(m.vertices, m.faces, process=False)


def pieces(m):
    return m.split(only_watertight=False)


def lab(m):
    import pymeshlab
    ms = pymeshlab.MeshSet()
    ms.add_mesh(pymeshlab.Mesh(m.vertices, m.faces))
    return ms


def unlab(ms):
    q = ms.current_mesh()
    return trimesh.Trimesh(q.vertex_matrix(), q.face_matrix())


def crossings(m):
    ms = lab(m)
    ms.compute_selection_by_self_intersections_per_face()
    return ms.current_mesh().selected_face_number()


def state(m):
    return dict(closed=bool(m.is_watertight), pieces=len(pieces(m)), crossings=crossings(m),
                size=[round(float(v), 2) for v in m.extents], volume=round(float(m.volume), 1), faces=len(m.faces))


def solid(m, what):
    if not m.is_watertight:
        raise Problem(f"{what}: сетка не замкнута, сначала шаг repair")
    return m


def boolean(kind, meshes, what):
    meshes = [solid(m, what) for m in meshes]
    r = getattr(trimesh.boolean, kind)(meshes, engine="manifold")
    if r.is_empty or not len(r.faces):
        return None
    return trimesh.Trimesh(r.vertices, r.faces)


# ---------- Область действия и формы ----------

def smooth01(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


def weights(m, area):
    """Доля правки в каждой вершине: 1 внутри области, плавно до 0 на расстоянии soft от неё."""
    v = m.vertices
    if area is None:
        return np.ones(len(v))
    parts = []
    for one in area if isinstance(area, list) else [area]:
        soft = float(one.get("soft", 0))
        if "center" in one:
            r = np.broadcast_to(np.array(one["radius"], float), 3)
            d = v - np.array(one["center"], float)
            far = np.linalg.norm(d / r, axis=1)
            out = np.linalg.norm(d, axis=1) * (1 - 1 / np.maximum(far, 1))     # расстояние за пределы области
        else:
            sides = [(AX.index(a), s, x) for s, key in ((1, "above"), (-1, "below")) for a, x in one.get(key, {}).items()]
            if not sides:
                raise Problem("Область задаётся через center и radius либо above или below")
            out = np.max([s * (x - v[:, i]) for i, s, x in sides], axis=0)
        parts.append(smooth01(1 - out / soft) if soft else (out <= 0).astype(float))
    w = np.max(parts, axis=0)
    if not (w > 0).any():
        raise Problem("В область не попала ни одна точка модели, проверь координаты")
    return w


def turn(angles):
    """Повороты вокруг X, Y, Z по очереди."""
    r = np.eye(4)
    for a, ax in zip(angles, np.eye(3)):
        r = trimesh.transformations.rotation_matrix(math.radians(a), ax) @ r
    return r


def shape(spec, base):
    kinds = [k for k in ("sphere", "ellipsoid", "box", "cylinder", "cone", "file") if k in spec]
    if len(kinds) != 1:
        raise Problem("Форма: ровно одно из sphere, ellipsoid, box, cylinder, cone, file")
    kind, v = kinds[0], spec[kinds[0]]
    if kind == "file":
        m = read(base / v)
    elif kind == "box":
        m = trimesh.creation.box(v)
    elif kind == "cylinder":
        m = trimesh.creation.cylinder(v[0], v[1], sections=96)
    elif kind == "cone":        # основание внизу, начало координат в его центре
        m = trimesh.creation.cone(v[0], v[1], sections=96)
    else:
        m = trimesh.creation.icosphere(5, 1)
        m.apply_scale(v)
    m.apply_transform(turn(spec.get("rotate", [0, 0, 0])))
    m.apply_translation(spec.get("at", [0, 0, 0]))
    return m


# ---------- Операции ----------

def deform(m, s, change):
    """change(точки) -> новые точки; правка плавно затухает у края области."""
    w = weights(m, s.get("area"))
    if s["do"] == "rotate":
        new = change(m.vertices, w)
    else:
        new = m.vertices + (change(m.vertices, w) - m.vertices) * w[:, None]
    return trimesh.Trimesh(new, m.faces, process=False)


def do_move(b, s, base):
    return deform(b, s, lambda v, w: v + np.array(s["by"], float))


def do_scale(b, s, base):
    p = np.array(s["pivot"], float)
    return deform(b, s, lambda v, w: p + (v - p) * np.array(s["by"], float))


def do_rotate(b, s, base):
    """Угол плавно растёт от края области: шея скручивается, а не рвётся."""
    p, k = np.array(s["pivot"], float), np.eye(3)[AX.index(s["axis"])]

    def spin(v, w):
        a, d = np.radians(s["angle"]) * w[:, None], v - p
        return p + d * np.cos(a) + np.cross(k, d) * np.sin(a) + k * (d @ k)[:, None] * (1 - np.cos(a))
    return deform(b, s, spin)


def do_inflate(b, s, base):
    return deform(b, s, lambda v, w: v + b.vertex_normals * float(s["by"]))


def do_smooth(b, s, base):
    from trimesh.smoothing import laplacian_calculation
    w, near = .6 * weights(b, s.get("area"))[:, None], laplacian_calculation(b)
    v = np.array(b.vertices)
    for _ in range(int(s.get("times", 20))):
        v += w * (near @ v - v)
    return trimesh.Trimesh(v, b.faces, process=False)


def do_refine(b, s, base):
    """Делит длинные рёбра, форму не меняет: нужен перед плавной правкой крупной сетки."""
    import pymeshlab
    ms = lab(b)
    ms.meshing_surface_subdivision_midpoint(iterations=8, threshold=pymeshlab.PureValue(float(s["edge"])))
    return unlab(ms)


def do_repair(b, s, base):
    """Чинит дыры и лишние грани, сливает вложенные и пересекающиеся куски, убирает мусор."""
    # Разделение вершин до закрытия дыр портит касающиеся дыры, но иногда без него дыру не найти.
    for split_first in (False, True):
        ms = lab(b)
        ms.meshing_remove_duplicate_faces()
        ms.meshing_repair_non_manifold_edges()
        if split_first:
            ms.meshing_repair_non_manifold_vertices()
        ms.meshing_close_holes(maxholesize=int(s.get("hole", 300)))
        m = unlab(ms)
        if m.is_watertight:
            break
    trimesh.repair.fix_normals(m, multibody=True)
    if not m.is_watertight:
        raise Problem("Дефекты не устранены: дыры слишком велики или сетка порвана. Попроси пользователя другой STL")
    parts = pieces(m)
    limit = float(s.get("drop", 0.1)) / 100 * max(abs(p.volume) for p in parts)
    parts = [p for p in parts if abs(p.volume) > limit]
    for p in parts:
        if p.volume < 0:
            p.invert()
    return parts[0] if len(parts) == 1 else boolean("union", parts, "repair")


def do_script(b, s, base):
    """Своя правка: функция edit(mesh, step) в файле изделия возвращает новую сетку."""
    spec = importlib.util.spec_from_file_location("sculpt_step", base / s["file"])
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.edit(b.copy(), s)


SINGLE = dict(move=do_move, scale=do_scale, rotate=do_rotate, inflate=do_inflate, smooth=do_smooth,
              refine=do_refine, repair=do_repair, script=do_script)
NEEDS = dict(move=["by"], scale=["by", "pivot"], rotate=["axis", "angle", "pivot"], inflate=["by"], smooth=[], refine=["edge"],
             repair=[], script=["file"], add=["shape"], subtract=["shape"], split=["shape", "into"],
             cut=["axis", "at", "into"], merge=["with"], fit=["to"], pin=["to", "at", "axis", "radius", "length"])


def pairwise(bodies, s, base):
    """Операции, которые касаются нескольких тел."""
    name, do = s["on"], s["do"]
    b = bodies[name]["mesh"]

    def other(key):
        if s[key] not in bodies or s[key] == name:
            raise Problem(f"Нет другого тела «{s[key]}». Есть: {', '.join(bodies)}")
        return bodies[s[key]]

    def fresh(mesh):
        if s["into"] in bodies:
            raise Problem(f"Тело «{s['into']}» уже есть")
        if mesh is None:
            raise Problem("Новое тело пустое: форма не пересекает модель")
        bodies[s["into"]] = dict(mesh=mesh, color=s.get("color", bodies[name]["color"]))

    if do == "add":
        r = boolean("union", [b, shape(s["shape"], base)], name)
        if len(pieces(r)) > len(pieces(b)):
            raise Problem("Добавленная форма не касается модели, она повиснет в воздухе")
    elif do == "subtract":
        r = boolean("difference", [b, shape(s["shape"], base)], name)
    elif do == "split":          # часть внутри формы становится отдельным телом: другой цвет или деталь
        tool = shape(s["shape"], base)
        fresh(boolean("intersection", [b, tool], name))
        r = boolean("difference", [b, tool], name)
    elif do == "cut":            # плоскость поперёк оси, верхняя сторона уходит в новое тело
        i, big = AX.index(s["axis"]), 4 * float(np.max(b.extents)) + 10
        mid = b.bounds.mean(0)
        mid[i] = float(s["at"]) + big / 2
        tool = trimesh.creation.box([big] * 3)
        tool.apply_translation(mid)
        fresh(boolean("intersection", [b, tool], name))
        r = boolean("difference", [b, tool], name)
    elif do == "merge":
        o = other("with")["mesh"]
        r = boolean("union", [b, o], name)
        if len(pieces(r)) >= len(pieces(b)) + len(pieces(o)):
            raise Problem(f"«{name}» и «{s['with']}» не касаются. Сначала сдвинь одно к другому")
        del bodies[s["with"]]
    elif do == "fit":            # вычесть соседа, чтобы тела не занимали одно место
        o = other("to")["mesh"].copy()
        if s.get("gap"):
            o = trimesh.Trimesh(o.vertices + o.vertex_normals * float(s["gap"]), o.faces, process=False)
        r = boolean("difference", [b, o], name)
    else:                        # pin: штифт на теле on, гнездо в теле to
        o, i = other("to"), AX.index(s["axis"])

        def rod(radius, length):
            c = trimesh.creation.cylinder(radius, length, sections=64)
            if i < 2:
                c.apply_transform(turn([0, 90, 0] if i == 0 else [90, 0, 0]))
            c.apply_translation(s["at"])
            return c
        gap, r0, n = float(s.get("gap", .15)), float(s["radius"]), float(s["length"])
        r = boolean("union", [b, rod(r0, n)], name)
        if len(pieces(r)) > len(pieces(b)):
            raise Problem(f"Штифт не касается «{name}»")
        hole = boolean("difference", [o["mesh"], rod(r0 + gap, n + 4 * gap)], s["to"])
        if hole is None or abs(hole.volume - o["mesh"].volume) < 1e-3:
            raise Problem(f"Штифт не входит в «{s['to']}»")
        o["mesh"] = hole
    if r is None:
        raise Problem(f"От «{name}» ничего не осталось")
    bodies[name]["mesh"] = r


# ---------- Выполнение ----------

def recipe(path):
    path = Path(path).resolve()
    if not path.exists():
        raise Problem(f"Нет файла {path}")
    r, base = json.loads(path.read_text(encoding="utf-8")), path.parent.parent
    project = base / "project.json"
    known = json.loads(project.read_text(encoding="utf-8")).get("meshes", {}) if project.exists() else {}
    for name, m in r.get("meshes", {}).items():
        for key in ("file", "size"):
            if known.get(name, {}).get(key):
                if key in m and m[key] != known[name][key]:
                    raise Problem(f"«{name}»: {key} в шагах и в project.json разный. Оставь только в project.json")
                m.setdefault(key, known[name][key])
        if not m.get("file") or not (m.get("size") or m.get("keep")):
            raise Problem(f"«{name}»: нужны file и size (например z=34). В STL единиц нет, размер скажет пользователь")
    if not r.get("meshes"):
        raise Problem("В списке шагов нет meshes")
    ids = [s.get("id") for s in r.get("steps", [])]
    if None in ids or len(set(ids)) != len(ids):
        raise Problem("У каждого шага должен быть свой id")
    for s in r.get("steps", []):
        if s.get("do") not in NEEDS:
            raise Problem(f"Шаг {s['id']}: нет операции «{s.get('do')}». Есть: {', '.join(NEEDS)}")
        lack = [k for k in ("on", "why", *NEEDS[s["do"]]) if k not in s]
        if lack:
            raise Problem(f"Шаг {s['id']}: не хватает {', '.join(lack)}")
        if s.get("stage", "form") not in STAGES:
            raise Problem(f"Шаг {s['id']}: stage это form или detail")
    order = [STAGES.index(s.get("stage", "form")) for s in r.get("steps", [])]
    if order != sorted(order):
        raise Problem("Шаги form должны идти раньше шагов detail")
    return r, base


def place(m, spec):
    m.apply_transform(turn(spec.get("rotate", [0, 0, 0])))
    if spec.get("size"):
        axis, value = spec["size"].split("=")
        m.apply_scale(float(value.replace(",", ".")) / m.extents[AX.index(axis)])
    if spec.get("keep"):
        return m
    lo, hi = m.bounds
    m.apply_translation(np.array(spec.get("at", [0, 0, 0]), float) - [(lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]])
    return m


def run(path, stage):
    r, base = recipe(path)
    bodies = {n: dict(mesh=place(read(base / m["file"]), m), color=m.get("color", "#B8B8B8")) for n, m in r["meshes"].items()}
    before = {n: state(b["mesh"]) for n, b in bodies.items()}
    log, warn = [], []
    for s in r.get("steps", []):
        if STAGES.index(s.get("stage", "form")) > STAGES.index(stage):
            break
        if s.get("off"):
            log.append(f"{s['id']}: выключен")
            continue
        if s["on"] not in bodies:
            raise Problem(f"Шаг {s['id']}: нет тела «{s['on']}». Есть: {', '.join(bodies)}")
        try:
            if s["do"] in SINGLE:
                m = SINGLE[s["do"]](bodies[s["on"]]["mesh"], s, base)
                if m is None or not np.isfinite(m.vertices).all():
                    raise Problem("правка испортила сетку")
                bodies[s["on"]]["mesh"] = m
            else:
                pairwise(bodies, s, base)
        except Problem as e:
            raise Problem(f"Шаг {s['id']}: {e}") from None
        after = {n: state(b["mesh"]) for n, b in bodies.items()}
        for n, a in after.items():
            old = before.get(n, a)
            if old["closed"] and not a["closed"]:
                raise Problem(f"Шаг {s['id']}: сетка «{n}» перестала быть замкнутой")
            if a["crossings"] > old["crossings"] and n in before:
                warn.append(f"{s['id']}: «{n}» теперь пересекает сама себя ({a['crossings']} граней). Посмотри место или ослабь правку")
            if a["pieces"] > old["pieces"]:
                warn.append(f"{s['id']}: «{n}» распалась на куски: {a['pieces']}")
        a = after[s["on"]]
        log.append(f"{s['id']}: {s['do']} «{s['on']}», размер {'×'.join(f'{v:g}' for v in a['size'])}, объём {a['volume']:g}")
        before = after
    names = list(bodies)
    for n in names:
        if not before[n]["closed"]:
            warn.append(f"«{n}» не замкнута, для печати нужен шаг repair")
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if before[a]["closed"] and before[b]["closed"]:
                x = boolean("intersection", [bodies[a]["mesh"], bodies[b]["mesh"]], a)
                if x is not None and x.volume > .01:
                    warn.append(f"«{a}» и «{b}» занимают одно место ({x.volume:.2f} мм³): нужен шаг merge или fit")
    out = base / "out" / stage
    out.mkdir(parents=True, exist_ok=True)
    listing = out / "bodies.json"
    if listing.exists():         # тела прошлого запуска, которых больше нет
        for n in json.loads(listing.read_text(encoding="utf-8"))["bodies"]:
            if n not in bodies:
                (out / f"{n}.stl").unlink(missing_ok=True)
    for n, b in bodies.items():
        b["mesh"].export(out / f"{n}.stl")
    listing.write_text(json.dumps({"stage": stage, "bodies": {
        n: dict(file=f"{n}.stl", color=b["color"], **before[n]) for n, b in bodies.items()}}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8")
    return log, warn, out


# ---------- Осмотр ----------

def inspect(path):
    m = read(path)
    st = state(m)
    print(f"{Path(path).name}: {'×'.join(f'{v:g}' for v in st['size'])} единиц файла, треугольников {st['faces']}")
    print("Сетка замкнута" if st["closed"] else "Сетка не замкнута: нужен шаг repair")
    print(f"Кусков: {st['pieces']}" + (". Если они пересекаются или вложены, нужен repair" if st["pieces"] > 1 else ""))
    if st["crossings"]:
        print(f"Граней с самопересечением: {st['crossings']}")
    edge = float(np.median(m.edges_unique_length)) / max(st["size"]) * 100
    if edge > 2:
        print(f"Сетка крупная: ребро около {edge:.0f} % размера. Перед плавной правкой нужен refine")
    print("В STL единиц нет. Реальный размер подтверди у пользователя")


def probe(path, side, at):
    m = read(path)
    if side not in SIDES:
        raise Problem("Сторона: " + ", ".join(SIDES))
    i, way = SIDES[side]
    a = [float(v) for v in at.split(",")]
    start = np.insert(np.array(a), i, m.bounds[0 if way > 0 else 1][i] - way * 10)
    hits, _, tri = m.ray.intersects_location([start], [np.eye(3)[i] * way])
    if not len(hits):
        raise Problem("Луч прошёл мимо модели")
    k = np.linalg.norm(hits - start, axis=1).argmin()
    print(f"точка {np.round(hits[k], 2).tolist()}, наружу {np.round(m.face_normals[tri[k]], 2).tolist()}")


def scene_of(path):
    path = Path(path)
    if path.suffix != ".json":
        return [(read(path), "#C98F5A")]
    d = json.loads(path.read_text(encoding="utf-8"))["bodies"]
    return [(read(path.parent / b["file"]), b["color"]) for b in d.values()]


def view(paths, png, focus=None, span=None):
    """Ряд на каждый файл, четыре вида в ряду. focus и span: крупный план вокруг точки."""
    import tempfile

    import bpy
    import matplotlib
    import mathutils
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    rows = [scene_of(p) for p in paths]
    lo = np.min([m.bounds[0] for r in rows for m, _ in r], axis=0)
    hi = np.max([m.bounds[1] for r in rows for m, _ in r], axis=0)
    target = mathutils.Vector(focus if focus else (lo + hi) / 2)
    span = span or .95 * float(np.linalg.norm(hi - lo))
    far = 4 * float(np.linalg.norm(hi - lo)) + 10
    fig, axes = plt.subplots(len(rows), 4, figsize=(14, 3.7 * len(rows)), squeeze=False)
    with tempfile.TemporaryDirectory() as d:
        for i, bodies in enumerate(rows):
            bpy.ops.wm.read_factory_settings(use_empty=True)
            sc = bpy.context.scene
            for mesh, color in bodies:
                data = bpy.data.meshes.new("m")
                data.from_pydata(mesh.vertices.tolist(), [], mesh.faces.tolist())
                mat = bpy.data.materials.new("c")
                mat.use_nodes = True
                rgb = [int(color.lstrip("#")[k:k + 2], 16) / 255 for k in (0, 2, 4)]
                linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in rgb]
                node = mat.node_tree.nodes["Principled BSDF"]
                node.inputs["Base Color"].default_value = (*linear, 1)
                node.inputs["Roughness"].default_value = .6
                data.materials.append(mat)
                sc.collection.objects.link(bpy.data.objects.new("o", data))
            rig = bpy.data.objects.new("rig", None)       # камера и свет поворачиваются вместе
            rig.location = target
            sc.collection.objects.link(rig)

            def add(obj, at):
                obj.parent, obj.location = rig, at
                obj.rotation_euler = (-mathutils.Vector(at)).to_track_quat("-Z", "Y").to_euler()
                sc.collection.objects.link(obj)
            for at, power in (((-.8, -1, 1.1), 3.2), ((1, -.6, .2), 1.0)):
                sun = bpy.data.lights.new("s", "SUN")
                sun.energy, sun.angle = power, .3
                add(bpy.data.objects.new("s", sun), [v * far for v in at])
            cam = bpy.data.cameras.new("c")
            cam.type, cam.ortho_scale, cam.clip_end = "ORTHO", span, 4 * far
            camera = bpy.data.objects.new("c", cam)
            add(camera, (0, -far, 0))
            sc.camera = camera
            world = bpy.data.worlds.new("w")
            world.use_nodes = True
            world.node_tree.nodes["Background"].inputs[0].default_value = (.35, .37, .4, 1)
            sc.world, sc.view_settings.view_transform = world, "Standard"
            sc.render.engine, sc.cycles.device, sc.cycles.samples, sc.cycles.use_denoising = "CYCLES", "CPU", 16, True
            sc.render.film_transparent = True
            sc.render.resolution_x = sc.render.resolution_y = 460
            for j, (title, azim, elev) in enumerate(VIEWS):
                rig.rotation_euler = (math.radians(-elev), 0, math.radians(azim))
                sc.render.filepath = f"{d}/{i}{j}.png"
                bpy.ops.render.render(write_still=True)
                ax = axes[i][j]
                ax.imshow(plt.imread(sc.render.filepath))
                ax.axis("off")
                if i == 0:
                    ax.set_title(title, fontsize=11)
            if len(rows) > 1:
                axes[i][0].text(0, .98, Path(paths[i]).parent.name + "/" + Path(paths[i]).stem, transform=axes[i][0].transAxes, fontsize=9, va="top")
    fig.tight_layout()
    fig.savefig(png, dpi=130)
    plt.close(fig)
    print("Готово:", png)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, args in (("inspect", ["file"]), ("probe", ["file", "side", "at"]), ("run", ["steps", "stage"])):
        c = sub.add_parser(name)
        for x in args:
            c.add_argument(x, **({"choices": STAGES} if x == "stage" else {}))
    v = sub.add_parser("view")
    v.add_argument("files", nargs="+", help="STL или bodies.json, последним имя картинки")
    v.add_argument("--focus", help="x,y,z центр крупного плана; отрицательное число пиши через =")
    v.add_argument("--span", type=float, help="ширина кадра, мм")
    # Координаты вида -3,21 не должны читаться как ключ.
    a = ap.parse_args([("\0" + x if x[:1] == "-" and x[1:2].isdigit() else x) for x in sys.argv[1:]])
    try:
        if a.cmd == "inspect":
            inspect(a.file)
        elif a.cmd == "probe":
            probe(a.file, a.side, a.at.lstrip("\0"))
        elif a.cmd == "view":
            if len(a.files) < 2 or not a.files[-1].endswith(".png"):
                raise Problem("Последним укажи имя картинки .png")
            view(a.files[:-1], a.files[-1], a.focus and [float(x) for x in a.focus.split(",")], a.span)
        else:
            log, warn, out = run(a.steps, a.stage)
            print("\n".join(log))
            for w in warn:
                print("ВНИМАНИЕ:", w)
            print(f"Записано: {out}")
    except Problem as e:
        sys.exit(f"ОШИБКА: {e}")


if __name__ == "__main__":
    main()
