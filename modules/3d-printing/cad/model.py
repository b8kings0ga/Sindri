# Sindri dual cable keeper — a fast A1 mini hardware acceptance print.
# All dimensions are millimetres and intentionally top-level for tuning.

BODY_WIDTH = 28.0
BODY_DEPTH = 16.0
BODY_HEIGHT = 2.4
BODY_CORNER_RADIUS = 2.5

CABLE_POCKET_DIAMETER = 4.6
CABLE_ENTRY_WIDTH = 2.0
CABLE_POCKET_Y = 8.0
CABLE_LEFT_X = 8.5
CABLE_RIGHT_X = 19.5

POCKET_RADIUS = CABLE_POCKET_DIAMETER / 2
CUT_EXTRA_Z = 1.0

# Keep the entire underside planar at Z=0. Only the vertical perimeter edges
# are rounded, so the first layer retains maximum contact area.
body = Box(
    BODY_WIDTH,
    BODY_DEPTH,
    BODY_HEIGHT,
    align=(Align.MIN, Align.MIN, Align.MIN),
)
body = fillet(body.edges().filter_by(Axis.Z), radius=BODY_CORNER_RADIUS)


def cable_slot(center_x):
    pocket = Cylinder(
        POCKET_RADIUS,
        BODY_HEIGHT + 2 * CUT_EXTRA_Z,
        align=(Align.CENTER, Align.CENTER, Align.MIN),
    ).translate((center_x, CABLE_POCKET_Y, -CUT_EXTRA_Z))
    entry = Box(
        CABLE_ENTRY_WIDTH,
        CABLE_POCKET_Y,
        BODY_HEIGHT + 2 * CUT_EXTRA_Z,
        align=(Align.CENTER, Align.MIN, Align.MIN),
    ).translate((center_x, 0, -CUT_EXTRA_Z))
    return pocket + entry


left_slot = cable_slot(CABLE_LEFT_X)
right_slot = cable_slot(CABLE_RIGHT_X)
model = body - left_slot - right_slot

show_object(model)
