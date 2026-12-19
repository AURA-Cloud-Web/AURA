"""Node 9: Dependency-aware semantic query decomposition and DAG structural validation."""

from .decomposer import (
    QueryDecomposer,
    compute_dependency_depth,
    validate_decomposition_structure,
)

__all__ = ["QueryDecomposer", "compute_dependency_depth", "validate_decomposition_structure"]
