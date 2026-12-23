#!/usr/bin/env python3
"""Оценка прочности и прогиба одной детали методом конечных элементов (Gmsh и CalculiX).

  strength.py faces part.step                  грани детали: их точки нужны для закреплений и нагрузок
  strength.py run part.step case.json out_dir  расчёт; пишет <case>.json и <case>.png

Единицы: мм, Н, МПа. Формат case.json описан в SKILL.md.
Коды выхода: 0 расчёт выполнен (вывод смотри в поле verdict), 1 ошибка в данных или расчёте.
"""
import argparse, json, os, subprocess, sys, tempfile
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

MATERIALS = Path(__file__).resolve().parents[1] / "references/materials.json"
AX = "xyz"
# Доля табличной прочности для предварительного расчёта: Ticona, Designing with Plastics, таблица 7.01.
ALLOWED = {("intermittent", False): (.25, .50), ("intermittent", True): (.10, .25),
           ("continuous", False): (.10, .25), ("continuous", True): (.05, .10)}
KINDS = {"intermittent": "кратковременная", "continuous": "постоянная"}
ROOM = 30           # °C: таблицы прочности сняты при комнатной температуре
CONVERGED = .10     # пик напряжения вырос меньше чем на 10 % при сгущении сетки
BUCKLING = 3        # запас по потере устойчивости, принятое значение
MAX_NODES = 80_000
OK, EDGE, BAD, UNKNOWN = "проходит", "на грани", "не проходит", "не определено"
WORST = [OK, EDGE, UNKNOWN, BAD]


class Problem(Exception):
    pass


# ---------- Геометрия ----------

def load(gmsh, step):
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
    gmsh.model.occ.importShapes(str(step))
    gmsh.model.occ.synchronize()
    solids = gmsh.model.getEntities(3)
    if len(solids) != 1:
        raise Problem(f"В файле тел: {len(solids)}. Считай каждую деталь отдельным файлом с одним телом")


def face_info(gmsh, tag):
    lo, hi = gmsh.model.getParametrizationBounds(2, tag)
    mid = [(a + b) / 2 for a, b in zip(lo, hi)]
    kind = gmsh.model.getType(2, tag)
    info = dict(tag=tag, kind=kind, area=gmsh.model.occ.getMass(2, tag),
                center=np.array(gmsh.model.occ.getCenterOfMass(2, tag)),
                normal=np.array(gmsh.model.getNormal(tag, mid)))
    if kind == "Cylinder":
        info["radius"] = 1 / max(gmsh.model.getCurvature(2, tag, mid)[0], 1e-9)
    return info


def surfaces(gmsh):
    return [face_info(gmsh, t) for _, t in gmsh.model.getEntities(2)]


def pick(gmsh, faces, spec, what):
    """Грани по описанию: {"axis","at"} плоскости, {"near"} ближайшая, {"hole"} стенка отверстия."""
    if "axis" in spec:
        i = AX.index(spec["axis"])
        found = [f for f in faces if f["kind"] == "Plane" and abs(abs(f["normal"][i]) - 1) < 1e-6
                 and abs(f["center"][i] - spec["at"]) < 1e-3]
    elif "near" in spec or "hole" in spec:
        p = np.array(spec.get("near", spec.get("hole")), float)
        pool = [f for f in faces if "near" in spec or f["kind"] == "Cylinder"]
        if "hole" in spec:   # точка на оси: расстояние до центра грани; половины одного отверстия берутся вместе
            pool.sort(key=lambda f: np.linalg.norm(f["center"] - p))
            found = [f for f in pool if np.linalg.norm(f["center"] - p) <= f["radius"] + .5]
        else:
            def gap(f):
                q = gmsh.model.getClosestPoint(2, f["tag"], list(p))[0]
                inside = gmsh.model.isInside(2, f["tag"], list(q))
                return np.linalg.norm(q - p) if inside else np.inf
            pool = sorted((gap(f), f["tag"], f) for f in pool)
            found = [f for d, _, f in pool if d < .5][:1]
    else:
        raise Problem(f"{what}: укажи axis и at, near или hole")
    if not found:
        raise Problem(f"{what}: грань не найдена по {json.dumps(spec, ensure_ascii=False)}. Список: strength.py faces")
    return [f["tag"] for f in found]


