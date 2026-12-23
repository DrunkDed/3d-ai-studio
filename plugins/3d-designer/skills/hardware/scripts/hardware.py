#!/usr/bin/env python3
"""Состав изделия: печатные, покупные детали и детали на изготовление.

  hardware.py check docs/parts.json [print/plan.json]   полнота, количества, пересечения в сборке
  hardware.py assembly docs/parts.json drawings         сборочный чертёж с позициями: assembly.pdf, .png
  hardware.py tasks docs/parts.json make                задание мастеру на каждую деталь kind: make

Положение деталей берётся из сборки, которую выгружает model.py: метка тела равна id детали.
Формат parts.json описан в references/parts.md, пути в нём считаются от самого файла.
"""
import json, re, shutil, sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "drawings/scripts"))

KINDS = {"print": "печать", "buy": "покупная", "make": "изготовить"}
FILL = {"print": ("#e5e7eb", "////"), "buy": ("#bfdbfe", "\\\\\\\\"), "make": ("#fdba74", "xxxx")}
NEED = {
    "print": {},
    "buy": {"spec": "обозначение, по которому деталь можно купить"},
    "make": {"material": "материал с маркой", "process": "вид обработки", "general_tolerance": "общие допуски",
             "step": "модель детали", "drawing": "описание листа с размерами"},
}
OVERLAP = .05   # мм³, меньше это погрешность касания


def read(path):
    """Состав с номерами позиций и абсолютными путями. Возвращает (данные, ошибки)."""
    path = Path(path).resolve()
    d = json.loads(path.read_text(encoding="utf-8"))
    errors, seen = [], set()
    products = d.setdefault("products", 1)
    if not isinstance(products, int) or products < 1:
        errors.append("products: нужно целое число изделий от 1")
        products = d["products"] = 1
    if d.get("assembly"):
        d["assembly"] = path.parent / d["assembly"]
    for pos, x in enumerate(d["items"], 1):
        x["pos"], id_ = pos, x.get("id", "")
        who = f"поз. {pos} «{x.get('name') or id_}»"
        if not re.fullmatch(r"[a-z0-9_]+", id_):
            errors.append(f"{who}: id пиши латинскими строчными буквами, цифрами и _")
        if id_ in seen:
            errors.append(f"{who}: id «{id_}» уже занят")
        seen.add(id_)
        if x.get("kind") not in KINDS:
            errors.append(f"{who}: kind должен быть {', '.join(KINDS)}")
            x["kind"] = "buy"
            continue
        if not isinstance(x.get("count"), int) or x["count"] < 1:
            errors.append(f"{who}: count это число штук на одно изделие, от 1")
            x["count"] = 1
        x["total"] = x["count"] * products
        errors += [f"{who}: не указано {k} ({why})" for k, why in {"name": "название", **NEED[x["kind"]]}.items() if not x.get(k)]
        for k in ("step", "drawing"):
            if x.get(k):
                x[k] = path.parent / x[k]
                if not x[k].is_file():
                    errors.append(f"{who}: нет файла {x[k]}")
    stock = {}
    for s in d.get("stock", []):
        if not s.get("id") or not s.get("name") or s["id"] in stock:
            errors.append(f"stock: у каждой строки нужны name и свой id, проверь «{s.get('name') or s.get('id')}»")
            continue
        stock[s["id"]] = s.get("count")               # None: пользователь не знает, сколько есть
    for x in d["items"]:
        x["have"] = 0
        if x.get("stock") and x["stock"] not in stock:
            errors.append(f"поз. {x['pos']} «{x.get('name')}»: в наличии нет «{x['stock']}», проверь список stock")
        elif x.get("stock") and x.get("total"):
            left = stock[x["stock"]]
            x["have"] = None if left is None else min(left, x["total"])
            if left is not None:
                stock[x["stock"]] = left - x["have"]  # одна коробка может идти на несколько позиций
    return d, errors


