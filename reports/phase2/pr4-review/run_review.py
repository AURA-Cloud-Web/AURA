"""Usage: python run_review.py <isolated-PR-checkout> <pytest paths/options>.

Use an external requirements-lite + pytest environment; Windows also needs tzdata.
Provider access, dotenv reads and local ML imports are blocked.
"""
if __name__ == "__main__":
    """Local isolated test runner: no dotenv files, network, or local ML imports."""
    import os
    import socket
    import sys
    from pathlib import Path

    repo = Path(sys.argv.pop(1)).resolve()
    os.chdir(repo)
    sys.path[:0] = [str(repo / "server"), str(repo / "server/rag")]
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    os.environ["INTERNAL_JWT_SECRET"] = "test-internal-secret-for-auth-middleware"
    os.environ["INTERNAL_RESOLVE_SECRET"] = "test-resolve-secret"
    for key in ("GROQ_API_KEY", "GEMINI_API_KEY", "PINECONE_API_KEY"):
        os.environ[key] = "test-unused-key"
    for key in ("AUTH_DB_URL", "REDIS_URL", "LANGSMITH_API_KEY", "LANGCHAIN_API_KEY",
                "EMBEDDING_SERVICE_URL", "RERANKER_SERVICE_URL", "LLM_KEY_VAULT_KEY"):
        os.environ.pop(key, None)
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"

    def audit(event, args):
        if event == "open" and isinstance(args[0], (str, bytes)):
            name = os.fsdecode(args[0]).replace("\\", "/").rsplit("/", 1)[-1]
            if name == ".env":
                raise AssertionError("Reading dotenv secrets is prohibited")
        if event == "socket.connect":
            address = args[1]
            if not isinstance(address, tuple) or address[0] not in {"127.0.0.1", "::1"}:
                raise AssertionError("External network calls are prohibited in local tests")

    sys.addaudithook(audit)

    class NoLocalModels:
        def find_spec(self, fullname, path=None, target=None):
            if fullname.split(".")[0] in {"torch", "transformers", "sentence_transformers", "whisper"}:
                raise ModuleNotFoundError("Local models unavailable", name=fullname.split(".")[0])

    sys.meta_path.insert(0, NoLocalModels())
    import pytest
    raise SystemExit(pytest.main(sys.argv[1:]))
