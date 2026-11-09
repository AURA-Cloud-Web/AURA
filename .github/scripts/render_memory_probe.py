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


def main(output):
    started = time.monotonic()
    report = {"status": "failed", "limit_bytes": MAX_PEAK_BYTES}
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

        from api.api import DATA_ROOT, app, get_aura
        from api.auth import INTERNAL_JWT_AUDIENCE, INTERNAL_JWT_ISSUER
        from fastapi.testclient import TestClient
        import jwt

        assert DATA_ROOT == Path("/app/data")
        fixture = json.loads(Path(
            "/app/server/rag/pipeline/vector_store/memory_fixture_report.json"
        ).read_text())
        with TestClient(app) as client:
            # Accessing AURA alone is lazy; this builds the real graph and its
            # retrievers without submitting a question or invoking any model.
            graph = get_aura().chatbot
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
