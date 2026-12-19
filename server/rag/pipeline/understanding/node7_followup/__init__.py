"""Node 7: Multidimensional follow-up detection and context inheritance."""

from .detector import FollowupDetector
from .inheritance import build_inheritance_patches, extract_turn_facets

__all__ = ["FollowupDetector", "build_inheritance_patches", "extract_turn_facets"]
