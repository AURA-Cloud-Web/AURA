"""Node 10: Domain-aware academic entity extraction, authorized candidate lookup, and relationships."""

from .candidate_lookup import AuthorizedEntityIndex, EntityRecord
from .extractor import EntityExtractor
from .ontology import ACADEMIC_ATTRIBUTES, ENTITY_TYPES, RELATIONSHIP_PREDICATES

__all__ = [
    "ACADEMIC_ATTRIBUTES",
    "ENTITY_TYPES",
    "RELATIONSHIP_PREDICATES",
    "AuthorizedEntityIndex",
    "EntityExtractor",
    "EntityRecord",
]
