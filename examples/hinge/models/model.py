"""Кронштейн с рычагом: печатные детали, точёная втулка, покупной штифт и анкеры."""
from pathlib import Path
from build123d import *
OUT = Path(__file__).parent

PIN_D, PIN_L = 8, 35            # штифт ISO 2338
BUSH_D, FLANGE_D, FLANGE_T = 14, 18, 2
EAR_IN, EAR_T, AXIS_Z = 10, 7.5, 26   # половина просвета между ушами, толщина уха, высота оси
SIDE_GAP = 0.3                  # зазор рычага и втулки у каждого уха
LEVER_W = 2 * (EAR_IN - SIDE_GAP) - FLANGE_T
ANCHOR_D, ANCHOR_X = 6, 32
Y0 = -EAR_IN + SIDE_GAP         # торец фланца втулки

along_y = lambda y: Plane((0, y, AXIS_Z), x_dir=(1, 0, 0), z_dir=(0, 1, 0))

base = Pos(0, 0, 3) * Box(84, 50, 6)
for y in (-EAR_IN - EAR_T, EAR_IN):
    ear = Pos(0, y + EAR_T / 2, AXIS_Z / 2 + 1) * Box(24, EAR_T, AXIS_Z - 2) + along_y(y) * extrude(Circle(12), EAR_T)
    base += ear
base -= along_y(-30) * extrude(Circle(PIN_D / 2), 60)
for x in (-ANCHOR_X, ANCHOR_X):
    base -= Pos(x, 0, 3) * Cylinder(ANCHOR_D / 2 + .3, 20)

lever = along_y(Y0 + FLANGE_T) * extrude(Circle(13), LEVER_W) + Pos(45, Y0 + FLANGE_T + LEVER_W / 2, AXIS_Z) * Box(90, LEVER_W, 12)
lever -= along_y(-30) * extrude(Circle(BUSH_D / 2), 60)

bush = Pos(0, 0, FLANGE_T / 2) * Cylinder(FLANGE_D / 2, FLANGE_T) + Pos(0, 0, FLANGE_T + LEVER_W / 2) * Cylinder(BUSH_D / 2, LEVER_W)
bush -= Cylinder(PIN_D / 2, 100)
bush = chamfer(bush.edges().filter_by(GeomType.CIRCLE).group_by(Axis.Z)[-1].sort_by(Edge.radius)[-1], .5)   # заход в рычаг
pin = Cylinder(PIN_D / 2, PIN_L)
anchor = Pos(0, 0, -15) * Cylinder(ANCHOR_D / 2, 60) + Pos(0, 0, 6.8) * (Cylinder(6, 1.6) - Cylinder(ANCHOR_D / 2, 9)) \
    + Pos(0, 0, 7.6) * extrude(RegularPolygon(5.77, 6), 5)

# В печать рычаг ложится боком, втулка в задании стоит вдоль X, как в станке.
export_stl(base, f"{OUT}/base.stl", tolerance=.03, angular_tolerance=.15)
export_stl(Rot(-90, 0, 0) * lever, f"{OUT}/lever.stl", tolerance=.03, angular_tolerance=.15)
for name, p in (("base", base), ("lever", lever), ("bush", Rot(0, 90, 0) * bush)):
    export_step(p, f"{OUT}/{name}.step")

placed = [("base", base), ("lever", lever), ("bush", along_y(Y0).location * bush), ("pin", along_y(0).location * pin),
          ("anchor", Pos(-ANCHOR_X, 0, 0) * anchor), ("anchor", Pos(ANCHOR_X, 0, 0) * anchor)]
for name, p in placed:
    assert p.is_valid and len(p.solids()) == 1, name
    p.label = name                # метка тела равна id в docs/parts.json
export_step(Compound(label="assembly", children=[p for _, p in placed]), f"{OUT}/assembly.step")
