# Printable CAD rules

1. All dimensions are millimetres.
2. Use named top-level constants for important dimensions.
3. Model every part in its intended print orientation. Its build-plate contact must be at Z=0; do not leave printable bodies floating above the plate.
4. Default structural walls to at least 2.0 mm and small features to at least 0.8 mm.
5. Use 0.25 mm clearance per side for ordinary FDM sliding fits unless the request says otherwise.
6. Avoid unsupported horizontal ceilings and extreme overhangs when a small design change can remove them.
7. Use fillets or chamfers where they improve strength, handling, or first-layer reliability.
8. The default target is a Bambu Lab A1 mini: 180 x 180 mm plate, 0.4 mm nozzle, 0.2 mm layers. Keep the complete XY print layout inside a 170 x 170 mm usable envelope unless the user specifies another printer.
9. Arrange multi-part models in XY with a named gap constant, no overlap, and the lowest-support orientation. The exported coordinates are the intended slicer layout.
10. Validation must distinguish support-free parts from support-required parts. Each body needs at least 20 mm² of planar bed contact; more than 100 mm² of unsupported downward horizontal surface is allowed only when the A1 mini slicer successfully validates an explicit support strategy.
11. Do not retain G-code or start a printer. The publish pipeline may slice into a temporary directory for validation, but its deliverable is a multipart 3MF project.
12. End with one `show_object(model)` call for a single-part or explicitly requested compound model.
13. Do not import packages or access files, processes, or the network from `model.py`.