def bodies(d):
    """Тела сборки: [(деталь, тело)] и ошибки."""
    from build123d import import_step
    by_id, out, errors = {x["id"]: x for x in d["items"]}, [], []
    if not d.get("assembly"):
        return [], ["не указана сборка: поле assembly"]
    if not d["assembly"].is_file():
        return [], [f"нет файла сборки {d['assembly']}"]
    root = import_step(d["assembly"])
    for b in root.children or [root]:
        id_ = b.label if b.label in by_id else re.sub(r"-\d+$", "", b.label)   # составным телам STEP дописывает номер
        if id_ in by_id:
            out.append((by_id[id_], b))
        else:
            errors.append(f"в сборке есть тело «{b.label}», которого нет в составе")
    have = Counter(x["id"] for x, _ in out)
    for x in d["items"]:
        who, n = f"поз. {x['pos']} «{x['name']}»", have[x["id"]]
        if x.get("outside"):
            errors += [f"{who}: есть в сборке, убери outside"] * bool(n)
        elif n != x["count"]:
            errors.append(f"{who}: в сборке {n} шт., в составе {x['count']}" + ("" if n else ". Добавь тело или причину в outside"))
    return out, errors


def compare(d, placed, plan_path):
    """Ошибки и предупреждения по сборке, моделям деталей и плану печати."""
    from build123d import import_step
    errors, warnings, done = [], [], set()
    for x, b in placed:
        if x.get("step") and x["step"].is_file() and x["id"] not in done:
            done.add(x["id"])
            own = import_step(x["step"])
            if abs(own.volume - b.volume) > .002 * own.volume or abs(own.area - b.area) > .002 * own.area:
                errors.append(f"поз. {x['pos']} «{x['name']}»: тело в сборке отличается от {x['step'].name}, выгрузи их заново")
    boxes = [b.bounding_box() for _, b in placed]
    clash = {}
    for i, (x, a) in enumerate(placed):
        for j in range(i + 1, len(placed)):
            y, b = placed[j]
            if any(p >= q for p, q in zip(tuple(boxes[i].min) + tuple(boxes[j].min), tuple(boxes[j].max) + tuple(boxes[i].max))):
                continue
            common = a & b
            v = sum(s.volume for s in common.solids()) if common else 0
            if v > OVERLAP:
                key = (x["pos"], y["pos"])
                clash[key] = (x, y, max(v, clash.get(key, (0, 0, 0))[2]))
    for x, y, v in clash.values():
        why = [f"«{o['name']}»: {o['overlap']}" for o in (x, y) if o.get("overlap")]
        text = f"поз. {x['pos']} «{x['name']}» и поз. {y['pos']} «{y['name']}» пересекаются на {v:.2f} мм³"
        if why:
            warnings.append(f"{text}. Заявлено намеренным, {'; '.join(why)}")
        else:
            errors.append(f"{text}. Исправь зазор или объясни в overlap")
    if plan_path:
        printed = {}
        for p in json.loads(Path(plan_path).read_text(encoding="utf-8"))["parts"]:
            keys = {p.get("name"), *(Path(b["file"]).stem for b in p.get("bodies") or [p])}
            found = [x for x in d["items"] if {x["id"], x["name"]} & keys]
            name = p.get("name") or Path(p["file"]).stem
            if not found:
                errors.append(f"в плане печати есть «{name}», которого нет в составе")
            for x in found:
                if x["kind"] != "print":
                    errors.append(f"поз. {x['pos']} «{x['name']}» не печатается, убери её из плана печати")
                printed[x["id"]] = printed.get(x["id"], 0) + int(p.get("count", 1))
        for x in d["items"]:
            if x["kind"] == "print" and printed.get(x["id"], 0) != x["total"]:
                errors.append(f"поз. {x['pos']} «{x['name']}»: в плане печати {printed.get(x['id'], 0)} шт., нужно {x['total']}")
    return errors, warnings


def stop(errors):
    if errors:
        sys.exit("\n".join(f"ОШИБКА: {e}" for e in errors))


def check(path, plan=None):
    d, errors = read(path)
    placed, more = bodies(d)
    errors += more
    bad, warnings = compare(d, placed, plan)
    for w in warnings:
        print(f"ВНИМАНИЕ: {w}")
    for x in d["items"]:
        if x.get("outside"):
            print(f"ВНИМАНИЕ: поз. {x['pos']} «{x['name']}» нет в сборке: {x['outside']}")
        if x.get("stock") and x["have"] is None:
            print(f"ВНИМАНИЕ: поз. {x['pos']} «{x['name']}»: нужно {x.get('total')} шт., количество в наличии неизвестно")
        elif x.get("stock") and x["have"] < x["total"]:
            print(f"ВНИМАНИЕ: поз. {x['pos']} «{x['name']}»: в наличии {x['have']} шт. из {x['total']}, остальное докупить")
    stop(errors + bad)
    n = Counter(x["kind"] for x in d["items"])
    print("Состав в порядке. Позиций: " + ", ".join(f"{t} {n[k]}" for k, t in KINDS.items() if n[k]))


