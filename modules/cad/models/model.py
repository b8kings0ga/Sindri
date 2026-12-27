"""Default interactive CAD source published through engineering.cad."""

from build123d import Align, Box, Color
from cadpy.assembly import AssemblyHelper


def gen_step():
    assembly = AssemblyHelper("sindri-interactive-model")
    assembly.add(
        Box(60, 40, 8, align=(Align.CENTER, Align.CENTER, Align.MIN)),
        "model",
        color=Color(0.20, 0.42, 0.62),
    )
    return assembly.build()
