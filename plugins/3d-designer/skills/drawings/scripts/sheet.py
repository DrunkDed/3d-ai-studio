#!/usr/bin/env python3
"""Review drawing of a part: views, section, overall and named dimensions.

  sheet.py part.step out_dir [spec.json]

Writes <part>.pdf and <part>.png. Dimensions are measured on the model, never typed in.
See SKILL.md for the spec format.
"""
import json, math, sys, textwrap
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from build123d import Axis, Box, GeomType, Location, Plane, Pos, Vector, import_step
from matplotlib.patches import PathPatch
from matplotlib.path import Path as MPath

plt.rcParams["pdf.fonttype"] = 42
plt.rcParams["font.family"] = "DejaVu Sans"
INK, DIM, HID = "#111827", "#1d4ed8", "#9ca3af"
# view: (title, direction to the eye, up, horizontal model axis + sign, vertical model axis + sign)
VIEWS = {
    "top": ("Вид сверху", (0, 0, 1), (0, 1, 0), (0, 1), (1, 1)),
    "bottom": ("Вид снизу", (0, 0, -1), (0, 1, 0), (0, -1), (1, 1)),
    "front": ("Вид спереди", (0, -1, 0), (0, 0, 1), (0, 1), (2, 1)),
    "back": ("Вид сзади", (0, 1, 0), (0, 0, 1), (0, -1), (2, 1)),
    "right": ("Вид справа", (1, 0, 0), (0, 0, 1), (1, 1), (2, 1)),
    "left": ("Вид слева", (-1, 0, 0), (0, 0, 1), (1, -1), (2, 1)),
}
AX = "xyz"


def num(v):
    return f"{v:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def project(shape, eye, up, c, r):
    e = Vector(*eye).normalized() * (r * 10)
    f = getattr(shape, "drawing_view", None) or shape.project_to_viewport
    out = f(tuple(Vector(*c) + e), up, tuple(c))
    return out[0], out[1]


def poly(edge):
    n = 2 if edge.geom_type == GeomType.LINE else 40
    return np.array([(p.X, p.Y) for p in (edge.position_at(t) for t in np.linspace(0, 1, n))])


def lines(ax, edges, off=(0, 0), **kw):
    for e in edges:
        p = poly(e) + off
        ax.plot(p[:, 0], p[:, 1], solid_capstyle="round", **kw)


