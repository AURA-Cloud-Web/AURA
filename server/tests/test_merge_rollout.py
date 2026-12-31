"""What the settings that Render gets make AURA do."""
from pathlib import Path
import re

import pytest
import yaml

from pipeline.campus_pulse import unified_planning

ROOT = Path(__file__).resolve().parents[2]


def deployed_settings():
    """The settings of the image, and those of render.yaml, which win."""
    image = (ROOT / "server/Dockerfile.render").read_text(encoding="utf-8")
    config = yaml.safe_load((ROOT / "render.yaml").read_text(encoding="utf-8"))
    return {**dict(re.findall(r"^\s+([A-Z0-9_]+)=(\S+)", image, re.M)),
            **{row["key"]: row["value"] for row in config["services"][0]["envVars"] if "value" in row}}


@pytest.mark.parametrize("campus_pulse", ["true", "false"])
def test_switching_campus_pulse_off_keeps_the_planner(monkeypatch, campus_pulse):
    settings = deployed_settings()
    assert settings["AURA_CAMPUS_PULSE_ENABLED"] == "true"
    for name, value in {**settings, "AURA_CAMPUS_PULSE_ENABLED": campus_pulse}.items():
        monkeypatch.setenv(name, str(value))
    assert unified_planning()


@pytest.mark.parametrize("campus_pulse, planner, unified", [
    ("true", "true", True), ("true", "false", True), ("false", "true", True), ("false", "false", False),
    ("false", None, True),
])
def test_what_each_setting_of_the_planner_does(monkeypatch, campus_pulse, planner, unified):
    monkeypatch.setenv("AURA_CAMPUS_PULSE_ENABLED", campus_pulse)
    monkeypatch.delenv("AURA_UNIFIED_PLANNER", raising=False)
    if planner:
        monkeypatch.setenv("AURA_UNIFIED_PLANNER", planner)
    assert unified_planning() is unified


def test_render_image_relaxes_question_words_with_quality_guards():
    image = (ROOT / "server/Dockerfile.render").read_text(encoding="utf-8")
    assert "AURA_RAG_QUALITY_GUARDS=true" in image
    assert "AURA_RAG_RELAX_QUESTION_WORDS=true" in image


def test_render_image_shows_borderline_evidence_to_the_answer_model():
    image = (ROOT / "server/Dockerfile.render").read_text(encoding="utf-8")
    assert "AURA_RAG_BORDERLINE_EVIDENCE=true" in image
    assert "AURA_RAG_RESCUE_RANKED_EVIDENCE=true" in image
    assert "AURA_RAG_PROGRAMME_NAMES=true" in image
