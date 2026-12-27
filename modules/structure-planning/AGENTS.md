# Sindri structure planning module

- Keep the planner deterministic and input driven. Do not call an LLM, FEM, CAD, or another module internally.
- Treat built-in profile and connection data as unverified demo data. Never relabel it as a supplier SKU or release evidence.
- Reject human-support requests in v0.1.
- Prefer catalogued standard brackets. A printed connector is only a blocked requirement for the 3D module, never generated or fabricated here.
- Generate project artifacts atomically and never perform a physical operation.
