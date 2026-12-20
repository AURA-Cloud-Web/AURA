"""Merging the integrated candidate must leave activation and deployment gated."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_render_blueprint_explicitly_keeps_unified_flow_disabled():
    config = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))
    settings = {row["key"]: row.get("value") for row in config["services"][0]["envVars"]}
    assert settings["AURA_UNIFIED_PLANNER"] == "false"
    image = (ROOT / "server/Dockerfile.render").read_text(encoding="utf-8")
    assert "AURA_UNIFIED_PLANNER=false" in image



def test_render_image_relaxes_question_words_with_quality_guards():
    image = (ROOT / "server/Dockerfile.render").read_text(encoding="utf-8")
    assert "AURA_RAG_QUALITY_GUARDS=true" in image
    assert "AURA_RAG_RELAX_QUESTION_WORDS=true" in image


def test_render_image_shows_borderline_evidence_to_the_answer_model():
    image = (ROOT / "server/Dockerfile.render").read_text(encoding="utf-8")
    assert "AURA_RAG_BORDERLINE_EVIDENCE=true" in image
    assert "AURA_RAG_RESCUE_RANKED_EVIDENCE=true" in image
    assert "AURA_RAG_PROGRAMME_NAMES=true" in image