# ---------- Сетка и расчёт ----------

def mesh(gmsh, size, focus):
    """focus: [(точка, радиус, размер)] места сгущения."""
    gmsh.model.mesh.clear()
    for f in gmsh.model.mesh.field.list():
        gmsh.model.mesh.field.remove(f)
    for name, v in {"Mesh.MeshSizeMax": size, "Mesh.MeshSizeFromCurvature": 16, "Mesh.ElementOrder": 2,
                    "Mesh.Algorithm3D": 1, "Mesh.Optimize": 1}.items():
        gmsh.option.setNumber(name, v)
    balls = []
    for p, r, h in focus:
        b = gmsh.model.mesh.field.add("Ball")
        for k, v in dict(XCenter=p[0], YCenter=p[1], ZCenter=p[2], Radius=r, Thickness=2 * size, VIn=h, VOut=size).items():
            gmsh.model.mesh.field.setNumber(b, k, v)
        balls.append(b)
    if balls:
        m = gmsh.model.mesh.field.add("Min")
        gmsh.model.mesh.field.setNumbers(m, "FieldsList", balls)
        gmsh.model.mesh.field.setAsBackgroundMesh(m)
    gmsh.model.mesh.generate(3)
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    _, tets = gmsh.model.mesh.getElementsByType(11)
    if not len(tets):
        raise Problem("Сетка не построилась. Проверь деталь: is_valid и одно тело")
    used = np.unique(tets)
    pos = np.zeros((int(max(tags)) + 1, 3))
    pos[tags.astype(int)] = xyz.reshape(-1, 3)
    # Порядок узлов C3D10 в CalculiX отличается от Gmsh последней парой.
    return used.astype(int), pos, tets.reshape(-1, 10)[:, [0, 1, 2, 3, 4, 5, 6, 7, 9, 8]].astype(int)


def triangles(gmsh, tags):
    out = [gmsh.model.mesh.getElementsByType(9, t)[1].reshape(-1, 6) for t in tags]
    return np.concatenate(out).astype(int)


def patch(tri, pos, spec, what):
    """Часть грани в круге радиуса radius вокруг точки at_point."""
    if "radius" not in spec:
        return tri
    c = pos[tri[:, :3]].mean(1)
    near = tri[np.linalg.norm(c - np.array(spec["at_point"], float), axis=1) <= spec["radius"]]
    if not len(near):
        raise Problem(f"{what}: в круг radius вокруг at_point не попал ни один участок грани")
    return near


def constraints(gmsh, pos, where, case):
    fixed = {}
    for tags, spec in zip(where, case["fixed"]):
        for n in np.unique(patch(triangles(gmsh, tags), pos, spec, "Закрепление")):
            fixed.setdefault(int(n), set()).update(AX.index(a) for a in spec.get("dof", AX))
    # Шесть движений твёрдого тела должны быть запрещены, иначе решение бессмысленно.
    rows = []
    centre = pos[list(fixed)].mean(0)
    for n, dofs in fixed.items():
        x, y, z = pos[n] - centre
        full = [[1, 0, 0, 0, z, -y], [0, 1, 0, -z, 0, x], [0, 0, 1, y, -x, 0]]
        rows += [full[d] for d in dofs]
    s = np.linalg.svd(np.array(rows, float), compute_uv=False)
    if len(s) < 6 or s[5] < 1e-6 * s[0]:
        raise Problem("Деталь закреплена не полностью и может сдвинуться или повернуться. Добавь закрепление")
    return fixed


