"""Sindri structural FEM module."""

from .analysis import analyze_model
from .models import StructuralModel, load_model

__all__ = ["StructuralModel", "analyze_model", "load_model"]
__version__ = "0.1.0"
