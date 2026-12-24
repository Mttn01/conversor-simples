from __future__ import annotations

import io
import json
import re
import time

import pymupdf
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app


def _wait_for_job(client: TestClient, job_id: str, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        resp = client.get(f"/api/jobs/{job_id}")
        assert resp.status_code == 200
        data = resp.json()
        if data["status"] in ("done", "error"):
            return data
        time.sleep(0.05)
    raise AssertionError(f"Job {job_id} não finalizou em {timeout}s.")


def _make_image_bytes(fmt: str, color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (100, 80), color)
    img.save(buf, format=fmt)
    return buf.getvalue()


def _make_scanned_pdf_bytes() -> bytes:
    img_bytes = _make_image_bytes("PNG", (255, 255, 255))
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, stream=img_bytes)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def test_static_pages_are_100_percent_offline() -> None:
    with TestClient(app) as client:
        index_resp = client.get("/")
        assert index_resp.status_code == 200
        html_text = index_resp.text
        assert not re.search(r'(src|href)=["\']https?://', html_text, flags=re.IGNORECASE)

        css_resp = client.get("/static/styles.css")
        assert css_resp.status_code == 200
        js_resp = client.get("/static/app.js")
        assert js_resp.status_code == 200


def test_health_and_formats_endpoints() -> None:
    with TestClient(app) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        f = client.get("/api/formats")
        assert f.status_code == 200
        payload = f.json()
        formats = payload["formats"]
        for src, dst in [("md", "pdf"), ("md", "docx"), ("docx", "pdf"), ("docx", "md"), ("pdf", "md"), ("pdf", "docx")]:
            assert dst in formats[src]
        assert "pdf->docx" in payload["warnings"]
        assert "pdf->md" in payload["warnings"]


def test_api_md_to_pdf_end_to_end() -> None:
    with TestClient(app) as client:
        resp = client.post(
            "/api/convert",
            files={"files": ("relatorio.md", "# Relatório\n\nTexto com ação.\n".encode("utf-8"), "text/markdown")},
            data={"target_format": "pdf"},
        )
        assert resp.status_code == 202
        job = _wait_for_job(client, resp.json()["job_id"])
        assert job["status"] == "done"
        assert job["progress"] == 100
        assert job["output_filename"] == "relatorio.pdf"

        dl = client.get(job["download_url"])
        assert dl.status_code == 200
        assert dl.content.startswith(b"%PDF-")


def test_api_csv_to_json_end_to_end() -> None:
    with TestClient(app) as client:
        csv_bytes = "nome;cidade\nAna;São Paulo\n".encode("utf-8")
        resp = client.post(
            "/api/convert",
            files={"files": ("dados.csv", csv_bytes, "text/csv")},
            data={"target_format": "json"},
        )
        assert resp.status_code == 202
        job = _wait_for_job(client, resp.json()["job_id"])
        assert job["status"] == "done"

        dl = client.get(job["download_url"])
        assert dl.status_code == 200
        parsed = json.loads(dl.content.decode("utf-8"))
        assert parsed[0]["cidade"] == "São Paulo"


def test_api_multiple_images_to_single_pdf() -> None:
    with TestClient(app) as client:
        png_bytes = _make_image_bytes("PNG", (220, 40, 40))
        jpg_bytes = _make_image_bytes("JPEG", (40, 140, 220))
        resp = client.post(
            "/api/convert",
            files=[
                ("files", ("um.png", png_bytes, "image/png")),
                ("files", ("dois.jpg", jpg_bytes, "image/jpeg")),
            ],
            data={"target_format": "pdf"},
        )
        assert resp.status_code == 202
        job = _wait_for_job(client, resp.json()["job_id"])
        assert job["status"] == "done"
        assert job["output_filename"].endswith("_combinado.pdf")

        dl = client.get(job["download_url"])
        assert dl.status_code == 200
        with pymupdf.open(stream=dl.content, filetype="pdf") as doc:
            assert len(doc) == 2


def test_api_error_cases() -> None:
    with TestClient(app) as client:
        # Formato incompatível
        bad_pair = client.post(
            "/api/convert",
            files={"files": ("nota.md", b"# Teste", "text/markdown")},
            data={"target_format": "png"},
        )
        assert bad_pair.status_code == 400

        # Extensão não suportada
        bad_ext = client.post(
            "/api/convert",
            files={"files": ("programa.exe", b"MZ", "application/octet-stream")},
            data={"target_format": "pdf"},
        )
        assert bad_ext.status_code == 400

        # PDF escaneado -> MD falha com aviso claro
        scan_resp = client.post(
            "/api/convert",
            files={"files": ("scan.pdf", _make_scanned_pdf_bytes(), "application/pdf")},
            data={"target_format": "md"},
        )
        assert scan_resp.status_code == 202
        job = _wait_for_job(client, scan_resp.json()["job_id"])
        assert job["status"] == "error"
        assert "escaneado" in job["error"].lower() or "ocr" in job["error"].lower()

        # Job inexistente
        not_found = client.get("/api/jobs/id_que_nao_existe")
        assert not_found.status_code == 404