def forces(gmsh, pos, where, case):
    out = {}
    for tags, spec in zip(where, case["loads"]):
        tri = patch(triangles(gmsh, tags), pos, spec, "Нагрузка")
        a, b, c = (pos[tri[:, i]] for i in range(3))
        vec = np.cross(b - a, c - a) / 2
        area = np.linalg.norm(vec, axis=1)
        if "force" in spec:
            per = np.array(spec["force"], float) * (area / area.sum())[:, None]
        else:
            # Нормаль треугольника Gmsh смотрит по нормали грани; давление всегда внутрь тела.
            per = -spec["pressure"] * vec * outward(gmsh, tags, tri)[:, None]
        for i in (3, 4, 5):   # равномерная нагрузка на квадратичном треугольнике приходит в середины сторон
            for n, f in zip(tri[:, i], per / 3):
                out[int(n)] = out.get(int(n), 0) + f
    return out


def outward(gmsh, tags, tri):
    """+1, если обход треугольника даёт внешнюю нормаль."""
    owner = {}
    solid = gmsh.model.getEntities(3)[0][1]
    for _, t in gmsh.model.getBoundary([(3, solid)], combined=False, oriented=True):
        owner[abs(t)] = 1 if t > 0 else -1
    count = [len(gmsh.model.mesh.getElementsByType(9, t)[1]) // 6 for t in tags]
    signs = np.concatenate([np.full(n, owner[t]) for n, t in zip(count, tags)])
    if len(signs) != len(tri):
        raise Problem("Давление задаётся на всю грань, без radius")
    return signs


def solve(used, pos, tets, fixed, load, e, buckle):
    deck = ["*NODE,NSET=ALL", *(f"{n},{pos[n][0]:.8g},{pos[n][1]:.8g},{pos[n][2]:.8g}" for n in used),
            "*ELEMENT,TYPE=C3D10,ELSET=E"]
    deck += [f"{i}," + ",".join(map(str, t)) for i, t in enumerate(tets, 1)]
    deck += ["*NSET,NSET=FIX", *(f"{n}," for n in fixed), "*MATERIAL,NAME=M", "*ELASTIC", f"{e},0.38",
             "*SOLID SECTION,ELSET=E,MATERIAL=M",
             "*BOUNDARY", *(f"{n},{d + 1},{d + 1}" for n, ds in fixed.items() for d in sorted(ds))]
    cload = ["*CLOAD", *(f"{n},{d + 1},{f[d]:.8g}" for n, f in load.items() for d in range(3) if f[d])]
    deck += ["*STEP", "*STATIC", *cload, "*NODE FILE", "U", "*EL FILE", "S",
             "*NODE PRINT,NSET=FIX,TOTALS=ONLY", "RF", "*END STEP"]
    if buckle:
        deck += ["*STEP", "*BUCKLE", "4", *cload, "*END STEP"]
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "a.inp").write_text("\n".join(deck) + "\n")
        try:
            r = subprocess.run(["ccx", "a"], cwd=d, capture_output=True, text=True, timeout=900,
                               # В несколько потоков ccx 2.21 находит несуществующие формы потери устойчивости.
                               env={**os.environ, "OMP_NUM_THREADS": "1"})
        except FileNotFoundError:
            raise Problem("Нет программы ccx. Проверь среду: check_env.py из навыка start") from None
        except subprocess.TimeoutExpired:
            raise Problem("Расчёт не закончился за 15 минут. Упрости деталь или задай size крупнее") from None
        frd, dat = Path(d) / "a.frd", Path(d) / "a.dat"
        if r.returncode or not frd.exists() or "*ERROR" in r.stdout:
            raise Problem("CalculiX остановился с ошибкой: " + r.stdout[-400:])
        blocks = read_frd(frd)
        text = dat.read_text()
    if "DISP" not in blocks or "STRESS" not in blocks:
        raise Problem("CalculiX не записал результат")
    size = len(pos)
    disp, stress = np.zeros((size, 3)), np.zeros((size, 6))
    for n, v in blocks["DISP"].items():
        disp[n] = v[:3]
    for n, v in blocks["STRESS"].items():
        stress[n] = v[:6]
    return disp, stress, reaction(text), buckling(text) if buckle else None


