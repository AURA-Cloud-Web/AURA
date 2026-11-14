from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import yaml

from pipeline.retrieval import pinecone_client

ROOT = Path(__file__).resolve().parents[2]


def test_launch_embedding_model_and_dimension_reach_hosted_api(monkeypatch):
    blueprint = yaml.safe_load((ROOT / "render.yaml").read_text())
    values = {item["key"]: item["value"] for item in blueprint["services"][0]["envVars"] if "value" in item}
    assert values["PINECONE_EMBED_MODEL"] == "llama-text-embed-v2"
    assert values["PINECONE_EMBED_DIMENSION"] == "768"
    for key in ("PINECONE_EMBED_MODEL", "PINECONE_EMBED_DIMENSION"):
        monkeypatch.setenv(key, values[key])
    embed = Mock(return_value={"data": [{"values": [0.0] * 768}]})
    monkeypatch.setattr(pinecone_client, "_inference_client", SimpleNamespace(inference=SimpleNamespace(embed=embed)))
    assert len(pinecone_client.embed_texts(["test passage"], "passage")[0]) == 768
    embed.assert_called_once_with(model="llama-text-embed-v2", inputs=["test passage"],
                                  parameters={"input_type": "passage", "truncate": "END", "dimension": 768})
