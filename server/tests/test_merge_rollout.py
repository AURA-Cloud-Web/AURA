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