def read_frd(path):
    """Первый блок каждого вида: это статический шаг."""
    blocks, name = {}, None
    for line in path.open():
        if line.startswith(" -4"):
            name = line.split()[1]
            name = None if name in blocks else name
            if name:
                blocks[name] = {}
        elif line.startswith(" -1") and name:
            blocks[name][int(line[3:13])] = [float(line[i:i + 12]) for i in range(13, len(line.rstrip("\n")), 12)]
        elif line.startswith(" -3"):
            name = None
    return blocks


def reaction(text):
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "total force" in line:
            return np.array([float(v) for v in next(x for x in lines[i + 1:] if x.strip()).split()])
    raise Problem("CalculiX не записал реакции опор")


def buckling(text):
    if "B U C K L I N G" not in text:
        return None
    rows = [r.split() for r in text.split("B U C K L I N G")[1].splitlines()]
    factors = [float(r[1]) for r in rows if len(r) == 2 and r[0].isdigit()]
    positive = [f for f in factors if f > 0]    # отрицательный: теряет устойчивость при обратной нагрузке
    return min(positive) if positive else None


def usage(stress, axis, m):
    """Доля прочности: материал в целом и отрыв или сдвиг слоёв. Возвращает большее и признак слоёв."""
    xx, yy, zz, xy, yz, zx = stress.T
    t = np.stack([np.stack([xx, xy, zx], -1), np.stack([xy, yy, yz], -1), np.stack([zx, yz, zz], -1)], -2)
    mises = np.sqrt(.5 * ((xx - yy) ** 2 + (yy - zz) ** 2 + (zz - xx) ** 2) + 3 * (xy ** 2 + yz ** 2 + zx ** 2))
    body = np.maximum(mises, np.linalg.eigvalsh(t)[:, -1]) / m["xy"]
    i = AX.index(axis)
    pull = np.maximum(t[:, i, i], 0)
    shear = np.sqrt(sum(t[:, i, j] ** 2 for j in range(3) if j != i))
    layers = np.sqrt((pull / m["z"]) ** 2 + (shear / (m["z"] / 3 ** .5)) ** 2)
    return np.maximum(body, layers), layers > body


def away_from_support(part, points, support, t):
    """Наибольшая доля прочности и её узел без ложного пика на кромке жёсткого закрепления.

    У самой опоры напряжение растёт без предела, поэтому берётся наибольшее значение дальше 0,5 t и 1,5 t
    и продолжается по прямой до опоры, как в методе структурных напряжений IIW. t: средняя толщина.
    """
    gap = cKDTree(support).query(points)[0]
    near, far = (np.where(gap >= d * t, part, 0) for d in (.5, 1.5))
    if not near.any():
        return int(part.argmax()), float(part.max())
    return int(near.argmax()), float(1.5 * near.max() - .5 * far.max())


# ---------- Задание и вывод ----------

def read_case(path):
    c = json.loads(Path(path).read_text(encoding="utf-8"))
    for key in ("material", "layer_axis", "load_type", "critical", "temperature", "fixed", "loads"):
        if key not in c:
            raise Problem(f"В задании нет поля {key}")
    if c["load_type"] not in KINDS:
        raise Problem("load_type: intermittent или continuous")
    if c["layer_axis"] not in AX or len(c["layer_axis"]) != 1:
        raise Problem("layer_axis: ось поперёк слоёв в координатах модели, x, y или z")
    if not c["fixed"] or not c["loads"]:
        raise Problem("Нужно хотя бы одно закрепление и одна нагрузка")
    if not all(("force" in x) != ("pressure" in x) for x in c["loads"]):
        raise Problem("У каждой нагрузки должно быть что-то одно: force или pressure")
    if any("radius" in x and "at_point" not in x for x in c["fixed"] + c["loads"]):
        raise Problem("Вместе с radius нужен at_point")
    table = json.loads(MATERIALS.read_text(encoding="utf-8"))
    m = c["material"]
    if isinstance(m, str):
        if m not in table:
            raise Problem(f"Материала {m} нет в таблице: {', '.join(table)}. Задай объектом с xy, z, e, hdt и source")
        m = dict(name=m, **table[m])
    if any(k not in m for k in ("name", "xy", "z", "e", "hdt", "source")):
        raise Problem("Свой материал: нужны name, xy, z, e, hdt и source")
    return c, m


