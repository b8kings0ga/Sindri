from __future__ import annotations

from typing import Any, Protocol


class LocalSolidAnalysisBackend(Protocol):
    """Future boundary for hotspot-only Gmsh/CalculiX analyses."""

    def analyze(self, request: dict[str, Any]) -> dict[str, Any]: ...


def local_solid_analysis_unavailable() -> dict[str, str]:
    return {
        "status": "NOT_IMPLEMENTED",
        "backend": "gmsh-calculix",
        "reason": "v0.1 performs global frame and connection-envelope checks only",
    }
