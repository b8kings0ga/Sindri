"""One-piece, open-top 21700 cradle; all contact hardware is external to CAD."""
from build123d import Align, Box, Color, Cone, Cylinder, Location, RegularPolygon, Torus, extrude
from cadpy.assembly import AssemblyHelper


def axial_cylinder(radius, length, x, y, z):
    return Cylinder(radius, length, rotation=(0, 90, 0), align=(Align.CENTER, Align.CENTER, Align.MIN)).moved(Location((x, y, z)))


def hex_part(length, x, y, z):
    shape = extrude(RegularPolygon(5 / (3 ** 0.5), 6), amount=length)
    return shape.moved(Location((x, y, z), (0, 90, 0)))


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
    # Nominal envelopes for installation review only, not supplier CAD or printable parts.
    for index, y in enumerate((axis_y, axis_y + 44)):
        prefix = "slot-" + str(index + 1)
        assembly.add(axial_cylinder(10.65, 70.6, 9.5, y, axis_z), prefix + "-cell", color=Color(0.16, 0.57, 0.28))
        assembly.add(axial_cylinder(4.5, 0.12, 9.5, y, axis_z), prefix + "-positive-pad", color=Color(0.76, 0.77, 0.79))
        for name, x in (("fixed-contact", 3.5), ("moving-contact", 80.1)):
            metal = hex_part(6, x, y, axis_z) - axial_cylinder(1.25, 8, x - 1, y, axis_z)
            assembly.add(metal, prefix + "-" + name, color=Color(0.81, 0.63, 0.22))
        assembly.add(hex_part(2.4, 86.1, y, axis_z) - axial_cylinder(1.25, 4, 85.5, y, axis_z), prefix + "-contact-locknut", color=Color(0.68, 0.69, 0.71))
        spring = None
        for turn in range(5):
            ring = Torus(2.25, 0.25, rotation=(0, 90, 0)).moved(Location((88.75 + turn * 1.375, y, axis_z)))
            spring = ring if spring is None else spring + ring
        assembly.add(spring, prefix + "-spring-symbol", color=Color(0.56, 0.58, 0.62))
        for name, shaft_x, shaft_length, head_x in (("positive-screw", -1.3, 8, -3.3), ("negative-screw", 82.1, 20, 102.1)):
            screw = axial_cylinder(1.5, shaft_length, shaft_x, y, axis_z) + axial_cylinder(2.75, 2, head_x, y, axis_z)
            assembly.add(screw, prefix + "-" + name, color=Color(0.63, 0.65, 0.69))
        for name, x in (("positive-terminal", -1.3), ("negative-terminal", 100.8)):
            terminal = axial_cylinder(3.5, 1.3, x, y, axis_z) - axial_cylinder(1.7, 2, x - 0.2, y, axis_z)
            assembly.add(terminal, prefix + "-" + name, color=Color(0.75, 0.43, 0.20))
        assembly.add(axial_cylinder(0.9, 12, -15.3, y, axis_z), prefix + "-positive-wire-symbol", color=Color(0.8, 0.06, 0.04))
        assembly.add(axial_cylinder(0.9, 12, 104.1, y, axis_z), prefix + "-negative-wire-symbol", color=Color(0.08, 0.08, 0.09))
    for x in (24, 72):
        for y in (32.5, 40.5):
            screw = Cylinder(1.5, 10, align=(Align.CENTER, Align.CENTER, Align.MIN)).moved(Location((x, y, 0)))
            screw += Cone(3, 1.5, 1.5, align=(Align.CENTER, Align.CENTER, Align.MIN)).moved(Location((x, y, 0)))
            assembly.add(screw, "join-screw-" + str(x) + "-" + str(int(y * 10)), color=Color(0.65, 0.66, 0.7))
            nut = extrude(RegularPolygon(5.5 / (3 ** 0.5), 6), amount=2.4).moved(Location((x, y, 6.2)))
            nut -= Cylinder(1.25, 4, align=(Align.CENTER, Align.CENTER, Align.MIN)).moved(Location((x, y, 5.5)))
            assembly.add(nut, "join-nut-" + str(x) + "-" + str(int(y * 10)), color=Color(0.65, 0.66, 0.7))
    return assembly.build()