def judge(c, m, r):
    """Вывод по каждой проверке и предупреждения."""
    low, high = ALLOWED[c["load_type"], bool(c["critical"])]
    checks, notes = {}, []
    used = r["usage"]
    strength = OK if used <= low else EDGE if used <= high else BAD
    if not r["converged"]:
        notes.append("Пик напряжения растёт при сгущении сетки: обычно это острый внутренний угол. "
                     "Добавь в этом месте скругление и повтори расчёт")
        strength = UNKNOWN if strength != OK or used * 1.5 > low else OK
    if c["temperature"] >= m["hdt"]:
        strength = BAD
        notes.append(f"При {c['temperature']} °C материал теряет форму: теплостойкость {m['hdt']} °C при 0,45 МПа")
    elif c["temperature"] > ROOM:
        strength = max(strength, EDGE, key=WORST.index)
        notes.append("Таблицы сняты при комнатной температуре, при нагреве прочность ниже. Нужна проба в нагреве")
    checks["прочность"] = strength
    limit = c.get("max_deflection")
    if limit:
        bend = OK if r["deflection"] <= limit else BAD
        if c["load_type"] == "continuous" and bend == OK:
            bend = EDGE
        checks["прогиб"] = bend
    if c["load_type"] == "continuous":
        notes.append("Под постоянной нагрузкой пластик ползёт: со временем прогиб станет больше расчётного")
    if r["buckling"] is not None:
        checks["устойчивость"] = OK if r["buckling"] >= BUCKLING else EDGE if r["buckling"] >= 1 else BAD
    if r["deflection"] > .1 * r["length"]:
        checks["прогиб"] = BAD if checks.get("прогиб") == BAD else UNKNOWN
        notes.append("Прогиб больше десятой части габарита: линейный расчёт здесь неточен")
    if c["critical"]:
        notes.append("От детали зависит безопасность: этой оценки мало, нужны испытания и специалист")
    notes.append(f"Ближе {r['skipped']:.1f} мм от закрепления напряжения оценены по соседней зоне: "
                 "крепёж, смятие и отверстия под него проверь отдельно")
    notes.append("Расчёт для сплошной детали: печатай со 100 % заполнения или повышай число стенок и проверяй пробой")
    return max(checks.values(), key=WORST.index), checks, notes, (low, high)


