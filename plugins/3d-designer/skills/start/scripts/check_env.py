#!/usr/bin/env python3
"""Проверяет среду делом: пробная деталь, расчёт балки, правка сетки, рендер, профили принтеров.

  check_env.py            все проверки, код выхода 1, если что-то не работает
  check_env.py --quick    только наличие библиотек и программ, около секунды
"""
import argparse, importlib.util, shutil, subprocess, sys, tempfile, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ALL, ENG, ART = "все режимы", "инженерный и смешанный", "художественный и смешанный"


def part(d):
    from build123d import Box, Hole, BuildPart, export_step, export_stl, import_step
    with BuildPart() as p:
        Box(40, 20, 5)
        Hole(3)
    export_step(p.part, str(d / "a.step"))
    export_stl(p.part, str(d / "a.stl"))
    volume = import_step(str(d / "a.step")).volume
    assert abs(volume - (4000 - 3.14159265 * 9 * 5)) < 0.1, f"объём {volume}"
    import networkx, openpyxl, scipy, trimesh  # noqa: F401
    from matplotlib import pyplot as plt
    plt.switch_backend("Agg")
    plt.savefig(d / "a.png")
    assert trimesh.load(d / "a.stl").is_watertight, "STL не замкнут"
    return "STEP и STL записаны и прочитаны"


def strength(d):
    """Консольная балка 100×10×10 мм, 10 Н на конце: сравнить с формулой."""
    import gmsh
    gmsh.initialize(interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.model.occ.addBox(0, 0, 0, 100, 10, 10)
    gmsh.model.occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 5)
    gmsh.option.setNumber("Mesh.ElementOrder", 2)
    gmsh.model.mesh.generate(3)
    tags, xyz, _ = gmsh.model.mesh.getNodes()
    xyz = xyz.reshape(-1, 3)
    elements, nodes = gmsh.model.mesh.getElementsByType(11)
    nodes = nodes.reshape(-1, 10)[:, [0, 1, 2, 3, 4, 5, 6, 7, 9, 8]]   # порядок узлов C3D10 в CalculiX
    gmsh.finalize()
    end = [int(t) for t, x in zip(tags, xyz) if x[0] > 100 - 1e-6]
    root = [int(t) for t, x in zip(tags, xyz) if x[0] < 1e-6]
    lines = ["*NODE", *(f"{int(t)},{x[0]:.6f},{x[1]:.6f},{x[2]:.6f}" for t, x in zip(tags, xyz)),
             "*ELEMENT,TYPE=C3D10,ELSET=E", *(f"{int(e)}," + ",".join(map(str, map(int, n))) for e, n in zip(elements, nodes)),
             "*NSET,NSET=ROOT", *(f"{n}," for n in root), "*NSET,NSET=END", *(f"{n}," for n in end),
             "*MATERIAL,NAME=M", "*ELASTIC", "2000,0.38", "*SOLID SECTION,ELSET=E,MATERIAL=M", "*STEP", "*STATIC",
             "*BOUNDARY", "ROOT,1,3", "*CLOAD", f"END,3,{-10 / len(end)}", "*NODE PRINT,NSET=END", "U", "*END STEP"]
    (d / "beam.inp").write_text("\n".join(lines) + "\n")
    subprocess.run(["ccx", "beam"], cwd=d, check=True, capture_output=True)
    rows = [r.split() for r in (d / "beam.dat").read_text().splitlines()]
    got = -sum(float(r[3]) for r in rows if len(r) == 4 and r[0].isdigit()) / len(end)
    want = 10 * 100**3 / (3 * 2000 * 10**4 / 12)
    assert abs(got / want - 1) < 0.05, f"прогиб {got:.3f} мм, по формуле {want:.3f}"
    return f"прогиб балки {got:.2f} мм, по формуле {want:.2f}"


def mesh(d):
    import pymeshlab
    import rtree, skimage  # noqa: F401
    import trimesh
    ball = trimesh.creation.icosphere(4, 10)
    cut = trimesh.boolean.difference([ball, trimesh.creation.cylinder(3, 30)], engine="manifold")
    assert cut.is_watertight, "после выреза сетка не замкнута"
    import manifold3d
    assert hasattr(manifold3d.Manifold, "ray_cast"), "manifold3d устарел, нужна версия 4 или новее"
    ball.update_faces([i > 5 for i in range(len(ball.faces))])
    assert not ball.is_watertight
    ms = pymeshlab.MeshSet()
    ms.add_mesh(pymeshlab.Mesh(ball.vertices, ball.faces))
    ms.meshing_close_holes(maxholesize=100)
    fixed = ms.current_mesh()
    assert trimesh.Trimesh(fixed.vertex_matrix(), fixed.face_matrix()).is_watertight, "дыра не закрылась"
    return "вырез и ремонт дыры"


