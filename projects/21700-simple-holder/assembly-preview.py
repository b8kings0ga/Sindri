"""One-piece, open-top 21700 cradle; all contact hardware is external to CAD."""
from build123d import Align, Box, Color, Cone, Cylinder, Location
from cadpy.assembly import AssemblyHelper


def gen_step(params):
    length = params["length_mm"]
    width = params["width_mm"]
    floor = params["floor_mm"]
    wall = params["wall_mm"]
    height = params["end_height_mm"]
    axis_y = width / 2
    axis_z = params["contact_axis_z_mm"]

    body = Box(length, width, floor, align=(Align.MIN, Align.MIN, Align.MIN))
    body += Box(length, wall, params["side_height_mm"] - floor, align=(Align.MIN, Align.MIN, Align.MIN)).moved(Location((0, 0, floor)))
    body += Box(length, wall, params["side_height_mm"] - floor, align=(Align.MIN, Align.MIN, Align.MIN)).moved(Location((0, width - wall, floor)))
    for x in (0, length - wall):
        body += Box(wall, width, height - floor, align=(Align.MIN, Align.MIN, Align.MIN)).moved(Location((x, 0, floor)))
        hole = Cylinder(params["screw_hole_mm"] / 2, wall + 2, rotation=(0, 90, 0), align=(Align.CENTER, Align.CENTER, Align.MIN))
        body -= hole.moved(Location((x - 1, axis_y, axis_z)))

    # Keep solid contact walls, side rails and three cell-supporting cross ribs.
    for x in (16, 56):
        window = Box(26, width - 10, floor + 2, align=(Align.MIN, Align.MIN, Align.MIN))
        body -= window.moved(Location((x, 5, -1)))
        for y in (-1, width - wall - 1):
            side_window = Box(26, wall + 2, 7, align=(Align.MIN, Align.MIN, Align.MIN))
            body -= side_window.moved(Location((x, y, 7)))

    # Low external mounting ears allow the cell to be lifted from either side.
    for x in (24, 72):
        for y in (-7, width):
            body += Box(10, 7, floor, align=(Align.CENTER, Align.MIN, Align.MIN)).moved(Location((x, y, 0)))
            mounting = Cylinder(1.7, floor + 2, align=(Align.CENTER, Align.CENTER, Align.MIN))
            body -= mounting.moved(Location((x, y + 3.5, -1)))
            # DIN 965 M3 countersunk heads sit flush below the feet.
            countersink = Cone(3.2, 1.7, 1.5, align=(Align.CENTER, Align.CENTER, Align.MIN))
            body -= countersink.moved(Location((x, y + 3.5, 0)))

    assembly = AssemblyHelper("21700-simple-holder")
    assembly.add(body, "cradle", color=Color(0.2, 0.38, 0.48))
    # Two identical bridge plates join a neighbour at a 44 mm centre pitch.
    for x, label in ((24, "link-front"), (72, "link-rear")):
        link = Box(10, 15, 3, align=(Align.CENTER, Align.CENTER, Align.MIN))
        for y in (-4, 4):
            link -= Cylinder(1.7, 5, align=(Align.CENTER, Align.CENTER, Align.MIN)).moved(Location((0, y, -1)))
        assembly.add(link.moved(Location((x, 36.5, floor))), label, color=Color(0.75, 0.44, 0.16))
    assembly.add(body.moved(Location((0, 44, 0))), "cradle-neighbour", color=Color(0.2, 0.38, 0.48))
    return assembly.build()
