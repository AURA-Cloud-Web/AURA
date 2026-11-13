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


def test_gpu_cluster_deployment_requires_manual_dispatch():
    config = yaml.safe_load((ROOT / ".github/workflows/cd.yml").read_text(encoding="utf-8"))
    triggers = config.get("on", config.get(True))
    assert set(triggers) == {"workflow_dispatch"}
    assert {"ref", "target"} <= triggers["workflow_dispatch"]["inputs"].keys()
    assert config["jobs"]["deploy-cluster"]["needs"] == "verify"