def dim(ax, a, b, side, gap, label, s):
    """Linear dimension between two points of a view. side: top/bottom/left/right."""
    horiz = side in ("top", "bottom")
    sg = 1 if side in ("top", "right") else -1
    k = 1 if horiz else 0
    lvl = gap
    for p in (a, b):
        q = [p[0], p[1]]
        q2 = list(q)
        q2[k] = lvl + sg * s * .8
        q[k] = p[k] + sg * s * .5
        ax.plot([q[0], q2[0]], [q[1], q2[1]], color=DIM, lw=.5)
    p1, p2 = ((a[0], lvl), (b[0], lvl)) if horiz else ((lvl, a[1]), (lvl, b[1]))
    ax.annotate("", p1, p2, arrowprops=dict(arrowstyle="<|-|>", color=DIM, lw=.7, mutation_scale=7, shrinkA=0, shrinkB=0))
    m = ((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2)
    ax.text(*m, label, color=DIM, fontsize=8, ha="center", va="center", rotation=0 if horiz else 90,
            bbox=dict(fc="white", ec="none", pad=.8))


def cut_body(shape, a, at, c, r):
    """Half of the body behind the plane axis a = at, and its faces on that plane."""
    big = Box(4 * r, 4 * r, 4 * r)
    shift = np.array(c, float)
    shift[a] = at + (-2 * r if a != 1 else 2 * r)      # the eye looks from +X, -Y, +Z
    body = shape & (Pos(*shift) * big)
    if body is None:
        return None, []
    faces = [f for f in body.faces().filter_by(GeomType.PLANE)
             if abs(abs(np.dot(tuple(f.normal_at()), np.eye(3)[a])) - 1) < 1e-6
             and abs(tuple(f.center())[a] - at) < 1e-4]
    return body, faces


def hatch(ax, face, to2d, **kw):
    verts, codes = [], []
    for wire in [face.outer_wire(), *face.inner_wires()]:
        p = np.array([to2d(tuple(wire.position_at(t))) for t in np.linspace(0, 1, 400)])
        verts += [*p, p[0]]
        codes += [MPath.MOVETO] + [MPath.LINETO] * (len(p) - 1) + [MPath.CLOSEPOLY]
    ax.add_patch(PathPatch(MPath(verts, codes), **{"ec": "#6b7280", "lw": 0, **kw}))


def dim_text(d, v):
    """Label of a named dimension: the value is measured, tolerance and thread come from the spec."""
    if d.get("thread"):
        text = f"{d['thread']} (в модели Ø{num(v)})"
    else:
        text = ("Ø" if d.get("dia") else "") + num(v) + (f" {d['tol']}" if d.get("tol") else "")
    return (d["label"] + " " if d.get("label") else "") + text


def holes(shape, axis):
    """Full cylindrical holes along an axis: {diameter: [centres]}."""
    found = defaultdict(set)
    d = np.eye(3)[axis]
    for f in shape.faces().filter_by(GeomType.CYLINDER):
        ax = f.axis_of_rotation
        if ax is None or abs(abs(np.dot(tuple(ax.direction), d)) - 1) > 1e-6:
            continue
        if not any(e.geom_type == GeomType.CIRCLE and e.is_closed for e in f.edges()):
            continue
        p = Vector(*f.position_at(.5, .5))
        n = f.normal_at(p)
        c = np.array(tuple(ax.position))
        radial = np.array(tuple(p)) - c
        radial -= radial.dot(d) * d
        if np.dot(radial, tuple(n)) > 0:   # outward normal away from the axis: a boss, not a hole
            continue
        ctr = tuple(round(float(x), 3) for i, x in enumerate(c) if i != axis)
        found[round(2 * f.radius, 3)].add(ctr)
    return found


def main(step, out, spec=None, task=None):
    """task: {"head": ..., "rows": [(name, text)]} turns the review sheet into a manufacturing order.

    Returns the dimensions put on the sheet: [{"label", "value", "dia", "tol"}].
    """
    shape = import_step(step)
    spec = json.loads(Path(spec).read_text(encoding="utf-8")) if spec else {}
    bb = shape.bounding_box()
    lo, hi = np.array(tuple(bb.min)), np.array(tuple(bb.max))
    c, size = (lo + hi) / 2, hi - lo
    r = float(np.linalg.norm(size))
    names = spec.get("views", ["front", "right", "top"])
    sec = spec.get("section")
    title = spec.get("title", Path(step).stem)
    named = defaultdict(list)
    for d in spec.get("dims", []):
        named[d["view"]].append(d)

    def side_of(d):
        if d.get("side"):
            return d["side"]
        _, _, _, hax, vax = VIEWS[d["view"] if d["view"] != "section" else ("right", "front", "top")[AX.index(sec["axis"].lower())]]
        p, q = np.array(d["from"], float), np.array(d["to"], float)
        return "bottom" if abs(p - q)[hax[0]] >= abs(p - q)[vax[0]] else "right"

    for v in named:
        if v not in names and v != "section":
            names.append(v)

    cells = [("view", n) for n in names]
    if sec:
        cells.append(("section", sec))
    cells.append(("iso", None))
    cols = 2 if len(cells) <= 4 and not (task and len(cells) == 3) else 3
    rows = math.ceil(len(cells) / cols)
    fig = plt.figure(figsize=(11.69, 8.27))
    notes = []
    for name, text in (task or {}).get("rows", []):
        notes += [(name if not i else "", t) for i, t in enumerate(textwrap.wrap(str(text), 125))]
    row_h = .024
    top, bottom, left_m = .90, .09 + row_h * len(notes) + (.015 if notes else 0), .03
    w, h = (1 - 2 * left_m) / cols, (top - bottom) / rows
    # one scale for every orthographic view
    s = r / 60
    # room for the dimension lines: the fullest view decides, each line takes 4.2 s
    count = lambda sides: max([sum(side_of(d) in sides for d in v) for v in named.values()] or [0])
    mm = min(w * 297 / (max(size[0], size[1]) * 1.0 + max(26, 14 + 4.2 * count(("left", "right"))) * s),
             h * 210 / (max(size[1], size[2]) + max(30, 18 + 4.2 * count(("top", "bottom"))) * s))
    report = []

    for i, (kind, what) in enumerate(cells):
        ax = fig.add_axes([left_m + (i % cols) * w, top - (i // cols + 1) * h, w, h])
        ax.set_aspect("equal"), ax.axis("off")
        if kind == "iso":
            vis, _ = project(shape, spec.get("iso", (1, -1, .9)), (0, 0, 1), c, r)
            lines(ax, vis, color=INK, lw=.8)
            pts = np.concatenate([poly(e) for e in vis])
            m, k = (pts.min(0) + pts.max(0)) / 2, max(np.ptp(pts[:, 0]) / (w * 297), np.ptp(pts[:, 1]) / (h * 210)) * .62
            ax.set_xlim(m[0] - w * 297 * k, m[0] + w * 297 * k), ax.set_ylim(m[1] - h * 210 * k, m[1] + h * 210 * k)
            ax.text(.5, .96, "Общий вид", transform=ax.transAxes, ha="center", va="top", fontsize=9, weight="bold")
            continue
        body, cut = shape, []
        if kind == "section":
            a = AX.index(what["axis"].lower())
            at = float(what.get("at", c[a]))
            vname = {0: "right", 1: "front", 2: "top"}[a]
            head, eye, up, hax, vax = VIEWS[vname]
            head = f"Разрез, {AX[a].upper()} = {num(at)}"
            body, cut = cut_body(shape, a, at, c, r)
            if not cut:
                sys.exit(f"ОШИБКА: разрез {AX[a].upper()} = {num(at)} не проходит через тело детали")
            key = "section"
        else:
            head, eye, up, hax, vax = VIEWS[what]
            key = what
        to2d = lambda p: np.array([hax[1] * p[hax[0]], vax[1] * p[vax[0]]])
        cc = to2d(c)
        vis, hid = project(body, eye, up, c, r)
        for f in cut:
            hatch(ax, f, to2d, fc="#e5e7eb", hatch="////")
        if spec.get("hidden", False) and kind == "view":
            lines(ax, hid, off=cc, color=HID, lw=.5, ls=(0, (4, 3)))
        lines(ax, vis, off=cc, color=INK, lw=1.0)
        a2, b2 = np.minimum(to2d(lo), to2d(hi)), np.maximum(to2d(lo), to2d(hi))
        level = {"bottom": a2[1], "top": b2[1], "left": a2[0], "right": b2[0]}
        step_ = 4.2 * s
        def put(p, q, side, text=num):
            level[side] += step_ if side in ("top", "right") else -step_
            v = abs(q[0] - p[0]) if side in ("top", "bottom") else abs(q[1] - p[1])
            dim(ax, p, q, side, level[side], text(v), s)
            return v
        for d in named.get(key, []):
            p, q = to2d(d["from"]), to2d(d["to"])
            v = put(p, q, side_of(d), lambda v: dim_text(d, v))
            report.append({"label": d.get("label", "размер"), "value": v, "dia": bool(d.get("dia") or d.get("thread")),
                           "tol": d.get("tol") or d.get("thread")})
        if spec.get("overall", True):
            put((a2[0], a2[1]), (b2[0], a2[1]), "bottom")
            put((b2[0], a2[1]), (b2[0], b2[1]), "right")
        if kind == "view" and spec.get("holes", True):
            ha = 3 - hax[0] - vax[0]
            axes2 = [j for j in range(3) if j != ha]
            for n, (dia, ctrs) in enumerate(sorted(holes(shape, ha).items())):
                full = []
                for q in ctrs:
                    p3 = np.array(c, float); p3[axes2] = q
                    full.append(to2d(p3))
                full = np.array(full)
                report.append({"label": "отверстие", "value": dia, "dia": True, "tol": None})
                for p in full:
                    t = dia / 2 + s
                    ax.plot([p[0] - t, p[0] + t], [p[1]] * 2, color=DIM, lw=.4, ls="-.")
                    ax.plot([p[0]] * 2, [p[1] - t, p[1] + t], color=DIM, lw=.4, ls="-.")
                p = full[np.lexsort((full[:, 0], -full[:, 1]))[0]]
                lab = (f"{len(full)} отв. " if len(full) > 1 else "") + "Ø" + num(dia)
                ax.annotate(lab, (p[0], p[1] + dia / 2), (a2[0] + n * 16 * s, b2[1] + 4 * s), color=DIM, fontsize=8, va="bottom",
                            arrowprops=dict(arrowstyle="-|>", color=DIM, lw=.6, mutation_scale=6))
                xs, ys = sorted(set(full[:, 0].round(3))), sorted(set(full[:, 1].round(3)))
                if len(xs) == 2:
                    put((xs[0], ys[0]), (xs[1], ys[0]), "bottom")
                if len(ys) == 2:
                    put((xs[0], ys[0]), (xs[0], ys[1]), "left")
        ctr = np.array([(level["left"] + level["right"]) / 2, (level["bottom"] + level["top"]) / 2 + s])
        ax.set_xlim(ctr[0] - w * 297 / mm / 2, ctr[0] + w * 297 / mm / 2)
        ax.set_ylim(ctr[1] - h * 210 / mm / 2, ctr[1] + h * 210 / mm / 2)
        ax.text(.5, .96, head, transform=ax.transAxes, ha="center", va="top", fontsize=9, weight="bold")

    fig.text(.03, .955, title, fontsize=15, weight="bold", va="center")
    fig.text(.97, .955, f"{task['head'] if task else 'Для согласования'}, версия {spec.get('version', '1')}", fontsize=10, color="#b91c1c", ha="right", va="center")
    for i, (name, text) in enumerate(notes):
        y = bottom - .02 - row_h * i
        fig.text(.03, y, name, fontsize=9, weight="bold", va="center")
        fig.text(.19, y, text, fontsize=9, va="center")
    fig.text(.03, .04, f"Размеры в мм, измерены по модели.  Габарит {' × '.join(num(x) for x in size)}.  "
                       f"Объём {num(shape.volume / 1000)} см³.  Масштаб произвольный.", fontsize=8.5, va="center")
    if spec.get("note"):
        fig.text(.03, .018, spec["note"], fontsize=8.5, va="center", color="#374151")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(out / f"{Path(step).stem}.{ext}", dpi=170)
    print(f"Готово: {out / Path(step).stem}.pdf, .png\nГабарит: {' × '.join(num(x) for x in size)} мм")
    for d in report:
        if d["label"] != "отверстие":
            print(f"  {d['label']}: {num(d['value'])}" + (f" {d['tol']}" if d["tol"] else ""))
    return report


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    main(*sys.argv[1:4])