# --- сборочный чертёж ---
def camera(eye):
    import numpy as np
    e = np.array(eye, float) / np.linalg.norm(eye)
    right = np.cross((0, 0, 1), e)
    right /= np.linalg.norm(right)
    return np.array([right, np.cross(e, right), e])   # строки: вправо, вверх, к глазу


def triangles(shape):
    import numpy as np
    v, t = shape.tessellate(.1, .3)
    return np.array([tuple(p) for p in v])[np.array(t)]


def shade(ax, tris, colors, box, px=900):
    """Закрашенный вид с правильным перекрытием тел: буфер глубины по треугольникам."""
    import numpy as np
    from matplotlib.colors import to_rgb
    (x0, x1), (y0, y1) = box
    k = px / max(x1 - x0, y1 - y0)
    w, h = int((x1 - x0) * k) + 1, int((y1 - y0) * k) + 1
    img, depth, owner = np.ones((h, w, 4)), np.full((h, w), -np.inf), np.full((h, w), -1)
    img[..., 3] = 0
    for n, (tt, color) in enumerate(zip(tris, colors)):
        rgb = np.array(to_rgb(color))
        for t in tt:
            p = (t[:, :2] - (x0, y0)) * k
            nrm = np.cross(t[1] - t[0], t[2] - t[0])
            size = np.linalg.norm(nrm)
            if size < 1e-12:
                continue
            a, b = np.floor(p.min(0)).astype(int), np.ceil(p.max(0)).astype(int) + 1
            gx, gy = np.meshgrid(np.arange(max(a[0], 0), min(b[0], w)), np.arange(max(a[1], 0), min(b[1], h)))
            den = (p[1, 1] - p[2, 1]) * (p[0, 0] - p[2, 0]) + (p[2, 0] - p[1, 0]) * (p[0, 1] - p[2, 1])
            if abs(den) < 1e-9 or not gx.size:
                continue
            u = ((p[1, 1] - p[2, 1]) * (gx - p[2, 0]) + (p[2, 0] - p[1, 0]) * (gy - p[2, 1])) / den
            v = ((p[2, 1] - p[0, 1]) * (gx - p[2, 0]) + (p[0, 0] - p[2, 0]) * (gy - p[2, 1])) / den
            z = u * t[0, 2] + v * t[1, 2] + (1 - u - v) * t[2, 2]
            ok = (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6) & (z > depth[gy, gx])
            depth[gy[ok], gx[ok]], owner[gy[ok], gx[ok]] = z[ok], n
            light = .62 + .38 * abs(np.dot(nrm / size, (-.35, .5, .79)))
            img[gy[ok], gx[ok]] = [*np.clip(rgb * light + .12, 0, 1), 1]
    ax.imshow(img, extent=(x0, x0 + w / k, y0, y0 + h / k), origin="lower", interpolation="bilinear", zorder=0)

    def seen(n):
        """Точка внутри самого широкого видимого места детали или None."""
        from scipy.ndimage import distance_transform_edt
        inside = np.pad(owner == n, 1)
        dist = distance_transform_edt(inside)[1:-1, 1:-1]
        if dist.max() < 1.5:
            return None
        y, x = np.unravel_index(dist.argmax(), dist.shape)
        return np.array([x0 + x / k, y0 + y / k])
    return seen


def balloons(ax, anchors, box):
    """Номера позиций по бокам вида; anchors: [(деталь, точка)]."""
    (x0, x1), (y0, y1) = box
    mid, r = (x0 + x1) / 2, (x1 - x0)
    for left in (True, False):
        side = sorted((a for a in anchors if (a[1][0] < mid) == left), key=lambda a: a[1][1])
        gap, y = .11 * (y1 - y0), None
        ys = []
        for _, p in side:
            y = p[1] if y is None else max(p[1], y + gap)
            ys.append(y)
        extra = max(0, ys[-1] - (y1 - gap / 2)) if ys else 0
        for (x, p), y in zip(side, ys):
            bx = x0 + .03 * r if left else x1 - .03 * r
            ax.plot([p[0], bx], [p[1], y - extra], color="#111827", lw=.7, zorder=5)
            ax.plot(*p, "o", ms=2.5, color="#111827", zorder=6)
            ax.text(bx, y - extra, str(x["pos"]), fontsize=9, weight="bold", ha="center", va="center", zorder=7,
                    bbox=dict(boxstyle="circle,pad=.35", fc=FILL[x["kind"]][0], ec="#111827", lw=.8))


