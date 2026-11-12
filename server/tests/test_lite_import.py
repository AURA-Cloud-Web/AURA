"""Import the public RAG entry point with local-model packages unavailable."""

import os
from pathlib import Path
import subprocess
import sys


def test_aura_import_without_local_models():
    server = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env.update(PYTHON_DOTENV_DISABLED="1", EMBEDDING_PROVIDER="pinecone",
               RERANKER_MODE="off", SPEECH_PROVIDER="groq",
               PYTHONPATH=os.pathsep.join((str(server), str(server / "rag"))))
    result = subprocess.run(
        [sys.executable, "-c", """
import sys

class NoLocalModels:
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in {'torch', 'transformers', 'sentence_transformers', 'whisper'}:
            raise ModuleNotFoundError('Local model import attempted', name=fullname)

def audit(event, args):
    if event == 'socket.connect':
        raise AssertionError('Import must not contact external services')

sys.meta_path.insert(0, NoLocalModels())
sys.addaudithook(audit)
from rag import AURA
assert callable(AURA)
# AURA is lazy; exercise the actual dependency imports as well.
import langchain
import langsmith
from pipeline.retrieval.langchain_retrievers import HybridRetriever
from pipeline.ingestion.chunking.line_splitter import LineTextSplitter
from pipeline.ingestion import sync_incremental
from pipeline.ingestion.embeddings import generate_embeddings
from pathlib import Path
# Ingestion imports must not shadow the rag package with server/rag/rag.py.
assert sys.path.index(str(Path.cwd())) < sys.path.index(str(Path.cwd() / 'rag'))
graph = AURA().chatbot
assert graph.pipeline.retriever.model is None
assert graph.pipeline.reranker.model is None
assert not {'torch', 'transformers', 'sentence_transformers', 'whisper'} & sys.modules.keys()
"""], cwd=server, env=env, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
