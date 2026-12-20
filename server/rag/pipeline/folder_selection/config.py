"""Validated configuration for AURA Node 12 Adaptive Hierarchical Retrieval Scope Planner."""
from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class FolderSelectionConfig(BaseModel):
    """Deterministic-first, zero-LLM default configuration for Node 12."""

    model_config = ConfigDict(frozen=True)

    # Signal weights (normalized dynamically over available signals)
    weight_attribute: float = Field(default=0.32, ge=0.0, le=1.0)
    weight_entity: float = Field(default=0.28, ge=0.0, le=1.0)
    weight_lexical: float = Field(default=0.22, ge=0.0, le=1.0)
    weight_semantic: float = Field(default=0.10, ge=0.0, le=1.0)
    weight_relationship: float = Field(default=0.08, ge=0.0, le=1.0)

    # Ranking & specificity controls
    specificity_bonus_per_depth: float = Field(default=0.04, ge=0.0, le=0.20)
    max_specificity_bonus: float = Field(default=0.10, ge=0.0, le=0.25)
    temporal_contradiction_penalty: float = Field(default=0.15, ge=0.0, le=0.50)
    size_bias_smoothing_alpha: float = Field(default=0.12, ge=0.0, le=0.50)

    # Candidate & coverage caps
    max_primary_folders: int = Field(default=3, ge=1, le=10)
    max_secondary_folders: int = Field(default=4, ge=0, le=10)
    max_exhaustive_folders: int = Field(default=8, ge=1, le=20)
    max_relationship_hops: int = Field(default=2, ge=0, le=2)
    max_relationship_neighbors: int = Field(default=4, ge=0, le=12)

    # Scope policy thresholds
    focused_min_top_score: float = Field(default=0.45, ge=0.0, le=1.0)
    focused_min_margin: float = Field(default=0.12, ge=0.0, le=1.0)
    min_candidate_score: float = Field(default=0.10, ge=0.0, le=1.0)
    multi_folder_score_ratio: float = Field(default=0.60, ge=0.1, le=1.0)
    broad_fallback_entropy_threshold: float = Field(default=0.92, ge=0.5, le=1.0)

    # Soft boost defaults
    default_primary_boost: float = Field(default=1.35, ge=1.0, le=3.0)
    default_secondary_boost: float = Field(default=1.15, ge=1.0, le=2.5)
    default_global_retention_ratio: float = Field(default=0.25, ge=0.0, le=1.0)
    default_min_global_candidates: int = Field(default=5, ge=0, le=50)

    # Controlled expansion defaults
    max_expansion_rounds: int = Field(default=2, ge=0, le=2)
    expansion_low_score_threshold: float = Field(default=0.25, ge=0.0, le=1.0)

    # Optional semantic embedding & bounded LLM adjudication (both OFF by default)
    enable_semantic_embeddings: bool = False
    allow_semantic_adjudication: bool = False
    max_llm_calls: int = Field(default=0, ge=0, le=1)
