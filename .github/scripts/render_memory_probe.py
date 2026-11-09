"""Run only inside the CI image: migrate, fully initialize, and sample memory."""

import json
import os
from pathlib import Path
import sys
import time

MAX_PEAK_BYTES = 450 * 1024 * 1024


def peak_memory(root=Path("/sys/fs/cgroup")):
    for path in (root / "memory.peak", root / "memory/memory.max_usage_in_bytes"):
        if path.is_file():
            return int(path.read_text().strip())
    raise RuntimeError("No cgroup peak-memory counter is available")


def enforce_memory_limit(peak):
    if peak >= MAX_PEAK_BYTES:
        raise RuntimeError("Container peak memory must be below 450 MiB")


def memory_snapshot(stage, root=Path("/sys/fs/cgroup"), status=Path("/proc/self/status")):
    sample = {"stage": stage}
    if status.is_file():
        for line in status.read_text().splitlines():
            key, _, value = line.partition(":")
            if key in {"VmRSS", "VmHWM"}:
                sample[key] = int(value.split()[0]) * 1024
    for name in ("memory.current", "memory.peak"):
        if (root / name).is_file():
            sample[name] = int((root / name).read_text())
    if (root / "memory.stat").is_file():
        values = dict(line.split() for line in (root / "memory.stat").read_text().splitlines())
        for key in ("anon", "file", "slab"):
            if key in values:
                sample[key] = int(values[key])
    print(json.dumps(sample), flush=True)
    return sample


def main(output):
    started = time.monotonic()
    report = {"status": "failed", "limit_bytes": MAX_PEAK_BYTES, "memory_stages": []}
    def sample(stage):
        report["memory_stages"].append(memory_snapshot(stage))
    try:
        sys.path[:0] = ["/app/server", "/app/server/rag"]
        os.environ["PYTHON_DOTENV_DISABLED"] = "1"
        # No real or dummy provider key is needed to initialize the pipeline.
        for key in ("PINECONE_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY", "LANGSMITH_API_KEY"):
            if os.environ.get(key):
                raise RuntimeError("The memory probe must run without provider keys")
        from db.migrate import run
        run(os.environ["AUTH_DB_URL"])
        run(os.environ["AUTH_DB_URL"])
        sample("migrated")

        from api.api import DATA_ROOT, app, get_aura
        from api.auth import INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER
        from fastapi.testclient import TestClient
        import jwt
        sample("api_imported")

        from unittest.mock import patch
        from pipeline.retrieval.bm25_retriever import BM25Retriever
        from pipeline.retrieval.entity_retriever import EntityRetriever
        rebuild = BM25Retriever.rebuild_index
        entity_init = EntityRetriever.__init__
        def measured_rebuild(instance):
            sample("before_bm25")
            rebuild(instance)
            sample("after_bm25")
        def measured_entity(instance, *args, **kwargs):
            sample("before_entity")
            entity_init(instance, *args, **kwargs)
            sample("after_entity")

        assert DATA_ROOT == Path("/app/data")
        fixture = json.loads(Path(
            "/app/server/rag/pipeline/vector_store/memory_fixture_report.json"
        ).read_text())
        with TestClient(app) as client:
            # Accessing AURA alone is lazy; this builds the real graph and its
            # retrievers without submitting a question or invoking any model.
            with patch.object(BM25Retriever, "rebuild_index", measured_rebuild), patch.object(
                EntityRetriever, "__init__", measured_entity,
            ):
                graph = get_aura().chatbot
            sample("graph_ready")
            pipeline = graph.pipeline
            assert pipeline.retriever.bm25 is not None
            assert len(pipeline.retriever.bm25.chunks) == fixture["chunks"]
            assert pipeline.entity_retriever is not None
            assert pipeline.retriever.index is None
            assert client.get("/health").status_code == 200
            token = jwt.encode({
                "erpId": "GUEST", "role": "guest", "aud": INTERNAL_JWT_AUDIENCE,
                "iss": INTERNAL_JWT_ISSUER, "exp": int(time.time()) + 300,
            }, os.environ["INTERNAL_JWT_SECRET"], algorithm="HS256")
            path = "careers/careers_current_position.md"
            response = client.get(f"/documents/{path}", headers={"Authorization": f"Bearer {token}"})
            assert response.status_code == 200
            assert response.json()["content"] == (DATA_ROOT / path).read_text(encoding="utf-8")
            sample("document_served")
            report.update(startup_seconds=round(time.monotonic() - started, 3),
                          chunks=fixture["chunks"], document_status=response.status_code)
            time.sleep(10)
        assert not {"torch", "transformers", "sentence_transformers", "whisper"} & sys.modules.keys()
        report["peak_bytes"] = peak_memory()
        report["peak_mib"] = round(report["peak_bytes"] / 1024 / 1024, 2)
        enforce_memory_limit(report["peak_bytes"])
        report["status"] = "passed"
    except Exception as exc:
        report["error_type"] = type(exc).__name__
        raise
    finally:
        if "peak_bytes" not in report:
            try:
                report["peak_bytes"] = peak_memory()
                report["peak_mib"] = round(report["peak_bytes"] / 1024 / 1024, 2)
            except (OSError, RuntimeError, ValueError):
                pass
        report["elapsed_seconds"] = round(time.monotonic() - started, 3)
        output.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
