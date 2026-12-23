#!/usr/bin/env python3
"""Review drawing of a part: views, section, overall and named dimensions.

  sheet.py part.step out_dir [spec.json]

Writes <part>.pdf and <part>.png. Dimensions are measured on the model, never typed in.
See SKILL.md for the spec format.
"""
import json, math, sys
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


def main(step, out, spec=None):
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
    for v in named:
        if v not in names and v != "section":
            names.append(v)

    cells = [("view", n) for n in names]
    if sec:
        cells.append(("section", sec))
    cells.append(("iso", None))
    cols = 2 if len(cells) <= 4 else 3
    rows = math.ceil(len(cells) / cols)
    fig = plt.figure(figsize=(11.69, 8.27))
    top, bottom, left_m = .90, .09, .03
    w, h = (1 - 2 * left_m) / cols, (top - bottom) / rows
    # one scale for every orthographic view
    s = r / 60
    mm = min(w * 297 / (max(size[0], size[1]) * 1.0 + 26 * s), h * 210 / (max(size[1], size[2]) + 30 * s))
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
            keep_low = a != 1                      # the eye looks from +X, -Y, +Z
            big = Box(4 * r, 4 * r, 4 * r)
            shift = np.array(c); shift[a] = at + (-2 * r if keep_low else 2 * r)
            body = shape & (Pos(*shift) * big)
            cut = [f for f in body.faces().filter_by(GeomType.PLANE)
                   if abs(abs(np.dot(tuple(f.normal_at()), np.eye(3)[a])) - 1) < 1e-6
                   and abs(tuple(f.center())[a] - at) < 1e-4]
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
            verts, codes = [], []
            for wire in [f.outer_wire(), *f.inner_wires()]:
                p = np.array([to2d(tuple(wire.position_at(t))) for t in np.linspace(0, 1, 400)])
                verts += [*p, p[0]]
                codes += [MPath.MOVETO] + [MPath.LINETO] * (len(p) - 1) + [MPath.CLOSEPOLY]
            ax.add_patch(PathPatch(MPath(verts, codes), fc="#e5e7eb", ec="#6b7280", hatch="////", lw=0))
        if spec.get("hidden", False) and kind == "view":
            lines(ax, hid, off=cc, color=HID, lw=.5, ls=(0, (4, 3)))
        lines(ax, vis, off=cc, color=INK, lw=1.0)
        a2, b2 = np.minimum(to2d(lo), to2d(hi)), np.maximum(to2d(lo), to2d(hi))
        level = {"bottom": a2[1], "top": b2[1], "left": a2[0], "right": b2[0]}
        step_ = 4.2 * s
        def put(p, q, side, label=None):
            level[side] += step_ if side in ("top", "right") else -step_
            v = abs(q[0] - p[0]) if side in ("top", "bottom") else abs(q[1] - p[1])
            dim(ax, p, q, side, level[side], (label + " " if label else "") + num(v), s)
            return v
        for d in named.get(key, []):
            p, q = to2d(d["from"]), to2d(d["to"])
            side = d.get("side", "bottom" if abs(p[0] - q[0]) >= abs(p[1] - q[1]) else "right")
            report.append((title, d.get("label", "размер"), put(p, q, side, d.get("label"))))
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
    fig.text(.97, .955, f"Для согласования, версия {spec.get('version', '1')}", fontsize=10, color="#b91c1c", ha="right", va="center")
    fig.text(.03, .04, f"Размеры в мм, измерены по модели.  Габарит {' × '.join(num(x) for x in size)}.  "
                       f"Объём {num(shape.volume / 1000)} см³.  Масштаб произвольный.", fontsize=8.5, va="center")
    if spec.get("note"):
        fig.text(.03, .018, spec["note"], fontsize=8.5, va="center", color="#374151")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(out / f"{Path(step).stem}.{ext}", dpi=170)
    print(f"Готово: {out / Path(step).stem}.pdf, .png\nГабарит: {' × '.join(num(x) for x in size)} мм")
    for _, l, v in report:
        print(f"  {l}: {num(v)}")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    main(*sys.argv[1:4])
