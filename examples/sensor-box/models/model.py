from pathlib import Path
from build123d import *
OUT = Path(__file__).parent
L,W,H,T,R=90,60,30,2.4,6
with BuildPart() as b:
    with BuildSketch(): RectangleRounded(L,W,R)
    extrude(amount=H)
    with BuildSketch(Plane.XY.offset(T)): RectangleRounded(L-2*T,W-2*T,R-T)
    extrude(amount=H,mode=Mode.SUBTRACT)
    with BuildSketch(Plane.XY.offset(T)):
        with GridLocations(L-2*T-7,W-2*T-7,2,2): Circle(4.0)
    extrude(amount=H-T-3)
    with BuildSketch(Plane.XY.offset(H)):
        with GridLocations(L-2*T-7,W-2*T-7,2,2): Circle(1.3)
    extrude(amount=-15,mode=Mode.SUBTRACT)
    with BuildSketch(Plane.YZ.offset(L/2)):
        with Locations((0,14)): SlotOverall(14,7)
    extrude(amount=-T*2,mode=Mode.SUBTRACT)
with BuildPart() as l:
    with BuildSketch(): RectangleRounded(L,W,R)
    extrude(amount=T)
    with BuildSketch(Plane.XY.offset(T)): RectangleRounded(L-2*T-.4,W-2*T-.4,R-T)
    extrude(amount=2.8)
    with BuildSketch():
        with GridLocations(L-2*T-7,W-2*T-7,2,2): Circle(1.7)
    extrude(amount=10,mode=Mode.SUBTRACT)
for n,p in(("korpus",b.part),("kryshka",l.part)):
    print(n,p.bounding_box().size,p.is_valid,len(p.solids()))
    export_step(p,f"{OUT}/{n}.step"); export_stl(p,f"{OUT}/{n}.stl",tolerance=.03,angular_tolerance=.15)