def render(d):
    import bpy
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    bpy.ops.mesh.primitive_monkey_add()
    camera = bpy.data.objects.new("c", bpy.data.cameras.new("c"))
    camera.location, camera.rotation_euler = (0, -5, 0), (1.5708, 0, 0)
    light = bpy.data.objects.new("l", bpy.data.lights.new("l", "SUN"))
    light.rotation_euler = (0.8, 0, 0.5)
    for o in (camera, light):
        scene.collection.objects.link(o)
    scene.camera = camera
    scene.render.engine, scene.cycles.device, scene.cycles.samples = "CYCLES", "CPU", 4
    scene.render.resolution_x = scene.render.resolution_y = 128
    scene.render.filepath = str(d / "r.png")
    bpy.ops.render.render(write_still=True)
    from matplotlib.image import imread
    picture = imread(d / "r.png")[..., :3]
    assert picture.max() - picture.min() > 0.2, "кадр пустой"
    return f"Blender {bpy.app.version_string}, кадр на процессоре"


def profiles(d):
    script = Path(__file__).resolve().parents[2] / "print-project/scripts/profiles.py"
    r = subprocess.run([sys.executable, str(script), "presets", "P1S", "0.4"], capture_output=True, text=True)
    assert r.returncode == 0 and "PLA" in r.stdout, (r.stderr or r.stdout).strip()[-200:]
    return "профили Bambu Studio загружаются с GitHub"


CHECKS = {
    "part": ("Деталь и чертёж", ALL, part, ["build123d", "trimesh", "scipy", "networkx", "matplotlib", "openpyxl"], []),
    "profiles": ("Профили принтеров", ALL, profiles, [], []),
    "strength": ("Расчёт прочности", ENG, strength, ["gmsh"], ["ccx"]),
    "mesh": ("Правка сетки", ART, mesh, ["trimesh", "manifold3d", "pymeshlab", "skimage", "rtree"], []),
    "render": ("Рендер", ART, render, ["bpy", "matplotlib"], []),
}


def missing(modules, programs):
    return [m for m in modules if importlib.util.find_spec(m) is None] + [p for p in programs if not shutil.which(p)]


def node():
    try:
        version = subprocess.run(["node", "--version"], capture_output=True, text=True).stdout.strip()
        return int(version.lstrip("v").split(".")[0]) >= 22, version
    except (OSError, ValueError):
        return False, "нет"


def check(name, quick):
    title, modes, _, modules, programs = CHECKS[name]
    lack, start = missing(modules, programs), time.time()
    if lack:
        return False, title, modes, "не установлено: " + ", ".join(lack)
    if quick:
        return True, title, modes, "установлено"
    # Отдельный процесс: сбой внутри библиотеки не роняет остальные проверки.
    try:
        r = subprocess.run([sys.executable, __file__, "--one", name], capture_output=True, text=True, timeout=300)
    except subprocess.TimeoutExpired:
        return False, title, modes, "не закончилось за 5 минут"
    lines = (r.stdout if r.returncode == 0 else r.stderr or r.stdout).strip().splitlines() or [f"код {r.returncode}"]
    return r.returncode == 0, title, modes, f"{lines[-1]} ({time.time() - start:.0f} с)"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--one", choices=CHECKS, help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.one:
        with tempfile.TemporaryDirectory() as d:
            print(CHECKS[a.one][2](Path(d)))
        return
    with ThreadPoolExecutor(2) as pool:
        rows = list(pool.map(lambda n: check(n, a.quick), CHECKS))
    ok, version = node()
    rows.append((ok, "Node.js для 3D Builds", ALL, version if ok else f"нужна версия 22 или новее, сейчас {version}"))
    for good, title, modes, text in rows:
        print(f"{'ОК    ' if good else 'ОШИБКА'} {title}: {text}" + ("" if good else f". Затронуто: {modes}"))
    if not all(r[0] for r in rows):
        sys.exit("Среда готова не полностью. Скрипт установки: environment/setup.sh в репозитории плагина")
    print("Среда готова")


if __name__ == "__main__":
    main()
