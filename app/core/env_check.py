from __future__ import annotations

import importlib
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from app.core.schemas import EngineCheckResult, EnvReport

REQUIRED_LIBRARIES: tuple[tuple[str, str], ...] = (
    ("fastapi", "fastapi"),
    ("uvicorn", "uvicorn"),
    ("python-multipart", "multipart"),
    ("pymupdf", "pymupdf"),
    ("pymupdf4llm", "pymupdf4llm"),
    ("pdf2docx", "pdf2docx"),
    ("python-docx", "docx"),
    ("markdown", "markdown"),
    ("mammoth", "mammoth"),
    ("markdownify", "markdownify"),
    ("Pillow", "PIL"),
    ("openpyxl", "openpyxl"),
)


def find_edge_executable() -> str | None:
    """Localiza o executável do Microsoft Edge no Windows."""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return shutil.which("msedge") or shutil.which("msedge.exe")


def find_pandoc_executable() -> str | None:
    """Localiza o executável do Pandoc no PATH ou instalação local do usuário."""
    found = shutil.which("pandoc") or shutil.which("pandoc.exe")
    if found:
        return found
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        candidate = Path(local_app_data) / "Pandoc" / "pandoc.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def _get_cli_version(executable: str, args: list[str]) -> str | None:
    try:
        proc = subprocess.run(
            [executable, *args],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        output = (proc.stdout or proc.stderr or "").strip()
        return output.splitlines()[0] if output else None
    except Exception:
        return None


def _is_valid_pdf(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size == 0:
        return False
    with path.open("rb") as fh:
        return fh.read(5) == b"%PDF-"


def run_edge_pdf_smoke_test(edge_path: str) -> tuple[bool, str]:
    """Valida geração offline de PDF via Microsoft Edge headless."""
    with tempfile.TemporaryDirectory(prefix="conversor_edge_test_") as tmp_dir:
        tmp = Path(tmp_dir)
        html_path = tmp / "sample.html"
        pdf_path = tmp / "sample.pdf"
        profile_dir = tmp / "profile"
        profile_dir.mkdir()

        html_path.write_text(
            "<!doctype html><html><head><meta charset='utf-8'></head>"
            "<body><h1>Teste Offline</h1><p>Edge headless PDF.</p></body></html>",
            encoding="utf-8",
        )

        cmd = [
            edge_path,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--disable-extensions",
            f"--user-data-dir={profile_dir}",
            f"--print-to-pdf={pdf_path}",
            "--print-to-pdf-no-header",
            html_path.resolve().as_uri(),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except Exception as exc:
            return False, f"Falha ao executar Edge headless: {exc}"

        if _is_valid_pdf(pdf_path):
            size = pdf_path.stat().st_size
            return True, f"PDF gerado com sucesso ({size} bytes)."

        stderr = (proc.stderr or proc.stdout or "").strip()
        return (
            False,
            f"Edge saiu com código {proc.returncode} sem gerar PDF válido. {stderr[:300]}".strip(),
        )


def _convert_with_dxpdf(docx_path: Path, pdf_path: Path) -> None:
    """Tenta invocar a API pública do dxpdf para converter DOCX em PDF."""
    dxpdf = importlib.import_module("dxpdf")
    if hasattr(dxpdf, "convert_file"):
        dxpdf.convert_file(str(docx_path), str(pdf_path))
        return
    if hasattr(dxpdf, "convert"):
        result = dxpdf.convert(str(docx_path), str(pdf_path))
        if isinstance(result, (bytes, bytearray)) and not pdf_path.exists():
            pdf_path.write_bytes(result)
        return
    if hasattr(dxpdf, "docx_to_pdf"):
        result = dxpdf.docx_to_pdf(str(docx_path), str(pdf_path))
        if isinstance(result, (bytes, bytearray)) and not pdf_path.exists():
            pdf_path.write_bytes(result)
        return
    raise AttributeError(
        f"API pública não reconhecida em dxpdf: {dir(dxpdf)}"
    )


def run_dxpdf_smoke_test() -> tuple[bool, str]:
    """Valida conversão real DOCX -> PDF com dxpdf, caso instalado."""
    try:
        from docx import Document
    except Exception as exc:
        return False, f"python-docx indisponível para smoke test: {exc}"

    with tempfile.TemporaryDirectory(prefix="conversor_dxpdf_test_") as tmp_dir:
        tmp = Path(tmp_dir)
        docx_path = tmp / "sample.docx"
        pdf_path = tmp / "sample.pdf"

        doc = Document()
        doc.add_heading("Teste Offline", level=1)
        doc.add_paragraph("Smoke test dxpdf DOCX para PDF.")
        doc.save(str(docx_path))

        try:
            _convert_with_dxpdf(docx_path, pdf_path)
        except Exception as exc:
            return False, f"Falha no smoke test do dxpdf: {exc}"

        if _is_valid_pdf(pdf_path):
            size = pdf_path.stat().st_size
            return True, f"PDF gerado via dxpdf ({size} bytes)."

        return False, "dxpdf executou sem gerar um arquivo PDF válido."


def _get_pkg_version(dist_name: str) -> str | None:
    try:
        return importlib.metadata.version(dist_name)
    except importlib.metadata.PackageNotFoundError:
        return None


def check_library(dist_name: str, import_name: str, required: bool = True) -> EngineCheckResult:
    try:
        importlib.import_module(import_name)
        return EngineCheckResult(
            name=dist_name,
            available=True,
            required=required,
            version=_get_pkg_version(dist_name),
        )
    except Exception as exc:
        return EngineCheckResult(
            name=dist_name,
            available=False,
            required=required,
            detail=str(exc),
        )


def collect_env_report(run_smoke_tests: bool = True) -> EnvReport:
    edge_path = find_edge_executable()
    if edge_path:
        smoke_ok: bool | None = None
        detail = None
        if run_smoke_tests:
            smoke_ok, detail = run_edge_pdf_smoke_test(edge_path)
        edge_result = EngineCheckResult(
            name="Microsoft Edge (headless PDF)",
            available=True if smoke_ok is not False else False,
            required=True,
            path=edge_path,
            smoke_test_ok=smoke_ok,
            detail=detail,
        )
    else:
        edge_result = EngineCheckResult(
            name="Microsoft Edge (headless PDF)",
            available=False,
            required=True,
            smoke_test_ok=False if run_smoke_tests else None,
            detail="msedge.exe não encontrado.",
        )

    pandoc_path = find_pandoc_executable()
    if pandoc_path:
        pandoc_result = EngineCheckResult(
            name="Pandoc",
            available=True,
            required=False,
            version=_get_cli_version(pandoc_path, ["--version"]),
            path=pandoc_path,
        )
    else:
        pandoc_result = EngineCheckResult(
            name="Pandoc",
            available=False,
            required=False,
            detail="pandoc.exe não encontrado (fallback Python será utilizado).",
        )

    dxpdf_result = check_library("dxpdf", "dxpdf", required=False)
    if dxpdf_result.available and run_smoke_tests:
        ok, detail = run_dxpdf_smoke_test()
        dxpdf_result.smoke_test_ok = ok
        dxpdf_result.detail = detail
        if not ok:
            dxpdf_result.available = False
    elif not dxpdf_result.available:
        dxpdf_result.detail = (
            "dxpdf não instalado; DOCX -> PDF usará fallback mammoth + Edge headless."
        )

    libraries = [
        check_library(dist_name, import_name, required=True)
        for dist_name, import_name in REQUIRED_LIBRARIES
    ]

    all_required_ok = edge_result.available and all(
        lib.available for lib in libraries if lib.required
    )

    return EnvReport(
        python_version=sys.version.split()[0],
        python_executable=sys.executable,
        all_required_ok=all_required_ok,
        dxpdf_available=dxpdf_result.available,
        edge=edge_result,
        pandoc=pandoc_result,
        dxpdf=dxpdf_result,
        libraries=libraries,
    )


def main() -> int:
    report = collect_env_report(run_smoke_tests=True)
    print(json.dumps(report.model_dump(), indent=2, ensure_ascii=False))
    return 0 if report.all_required_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