def describe(x):
    return ", ".join(filter(None, [x.get("spec"), x.get("material")]))


def assembly(path, out):
    import numpy as np
    import sheet as sh
    from build123d import Compound, Pos
    from matplotlib import pyplot as plt
    d, errors = read(path)
    placed, more = bodies(d)
    stop(errors + more)
    look = d.get("sheet", {})
    eye = look.get("iso", (1, -1, .9))
    cam = camera(eye)
    cells = [("Сборка", [b for _, b in placed])]
    if look.get("section"):
        cells.append(("section", look["section"]))
    if any(x.get("explode") for x, _ in placed):
        cells.append(("Порядок сборки", [Pos(*x.get("explode", (0, 0, 0))) * b for x, b in placed]))
    rows = d["items"]
    table = 6.2 * (len(rows) + 1)
    H = max(210, 118 + table + 28)
    fig = plt.figure(figsize=(297 / 25.4, H / 25.4))
    w, h = .94 / len(cells), 1 - (18 + table + 16) / H
    base, shown, pages = (table + 16) / H, set(), len(cells)
    for i, (head, what) in enumerate(cells):
        ax = fig.add_axes([.03 + i * w, base, w, h - .035])
        ax.set_aspect("equal"), ax.axis("off")
        anchors, first = [], {}
        if head == "section":
            whole = Compound(children=[b for _, b in placed])
            bb = whole.bounding_box()
            lo, hi = np.array(tuple(bb.min)), np.array(tuple(bb.max))
            c, r, a = (lo + hi) / 2, float(np.linalg.norm(hi - lo)), sh.AX.index(what["axis"].lower())
            at = float(what.get("at", c[a]))
            _, up_eye, up, hax, vax = sh.VIEWS[("right", "front", "top")[a]]
            to2d = lambda p: np.array([hax[1] * p[hax[0]], vax[1] * p[vax[0]]])
            parts = []
            for x, b in placed:
                body, faces = sh.cut_body(b, a, at, c, r)
                if body is not None and body.solids():
                    parts += body.solids()
                fc, ht = FILL[x["kind"]]
                for f in faces:
                    sh.hatch(ax, f, to2d, fc=fc, hatch=ht)
                if faces and x["id"] not in first:
                    t = max((triangles(f) for f in faces), key=lambda t: np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1).max())
                    size = np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1)
                    first[x["id"]] = (x, to2d(t[size.argmax()].mean(0)))
            if not first:
                sys.exit(f"ОШИБКА: разрез {what['axis'].upper()} = {sh.num(at)} не проходит через детали")
            vis, _ = sh.project(Compound(children=parts), up_eye, up, c, r)
            sh.lines(ax, vis, off=to2d(c), color=sh.INK, lw=.8)
            p2, q2 = np.minimum(to2d(lo), to2d(hi)), np.maximum(to2d(lo), to2d(hi))
            head = f"Разрез, {what['axis'].upper()} = {sh.num(at)}"
        else:
            tris = [triangles(b) @ cam.T for b in what]
            pts = np.concatenate([t.reshape(-1, 3) for t in tris])
            p2, q2 = pts.min(0)[:2], pts.max(0)[:2]
        m, size = (p2 + q2) / 2, q2 - p2
        k = max(size[0] * 1.38 / (w * 297), size[1] * 1.12 / ((h - .035) * H))
        half = np.array([w * 297, (h - .035) * H]) * k / 2
        box = [(m[0] - half[0], m[0] + half[0]), (m[1] - half[1], m[1] + half[1])]
        if not head.startswith("Разрез"):
            seen = shade(ax, tris, [FILL[x["kind"]][0] for x, _ in placed], box)
            whole = Compound(children=[b.moved(sh.Location()) for b in what])
            bb = whole.bounding_box()
            c = (np.array(tuple(bb.min)) + np.array(tuple(bb.max))) / 2
            vis, _ = sh.project(whole, eye, (0, 0, 1), c, float(np.linalg.norm(tuple(bb.size))))
            sh.lines(ax, vis, off=(cam @ c)[:2], color=sh.INK, lw=.6)
            if pages == 1 or head != "Сборка":
                for n, (x, _) in enumerate(placed):
                    p = seen(n) if x["id"] not in first else None
                    if p is not None:
                        first[x["id"]] = (x, p)
        anchors = list(first.values())
        shown |= set(first)
        balloons(ax, anchors, box)
        ax.set_xlim(*box[0]), ax.set_ylim(*box[1])
        ax.set_title(head, fontsize=9, weight="bold", pad=3)
    # таблица состава
    cols = [(.03, "Поз."), (.075, "Наименование"), (.36, "Вид"), (.47, "Обозначение, материал"), (.80, "На изделие"), (.89, "Всего")]
    y = (table + 9) / H
    for x0, t in cols:
        fig.text(x0, y, t, fontsize=8.5, weight="bold", va="center")
    for x in rows:
        y -= 6.2 / H
        fig.add_artist(plt.Line2D([.03, .97], [y + 3.1 / H] * 2, color="#d1d5db", lw=.6))
        note = " (нет на виде)" if x.get("outside") else ""
        for (x0, _), t, n in zip(cols, (x["pos"], x["name"] + note, KINDS[x["kind"]], describe(x), x["count"], x["total"]), (9, 52, 20, 60, 9, 9)):
            t = str(t)
            fig.text(x0, y, t if len(t) <= n else t[:n - 1] + "…", fontsize=8.5, va="center",
                     bbox=dict(fc=FILL[x["kind"]][0], ec="none", pad=1.5) if x0 == .36 else None)
    fig.text(.03, 1 - 9 / H, f"{d.get('title', '')}: сборка", fontsize=15, weight="bold", va="center")
    fig.text(.97, 1 - 9 / H, f"Для согласования, версия {look.get('version', '1')}", fontsize=10, color="#b91c1c", ha="right", va="center")
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(out / f"assembly.{ext}", dpi=170)
    print(f"Готово: {out / 'assembly'}.pdf, .png")
    for x in rows:
        if x["id"] not in shown and not x.get("outside"):
            print(f"ВНИМАНИЕ: поз. {x['pos']} «{x['name']}» нигде не видна. Добавь explode или другой разрез")


