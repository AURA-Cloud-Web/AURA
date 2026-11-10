"""Preview or explicitly create the empty launch vector index in Actions.

No document reads, embeddings, upserts, index deletion, or local dotenv loading.
The result intentionally omits both the API key and index host.
"""

import argparse
import json
import os
from pathlib import Path

APPROVAL = "CREATE_EMPTY_AURA_INDEX"
INDEX_NAME = "aura"
SCHEMA = {"fields": {"_values": {"type": "dense_vector", "dimension": 768, "metric": "cosine"}}}
DEPLOYMENT = {"deployment_type": "managed", "cloud": "aws", "region": "us-east-1"}


class SetupError(ValueError):
    """A validation message containing no provider response or credentials."""


def get(value, field, default=None):
    return value.get(field, default) if isinstance(value, dict) else getattr(value, field, default)


def preview():
    return {"index_name": INDEX_NAME, "schema": SCHEMA, "deployment": DEPLOYMENT,
            "read_capacity": {"mode": "OnDemand"}, "deletion_protection": "enabled",
            "applied": False, "embedding_calls": 0, "vector_writes": 0}


def check_index(description):
    fields = get(get(description, "schema"), "fields", {})
    vector = fields.get("_values")
    deployment = get(description, "deployment")
    sparse_ok = True
    if "_sparse_values" in fields:
        from pinecone.models.indexes.schema import SparseVectorField
        sparse = fields["_sparse_values"]
        sparse_ok = (isinstance(sparse, SparseVectorField)
                     or isinstance(sparse, dict) and sparse.get("type") == "sparse_vector")
    if (get(description, "name") != INDEX_NAME or "_values" not in fields
            or not set(fields) <= {"_values", "_sparse_values"} or not sparse_ok
            or get(vector, "dimension") != 768 or get(vector, "metric") != "cosine"
            or get(deployment, "cloud") != "aws" or get(deployment, "region") != "us-east-1"
            or get(description, "deletion_protection") != "enabled"):
        raise SetupError("Index settings do not match the launch configuration; no reconfiguration or deletion was attempted")
    if not get(get(description, "status"), "ready", False) or not get(description, "host"):
        raise SetupError("Index is not ready; wait and rerun setup without recreating it")


def setup(apply=False, approval="", client_factory=None, inspect_only=False):
    result = preview()
    if not apply and not inspect_only:
        return result
    if approval != APPROVAL:
        raise SetupError("Explicit owner approval is required to create the empty index")
    if os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("PYTHON_DOTENV_DISABLED") != "1":
        raise SetupError("Run approved setup in GitHub Actions with local dotenv loading disabled")
    api_key = os.environ.get("PINECONE_API_KEY")
    if not api_key:
        raise SetupError("PINECONE_API_KEY must be configured as a repository Actions secret")
    if client_factory is None:
        from pinecone import Pinecone
        client_factory = Pinecone
    client = client_factory(api_key=api_key)
    indexes = list(client.indexes.list())
    names = [get(index, "name") for index in indexes]
    if inspect_only:
        result.update({"inspected": True, "exists": INDEX_NAME in names,
                       "other_indexes_present": any(name != INDEX_NAME for name in names)})
        if INDEX_NAME in names:
            description = client.indexes.describe(INDEX_NAME)
            fields = get(get(description, "schema"), "fields", {})
            vector = fields.get("_values")
            deployment = get(description, "deployment")
            result["observed"] = {
                "schema_fields": sorted(fields), "dimension": get(vector, "dimension"),
                "metric": get(vector, "metric"), "cloud": get(deployment, "cloud"),
                "region": get(deployment, "region"),
                "deletion_protection": get(description, "deletion_protection"),
                "ready": get(get(description, "status"), "ready", False),
                "host_available": bool(get(description, "host")),
            }
            if result["observed"]["ready"] and result["observed"]["host_available"]:
                index = client.index(host=get(description, "host"))
                result["observed"]["vector_count"] = get(index.describe_index_stats(), "total_vector_count")
        return result
    if any(name != INDEX_NAME for name in names):
        raise SetupError("Project contains other indexes; confirm the fresh project before creating anything")
    created = INDEX_NAME not in names
    if created:
        description = client.indexes.create(
            name=INDEX_NAME, schema=SCHEMA, deployment=DEPLOYMENT,
            read_capacity={"mode": "OnDemand"}, deletion_protection="enabled", timeout=180,
        )
    else:
        # A repeated setup may inspect an existing matching empty index. It never
        # deletes, reconfigures or overwrites an index, even after a failed run.
        description = client.indexes.describe(INDEX_NAME)
    check_index(description)
    index = client.index(host=get(description, "host"))
    count = get(index.describe_index_stats(), "total_vector_count")
    if count != 0:
        raise SetupError("Index is not empty; no documents or vectors were modified")
    result.update({"applied": True, "created": created, "ready": True,
                   "vector_count": count, "host_available": True})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--inspect", action="store_true")
    parser.add_argument("--approval", default="")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = setup(args.apply, args.approval, inspect_only=args.inspect)
    except SetupError as exc:
        print(f"Index setup stopped: {exc}")
        return 1
    except Exception as exc:
        # Provider errors can carry sensitive headers or response bodies.
        print(f"Index setup failed ({type(exc).__name__}); check project access/status before retrying")
        return 1
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