def run(step, case_file, out):
    import gmsh
    c, m = read_case(case_file)
    gmsh.initialize(interruptible=False)
    try:
        load(gmsh, step)
        faces = surfaces(gmsh)
        fix = [pick(gmsh, faces, s, "Закрепление") for s in c["fixed"]]
        act = [pick(gmsh, faces, s, "Нагрузка") for s in c["loads"]]
        volume = gmsh.model.occ.getMass(3, gmsh.model.getEntities(3)[0][1])
        box = np.array(gmsh.model.getBoundingBox(-1, -1)).reshape(2, 3)
        length = float(np.max(box[1] - box[0]))
        thickness = 2 * volume / sum(f["area"] for f in faces)     # средняя толщина стенки
        size = c.get("size") or min(thickness, length / 10)
        size = max(size, (volume / (MAX_NODES / 12)) ** (1 / 3))   # не раздувать сетку крупной детали
        focus, peaks, buckle = [], [], None
        for step_no in range(3):
            used, pos, tets = mesh(gmsh, size, focus)
            if len(used) > 2 * MAX_NODES:
                raise Problem(f"Сетка слишком большая: {len(used)} узлов. Задай size крупнее {size:.1f} мм")
            fixed = constraints(gmsh, pos, fix, c)
            loads = forces(gmsh, pos, act, c)
            disp, stress, back, factor = solve(used, pos, tets, fixed, loads, m["e"], step_no == 0)
            buckle = factor if step_no == 0 else buckle
            total = sum(loads.values())
            scale = sum(np.linalg.norm(f) for f in loads.values())
            if np.linalg.norm(back + total) > .01 * scale:
                raise Problem(f"Равновесие не сошлось: приложено {total}, реакции {back}")
            part, by_layers = usage(stress[used], c["layer_axis"], m)
            k, value = away_from_support(part, pos[used], pos[list(fixed)], thickness)
            peaks.append(value)
            if step_no and peaks[-1] < peaks[-2] * (1 + CONVERGED):
                break
            peak = pos[used[k]]
            focus = [f for f in focus if np.linalg.norm(f[0] - peak) > size]
            fine = size / 2.5 ** (step_no + 1)
            focus.append((peak, 3 * fine, fine))
        r = dict(usage=max(peaks[-2:]), converged=peaks[-1] < peaks[-2] * (1 + CONVERGED), peaks=peaks,
                 deflection=float(np.linalg.norm(disp[used], axis=1).max()), buckling=buckle, length=length,
                 skipped=thickness / 2)
        verdict, checks, notes, allowed = judge(c, m, r)
        report = dict(title=c.get("title", Path(step).stem), part=Path(step).name, verdict=verdict, checks=checks,
                      used_percent=round(100 * r["usage"], 1), allowed_percent=[round(100 * a) for a in allowed],
                      weak_spot="слои" if by_layers[k] else "материал", peak_at=[round(float(v), 1) for v in pos[used[k]]],
                      deflection_mm=round(r["deflection"], 3), max_deflection_mm=c.get("max_deflection"),
                      buckling_factor=None if buckle is None else round(buckle, 2), mesh_converged=bool(r["converged"]),
                      peaks_percent=[round(100 * p, 1) for p in peaks], nodes=len(used),
                      force_n=[round(float(v), 3) for v in total], material=m, load_type=c["load_type"],
                      critical=bool(c["critical"]), temperature=c["temperature"], layer_axis=c["layer_axis"], notes=notes)
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
        name = Path(case_file).stem
        # Задание может лежать в той же папке: отчёт не должен его затереть.
        (out / f"{name}-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        arrows = []
        for tags, spec in zip(act, c["loads"]):
            one = forces(gmsh, pos, [tags], {"loads": [spec]})
            total = sum(one.values())
            if np.linalg.norm(total) > 1e-9:      # у давления в отверстии равнодействующая нулевая
                arrows.append((np.mean([pos[n] + disp[n] for n in one], 0), total / np.linalg.norm(total)))
        values = np.zeros(len(pos))
        values[used] = part
        skin = triangles(gmsh, [f["tag"] for f in faces])
        draw(out / f"{name}.png", skin, pos, disp, values, report, fixed, arrows)
        return report
    finally:
        gmsh.finalize()


def draw(path, skin, pos, disp, values, rep, fixed, arrows):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    plt.rcParams["font.family"] = "DejaVu Sans"
    top = max(rep["used_percent"], 1e-6)
    grow = .08 * np.ptp(pos[np.unique(skin)], axis=0).max() / max(rep["deflection_mm"], 1e-9)
    grow = min(grow, 1000)
    shape = pos + disp * grow
    small = np.concatenate([skin[:, [0, 3, 5]], skin[:, [3, 1, 4]], skin[:, [5, 4, 2]], skin[:, [3, 4, 5]]])
    shade = plt.get_cmap("YlOrRd")
    peak = np.array(rep["peak_at"])
    centre = pos[np.unique(skin)].mean(0)
    side = peak - centre
    turn = np.degrees(np.arctan2(side[1], side[0])) if np.hypot(*side[:2]) > 1e-6 else -60
    reach = .3 * np.ptp(pos[np.unique(skin)], axis=0).max()
    fig = plt.figure(figsize=(13, 6.6))
    for i, (elev, azim, title) in enumerate([(25, -60, "Общий вид"), (25 if side[2] >= 0 else -25, turn + 25, "Со стороны пика")]):
        ax = fig.add_axes([.01 + .44 * i, .02, .44, .8], projection="3d", computed_zorder=False)
        poly = Poly3DCollection(shape[small], facecolors=shade(100 * values[small].mean(1) / top), edgecolors="none", zorder=1)
        ax.add_collection3d(poly)
        n = np.array(sorted(fixed))
        ax.scatter(*shape[n[:: max(1, len(n) // 150)]].T, s=5, color="#1d4ed8", zorder=3, label="закрепление")
        for start, way in arrows:
            ax.quiver(*(start - way * reach), *way, length=reach, color="#111827", linewidth=2.5, zorder=4)
        k = np.unique(skin)[np.linalg.norm(pos[np.unique(skin)] - peak, axis=1).argmin()]
        ax.scatter(*shape[k], s=130, facecolors="none", edgecolors="#7c3aed", linewidths=2, zorder=4, label="пик")
        pts = np.concatenate([shape[np.unique(skin)], *([a, a - w * reach] for a, w in arrows)])
        mid, half = (pts.max(0) + pts.min(0)) / 2, np.ptp(pts, axis=0) / 2
        half = np.maximum(half, half.max() * .15)
        for s, a, b in zip(AX, mid, half):
            getattr(ax, f"set_{s}lim")(a - b, a + b)
        ax.set_box_aspect(half, zoom=.95)
        ax.view_init(elev, azim)
        ax.set_title(title, fontsize=11)
        ax.set_axis_off()
    marks, names = ax.get_legend_handles_labels()
    marks.append(plt.Line2D([], [], color="#111827", linewidth=2.5))
    fig.legend(marks, [*names, "нагрузка"], loc="lower center", ncols=3, fontsize=10, frameon=False)
    bar = fig.colorbar(plt.cm.ScalarMappable(plt.Normalize(0, top), shade), cax=fig.add_axes([.92, .15, .015, .6]))
    bar.set_label("Использовано прочности, %")
    lo, hi = rep["allowed_percent"]
    fig.text(.02, .94, f"{rep['title']}: {rep['verdict']}", fontsize=15, weight="bold")
    fig.text(.02, .895, f"{rep['material']['name']}, нагрузка {KINDS[rep['load_type']]}. Использовано {rep['used_percent']:g} % "
             f"прочности, ориентир {lo}–{hi} %. Прогиб {rep['deflection_mm']:g} мм (на рисунке увеличен в {grow:.3g} раза)",
             fontsize=10.5)
    fig.savefig(path, dpi=130)
    plt.close(fig)


def show(rep):
    lo, hi = rep["allowed_percent"]
    print(f"{rep['title']}: {rep['verdict'].upper()}")
    for k, v in rep["checks"].items():
        print(f"  {k}: {v}")
    print(f"Использовано {rep['used_percent']} % прочности; до {lo} % проходит, {lo}–{hi} % на грани, выше не проходит")
    print(f"Слабое место: {rep['weak_spot']}, точка {rep['peak_at']}")
    print(f"Прогиб {rep['deflection_mm']} мм" + (f", допустимо {rep['max_deflection_mm']}" if rep["max_deflection_mm"] else ""))
    if rep["buckling_factor"] is not None:
        print(f"Запас устойчивости {rep['buckling_factor']}")
    for n in rep["notes"]:
        print("- " + n)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("faces")
    f.add_argument("part")
    r = sub.add_parser("run")
    for name in ("part", "case", "out"):
        r.add_argument(name)
    a = ap.parse_args()
    try:
        if not Path(a.part).exists():
            raise Problem(f"Нет файла {a.part}")
        if a.cmd == "run":
            show(run(a.part, a.case, a.out))
            return
        import gmsh
        gmsh.initialize(interruptible=False)
        load(gmsh, a.part)
        for x in surfaces(gmsh):
            extra = f" радиус {x['radius']:.2f}" if "radius" in x else f" нормаль {np.round(x['normal'], 2) + 0.}"
            print(f"{x['kind']:10} центр {np.round(x['center'], 2) + 0.} площадь {x['area']:.1f}{extra}")
        gmsh.finalize()
    except Problem as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
