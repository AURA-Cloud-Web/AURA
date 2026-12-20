# Guards the OBS-01 fix: /metrics must aggregate across uvicorn workers, must
# fall back to a single registry when the shared directory is unusable, and must
# not grow a Gauge without an explicit multiprocess_mode.

import os
import subprocess
import sys
from pathlib import Path

import pytest

from api import metrics_multiproc

_SERVER_DIR = Path(__file__).resolve().parent.parent
_ENV_VARS = ("PROMETHEUS_MULTIPROC_DIR", "prometheus_multiproc_dir")

_WRITER = """
import sys
sys.path.insert(0, {server!r})
from api.metrics import INFERENCE_NODE_REQUESTS, MULTIPROC_DIR
assert MULTIPROC_DIR, "multiprocess mode did not engage in the writer"
for _ in range({n}):
    INFERENCE_NODE_REQUESTS.labels(node="10.100.97.71:8001").inc()
"""


@pytest.fixture(autouse=True)
def _clean_multiproc_env(monkeypatch):
    for name in _ENV_VARS:
        monkeypatch.delenv(name, raising=False)


class TestBootstrapFallback:
    def test_unset_env_falls_back_to_single_registry(self):
        assert metrics_multiproc.bootstrap() is None
        assert "single-registry" in metrics_multiproc.status()

    def test_unwritable_dir_disables_instead_of_raising(self, monkeypatch, tmp_path):
        blocker = tmp_path / "blocker"
        blocker.write_bytes(b"")
        monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", str(blocker / "sub"))
        assert metrics_multiproc.bootstrap() is None
        assert os.environ.get("PROMETHEUS_MULTIPROC_DIR") is None

    def test_writable_dir_enables_and_is_created(self, monkeypatch, tmp_path):
        target = str(tmp_path / "created-on-demand")
        monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", target)
        assert metrics_multiproc.bootstrap() == target
        assert os.path.isdir(target)
        assert metrics_multiproc.active_dir() == target

    def test_legacy_lowercase_env_var_is_honoured(self, monkeypatch, tmp_path):
        tmp = str(tmp_path)
        monkeypatch.setenv("prometheus_multiproc_dir", tmp)
        assert metrics_multiproc.bootstrap() == tmp
        assert os.environ["PROMETHEUS_MULTIPROC_DIR"] == tmp


class TestResetDir:
    def test_reset_removes_only_sample_files(self, monkeypatch, tmp_path):
        monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", str(tmp_path))
        (tmp_path / "counter_1234.db").write_bytes(b"")
        (tmp_path / "gauge_livesum_1234.db").write_bytes(b"")
        (tmp_path / "README").write_text("keep me")
        assert metrics_multiproc.reset_dir() == 2
        assert [p.name for p in tmp_path.iterdir()] == ["README"]

    def test_reset_is_a_noop_without_the_env_var(self):
        assert metrics_multiproc.reset_dir() == 0


class TestCrossProcessAggregation:
    def test_scrape_sums_every_worker(self, monkeypatch, tmp_path):
        from prometheus_client import CollectorRegistry, multiprocess

        tmp = str(tmp_path)
        monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", tmp)
        env = dict(os.environ, PROMETHEUS_MULTIPROC_DIR=tmp)
        for count in (16, 18):
            subprocess.run(
                [sys.executable, "-c", _WRITER.format(server=str(_SERVER_DIR), n=count)],
                check=True,
                env=env,
                capture_output=True,
                text=True,
            )

        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry, path=tmp)
        assert registry.get_sample_value("aura_inference_node_requests_total", {"node": "10.100.97.71:8001"}) == 34.0

    def test_dead_worker_counters_survive_mark_process_dead(self, monkeypatch, tmp_path):
        from prometheus_client import CollectorRegistry, multiprocess

        tmp = str(tmp_path)
        monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", tmp)
        env = dict(os.environ, PROMETHEUS_MULTIPROC_DIR=tmp)
        proc = subprocess.run(
            [sys.executable, "-c", _WRITER.format(server=str(_SERVER_DIR), n=7)],
            check=True,
            env=env,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0
        for db in tmp_path.glob("counter_*.db"):
            metrics_multiproc.mark_process_dead(int(db.stem.split("_")[-1]))

        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry, path=tmp)
        assert registry.get_sample_value("aura_inference_node_requests_total", {"node": "10.100.97.71:8001"}) == 7.0


class TestMetricTypeAudit:
    _EXPLICIT_MODES = {"min", "max", "livesum", "liveall", "mostrecent", "livemostrecent"}

    def test_no_gauge_without_an_explicit_multiprocess_mode(self):
        from prometheus_client.metrics import MetricWrapperBase

        from api import metrics

        offenders = []
        for name, obj in vars(metrics).items():
            if not isinstance(obj, MetricWrapperBase):
                continue
            if obj._type in {"counter", "histogram"}:
                continue
            mode = getattr(obj, "_multiprocess_mode", None)
            if mode not in self._EXPLICIT_MODES:
                offenders.append(f"{name} ({obj._type}, mode={mode!r})")
        assert offenders == [], "set an explicit multiprocess_mode on: " + ", ".join(offenders)