# --- задание мастеру ---
def tasks(path, out):
    import sheet as sh
    from build123d import GeomType, import_step
    d, errors = read(path)
    stop(errors)
    items = [x for x in d["items"] if x["kind"] == "make"]
    if not items:
        sys.exit("В составе нет деталей на изготовление (kind: make)")
    for x in items:
        folder = Path(out) / x["id"]
        shutil.rmtree(folder, ignore_errors=True)     # в папке мастеру не должно остаться файлов прошлой версии
        folder.mkdir(parents=True)
        step = folder / f"{x['id']}.step"
        shutil.copyfile(x["step"], step)
        rows = [("Количество", f"{x['total']} шт."), ("Материал", x["material"]), ("Обработка", x["process"]),
                ("Общие допуски", f"{x['general_tolerance']}, для размеров без указанного допуска")]
        rows += [(t, x[k]) for k, t in (("roughness", "Шероховатость"), ("finish", "Покрытие, кромки"), ("fit", "Сопряжение")) if x.get(k)]
        rows += [("Требования" if not i else "", t) for i, t in enumerate(x.get("requirements", []))]
        dims = sh.main(step, folder, x["drawing"], {"head": "Задание на изготовление", "rows": rows})
        who = f"поз. {x['pos']} «{x['name']}»"
        if not any(v["tol"] for v in dims):
            print(f"ВНИМАНИЕ: {who}: ни у одного размера нет допуска, посадка останется на усмотрение мастера")
        for k, t in (("roughness", "шероховатость"), ("finish", "покрытие и кромки")):
            if not x.get(k):
                print(f"ВНИМАНИЕ: {who}: не указано {k} ({t})")
        real = {round(2 * f.radius, 2) for f in import_step(step).faces().filter_by(GeomType.CYLINDER)
                if any(e.geom_type == GeomType.CIRCLE and e.is_closed for e in f.edges())}
        lost = sorted(v for v in real if not any(s["dia"] and abs(s["value"] - v) < .02 for s in dims))
        if lost:
            print(f"ВНИМАНИЕ: {who}: на листе нет диаметров {', '.join('Ø' + sh.num(v) for v in lost)}")


if __name__ == "__main__":
    commands = {"check": (check, 1, 2), "assembly": (assembly, 2, 2), "tasks": (tasks, 2, 2)}
    f, least, most = commands.get(sys.argv[1] if len(sys.argv) > 1 else "", (None, 0, 0))
    if not f or not least <= len(sys.argv) - 2 <= most:
        sys.exit(__doc__)
    f(*sys.argv[2:])
