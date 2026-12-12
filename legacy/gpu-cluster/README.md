# The GPU cluster AURA started on

> [!NOTE]
> **Archived, not maintained.** Nothing here runs today. These are the deployment files for the
> self-hosted cluster AURA ran on before it moved to free cloud plans. They are kept so the
> design can be read, not deployed. Paths inside them still assume their old place under
> `.github/deploy/` and `.github/workflows/cd.yml`.

The story of the move, and what each part became, is in
[docs/evolution.md](../../docs/evolution.md).

## What ran where

```mermaid
graph TB
  U[Browser / PWA]

  subgraph n1 [Node 1: gateway]
    N[NGINX]
    A[Next.js PWA]
    B[FastAPI + LangGraph]
    PG[(PostgreSQL 16)]
    R[(Redis 7)]
  end

  subgraph n2 [Node 2: GPU]
    V2[vLLM: Qwen3-32B-AWQ]
  end

  subgraph n3 [Node 3: GPU]
    V3[vLLM: Qwen3-32B-AWQ]
  end

  subgraph n4 [Node 4: retrieval and monitoring]
    Q[(Qdrant)]
    E[Embedding + reranker on GPU]
    P[Prometheus]
    G[Grafana]
  end

  U -->|HTTPS| N --> A --> B
  B --> PG
  B --> R
  B -->|InferenceRouter| V2
  B -->|InferenceRouter| V3
  B --> Q
  B --> E
  P --> G
```

| Node | Ran | Files |
|---|---|---|
| 1 | NGINX with TLS 1.2/1.3 and per-client request and connection limits, the Next.js PWA, FastAPI with the LangGraph pipeline, PostgreSQL, Redis, an NGINX log exporter | [deploy/node1/](deploy/node1/), [deploy/nginx/](deploy/nginx/) |
| 2 and 3 | vLLM serving Qwen3-32B-AWQ, OpenAI-compatible, with prefix caching, a 16k context, 24 sequences at once and 92% of GPU memory | [deploy/node2/](deploy/node2/), [deploy/node3/](deploy/node3/) |
| 4 | Qdrant for vectors, a GPU embedding and reranker service (bge-m3 and bge-reranker-v2-m3), Prometheus and Grafana | [deploy/node4/](deploy/node4/), [deploy/monitoring/](deploy/monitoring/) |

## What else is here

| Path | What it did |
|---|---|
| [cd.yml](cd.yml) | Manual CD: built and tested the ref on a hosted runner, then a self-hosted runner on Node 1 rebuilt the apps and synced Nodes 2–4 over SSH and rsync. It never restarted vLLM, PostgreSQL or Qdrant on its own |
| [deploy/scripts/](deploy/scripts/) | The deploy helpers `cd.yml` called, one per node, plus the runner installer |
| [deploy/monitoring/](deploy/monitoring/) | Prometheus scrape targets, Grafana data source and the system overview dashboard |
| [loadtest/loadtest_inference_router.py](loadtest/loadtest_inference_router.py) | Load, capacity and failover tests for the vLLM pool: a concurrency sweep to find the knee, a soak, a routing-balance check and an injected dead endpoint to prove the circuit breaker parks it |
| [loadtest/loadtest_nginx.py](loadtest/loadtest_nginx.py) | Load through the NGINX edge, checking that it sheds excess requests the way the limits say |

The embedding and reranker service itself still lives in
[services/embedding-reranker/](../../services/embedding-reranker/), because local development can
still use it instead of Pinecone's hosted models.
