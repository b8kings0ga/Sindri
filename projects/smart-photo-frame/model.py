"""Parametric, semantically labelled printable parts for the smart photo frame."""

from build123d import Align, Box, Color, Location
from cadpy.assembly import AssemblyHelper


WALL_MM = 2.4
BASE_MM = 2.4


def _at(shape, x, y):
    return shape.moved(Location((x, y, 0)))


def _open_shell(width, depth, height, *, vented=False):
    outer = Box(width, depth, height, align=(Align.MIN, Align.MIN, Align.MIN))
    cavity = Box(
        width - 2 * WALL_MM,
        depth - 2 * WALL_MM,
        height,
        align=(Align.MIN, Align.MIN, Align.MIN),
    ).moved(Location((WALL_MM, WALL_MM, BASE_MM)))
    shell = outer - cavity
    if vented:
        pitch = (width - 20) / 5
        for index in range(6):
            vent = Box(5, WALL_MM + 2, 10, align=(Align.MIN, Align.MIN, Align.MIN))
            shell -= vent.moved(Location((8 + index * pitch, depth - WALL_MM - 1, 8)))
        exit_cut = Box(20, WALL_MM + 2, 11, align=(Align.MIN, Align.MIN, Align.MIN))
        shell -= exit_cut.moved(Location(((width - 20) / 2, -1, 5)))
    return shell


def _stand(width, depth, height, thickness, upright_slot_width):
    base = Box(width, depth, thickness, align=(Align.MIN, Align.MIN, Align.MIN))
    upright = Box(width, thickness, height, align=(Align.MIN, Align.MIN, Align.MIN))
    result = base + upright
    slot = Box(
        upright_slot_width,
        thickness + 2,
        8,
        align=(Align.MIN, Align.MIN, Align.MIN),
    ).moved(Location(((width - upright_slot_width) / 2, -1, height * 0.68)))
    result -= slot
    for x in (width * 0.24, width * 0.76):
        base_slot = Box(6, 20, thickness + 2, align=(Align.CENTER, Align.MIN, Align.MIN))
        result -= base_slot.moved(Location((x, depth * 0.36, -1)))
    return result


def gen_step(params):
    assembly = AssemblyHelper("smart-photo-frame-print-kit")
    controller = _open_shell(
        params["controller_width_mm"] + 16,
        params["controller_depth_mm"] + 16,
        params["controller_shell_height_mm"],
        vented=True,
    )
    landscape = _stand(
        params["landscape_stand_width_mm"],
        params["landscape_stand_depth_mm"],
        params["landscape_stand_height_mm"],
        params["stand_thickness_mm"],
        80,
    )
    portrait = _stand(
        params["portrait_stand_width_mm"],
        params["portrait_stand_depth_mm"],
        params["portrait_stand_height_mm"],
        params["stand_thickness_mm"],
        60,
    )
    assembly.add(_at(controller, 0, 0), "controller-pod", color=Color(0.18, 0.36, 0.52))
    assembly.add(_at(landscape, 100, 0), "landscape-stand", color=Color(0.30, 0.34, 0.38))
    assembly.add(_at(portrait, 260, 0), "portrait-stand", color=Color(0.30, 0.34, 0.38))
    return assembly.build()
