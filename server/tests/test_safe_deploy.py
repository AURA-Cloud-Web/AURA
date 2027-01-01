"""A new version reaches people only when it works, on Vercel and on Render."""

import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api import deps
from api.routes import health_routes

ROOT = Path(__file__).resolve().parents[2]
if not (ROOT / "scripts/deploy_site.sh").is_file():
    pytest.skip("Deploy scripts are checked from the checkout", allow_module_level=True)

PAGES = {"/login": (200, "AURA"), "/api/auth/providers": (200, json.dumps({"google": {}})),
         "/api/calendar/status": (401, "{}"), "/manifest.json": (200, '{"name": "AURA"}')}

# Stands in for the Vercel CLI: `live` in the state folder names the deployment that visitors get.
VERCEL = """#!/usr/bin/env bash
echo "$1 $2" >> "$STATE/calls"
case "$1" in
  inspect) echo "{\\"id\\": \\"$(cat "$STATE/live")\\"}" ;;
  deploy) [ -z "${MOVES_ON_UPLOAD:-}" ] || echo new > "$STATE/live"; echo "$STAGED_URL" ;;
  promote) echo new > "$STATE/live" ;;
  rollback) echo "$2" > "$STATE/live" ;;
esac
"""


@pytest.fixture
def deploy(tmp_path):
    (tmp_path / "live").write_text("old")
    cli = tmp_path / "vercel"
    cli.write_text(VERCEL)
    cli.chmod(0o755)
    node = tmp_path / "node"
    node.write_text('#!/usr/bin/env bash\necho "node $*" >> "$STATE/calls"\nexit "${PROBE_RESULT:-0}"\n')
    node.chmod(0o755)
    servers = []

    def site(broken):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                status, body = broken() or PAGES.get(self.path, (404, ""))
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", "https://vercel.com/sso-api?url=x")
                self.end_headers()
                self.wfile.write(body.encode())

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}"

    def run(staged=None, public=None, **env):
        live = lambda: (tmp_path / "live").read_text().strip()  # noqa: E731
        script = (ROOT / "scripts/deploy_site.sh").read_text().replace(
            "python3 scripts/check_site.py", "python3 -c 'import sys; sys.path.insert(0, \"scripts\"); "
            "import check_site; sys.exit(check_site.main(sys.argv[1], 2, 0))'")
        done = subprocess.run(
            ["bash", "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=60,
            env={"PATH": f"{tmp_path}:{os.environ['PATH']}", "STATE": str(tmp_path), "VERCEL_TOKEN": "t",
                 "STAGED_URL": site(lambda: staged), "NO_PROXY": "127.0.0.1",
                 "SITE_URL": site(lambda: public if live() == "new" else None), **env})
        return done.returncode, live(), (tmp_path / "calls").read_text(), done.stdout + done.stderr

    yield run
    for server in servers:
        server.shutdown()
        server.server_close()


def test_a_working_site_goes_live(deploy):
    code, live, calls, output = deploy()
    assert (code, live) == (0, "new"), output
    assert "rollback" not in calls
    assert calls.index("deploy ") < calls.index("node scripts/wait_for_api.mjs --once") < calls.index("promote ")


@pytest.mark.parametrize("moved", ["", "1"])
def test_revision_change_during_staging_stops_promotion(deploy, moved):
    code, live, calls, output = deploy(PROBE_RESULT="1", MOVES_ON_UPLOAD=moved)
    assert (code, live) == (1, "old"), output
    assert "promote" not in calls
    assert ("rollback old" in calls) == bool(moved)


def test_a_broken_site_never_goes_live(deploy):
    code, live, calls, _ = deploy(staged=(500, "Internal Server Error"))
    assert (code, live) == (1, "old")
    assert "promote" not in calls and "rollback" not in calls


def test_the_old_site_returns_if_the_upload_moved_the_address(deploy):
    code, live, _, _ = deploy(staged=(500, ""), MOVES_ON_UPLOAD="1")
    assert (code, live) == (1, "old")


def test_a_site_that_breaks_once_live_is_rolled_back(deploy):
    code, live, calls, _ = deploy(public=(500, ""))
    assert (code, live) == (1, "old")
    assert "rollback old" in calls


def test_a_protected_copy_is_checked_after_it_goes_live(deploy):
    code, live, _, output = deploy(staged=(302, ""))
    assert (code, live) == (0, "new")
    assert "behind Vercel's sign-in" in output


def test_the_site_waits_for_ci():
    workflow = yaml.load((ROOT / ".github/workflows/deploy.yml").read_text(), Loader=yaml.BaseLoader)
    ci = yaml.load((ROOT / ".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader)
    assert workflow["on"]["workflow_run"]["workflows"] == [ci["name"]]
    assert "conclusion == 'success'" in workflow["jobs"]["Deploy-Production"]["if"]


def test_render_waits_until_the_new_version_can_answer(monkeypatch):
    service = yaml.safe_load((ROOT / "render.yaml").read_text())["services"][0]
    assert service["autoDeployTrigger"] == "checksPass"
    app = FastAPI()
    app.include_router(health_routes.router)
    client, tried = TestClient(app), threading.Event()
    monkeypatch.delenv("AURA_WARMUP", raising=False)
    monkeypatch.setattr(deps, "_aura", None)
    monkeypatch.setattr(deps, "_next_warmup", 0.0)

    def fails():
        tried.set()
        raise RuntimeError("no graph")

    monkeypatch.setattr(deps, "get_aura", fails)
    assert client.get(service["healthCheckPath"]).status_code == 503
    assert tried.wait(5), "a failed start is tried again"
    tried.clear()
    assert client.get("/health/ready").status_code == 503 and not tried.is_set()

    monkeypatch.setattr(deps, "_aura", object())
    monkeypatch.setenv("RENDER_GIT_COMMIT", "a" * 40)
    response = client.get("/health/ready")
    assert response.json() == {"status": "ready"}
    assert response.headers["x-aura-revision"] == "a" * 40
    monkeypatch.setenv("RENDER_GIT_COMMIT", "invalid")
    assert "x-aura-revision" not in client.get("/health/ready").headers
    assert client.get("/health").status_code == 200
