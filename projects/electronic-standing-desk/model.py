"""Non-load-bearing parametric printed parts for the electronic standing desk."""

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
    result = outer - cavity
    if vented:
        for index in range(5):
            vent = Box(5, WALL_MM + 2, min(22, height - 8), align=(Align.MIN, Align.MIN, Align.MIN))
            result -= vent.moved(Location((12 + index * 10, depth - WALL_MM - 1, 6)))
        exit_cut = Box(20, WALL_MM + 2, min(16, height - 5), align=(Align.MIN, Align.MIN, Align.MIN))
        result -= exit_cut.moved(Location(((width - 20) / 2, -1, 5)))
    return result


def _angle_bracket(width, depth, height):
    base = Box(width, depth, 3.2, align=(Align.MIN, Align.MIN, Align.MIN))
    upright = Box(width, 3.2, height, align=(Align.MIN, Align.MIN, Align.MIN))
    result = base + upright
    upright_slot = Box(20, 5.2, 7, align=(Align.MIN, Align.MIN, Align.MIN))
    result -= upright_slot.moved(Location(((width - 20) / 2, -1, max(6, height * 0.46))))
    for x in (width * 0.25, width * 0.75):
        base_slot = Box(5, 12, 5.2, align=(Align.CENTER, Align.MIN, Align.MIN))
        result -= base_slot.moved(Location((x, (depth - 12) / 2, -1)))
    return result


def _cable_clip(width, depth, height):
    outer = Box(width, depth, height, align=(Align.MIN, Align.MIN, Align.MIN))
    channel = Box(16, depth + 2, 12, align=(Align.MIN, Align.MIN, Align.MIN))
    relief = Box(7, depth + 2, 10, align=(Align.MIN, Align.MIN, Align.MIN))
    return (
        outer
        - channel.moved(Location(((width - 16) / 2, -1, 7)))
        - relief.moved(Location(((width - 7) / 2, -1, 10)))
    )


def gen_step(params):
    assembly = AssemblyHelper("electronic-standing-desk-print-kit")
    controller = _open_shell(
        params["controller_pcb_width_mm"] + 16,
        params["controller_pcb_depth_mm"] + 16,
        params["controller_shell_height_mm"],
    )
    motor = _open_shell(
        params["motor_body_width_mm"] + 16,
        params["motor_body_width_mm"] + 16,
        params["motor_cover_height_mm"],
        vented=True,
    )
    handset = _open_shell(
        params["handset_pcb_width_mm"] + 14,
        params["handset_pcb_depth_mm"] + 14,
        params["handset_shell_height_mm"],
    )
    limit_bracket = _angle_bracket(
        params["limit_bracket_width_mm"],
        params["limit_bracket_depth_mm"],
        params["limit_bracket_height_mm"],
    )
    cable_clip = _cable_clip(
        params["cable_clip_width_mm"],
        params["cable_clip_depth_mm"],
        params["cable_clip_height_mm"],
    )
    assembly.add(_at(controller, 0, 0), "controller-enclosure", color=Color(0.18, 0.36, 0.52))
    assembly.add(_at(motor, 185, 0), "motor-cover", color=Color(0.37, 0.39, 0.42))
    assembly.add(_at(handset, 280, 0), "handset-enclosure", color=Color(0.18, 0.36, 0.52))
    assembly.add(_at(limit_bracket, 415, 0), "limit-switch-bracket", color=Color(0.52, 0.35, 0.16))
    assembly.add(_at(cable_clip, 480, 0), "cable-guide-clip", color=Color(0.52, 0.35, 0.16))
    return assembly.build()
