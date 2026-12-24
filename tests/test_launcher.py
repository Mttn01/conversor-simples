from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import httpx

from run import find_free_port, wait_for_health

ROOT_DIR = Path(__file__).resolve().parent.parent


def test_find_free_port() -> None:
    port = find_free_port()
    assert isinstance(port, int)
    assert 1 <= port <= 65535


def test_launcher_real_server_startup_and_conversion() -> None:
    port = find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, str(ROOT_DIR / "run.py"), "--no-browser", "--port", str(port)],
        cwd=str(ROOT_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        started = wait_for_health(base_url, timeout=15.0)
        assert started, "Servidor iniciado por run.py não respondeu /api/health."

        with httpx.Client(base_url=base_url, timeout=20.0) as client:
            health = client.get("/api/health")
            assert health.status_code == 200
            assert health.json()["status"] == "ok"

            csv_bytes = "nome;cidade\nAna;São Paulo\n".encode("utf-8")
            create = client.post(
                "/api/convert",
                files={"files": ("teste.csv", csv_bytes, "text/csv")},
                data={"target_format": "json"},
            )
            assert create.status_code == 202
            job_id = create.json()["job_id"]

            deadline = time.time() + 15.0
            job_data = None
            while time.time() < deadline:
                poll = client.get(f"/api/jobs/{job_id}")
                assert poll.status_code == 200
                job_data = poll.json()
                if job_data["status"] in ("done", "error"):
                    break
                time.sleep(0.05)

            assert job_data is not None and job_data["status"] == "done"
            dl = client.get(job_data["download_url"])
            assert dl.status_code == 200
            parsed = json.loads(dl.content.decode("utf-8"))
            assert parsed == [{"nome": "Ana", "cidade": "São Paulo"}]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def test_launcher_works_under_pythonw() -> None:
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.is_file():
        return

    port = find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [str(pythonw), str(ROOT_DIR / "run.py"), "--no-browser", "--port", str(port)],
        cwd=str(ROOT_DIR),
    )
    try:
        started = wait_for_health(base_url, timeout=15.0)
        assert started, "Servidor iniciado via pythonw.exe não respondeu /api/health."

        with httpx.Client(base_url=base_url, timeout=10.0) as client:
            health = client.get("/api/health")
            assert health.status_code == 200
            assert health.json()["status"] == "ok"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
