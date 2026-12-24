from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pymupdf
import pymupdf4llm
from pdf2docx import Converter as Pdf2DocxConverter

from app.converters.base import (
    ConversionError,
    ConversionResult,
    ProgressCallback,
    emit_progress,
    is_valid_pdf,
)
from app.core.env_check import find_edge_executable
from app.core.registry import get_pair_warning


def html_to_pdf_via_edge(
    html_content: str,
    output_pdf: Path,
    on_progress: ProgressCallback | None = None,
) -> Path:
    """Renderiza HTML local em PDF usando Microsoft Edge headless (100% offline)."""
    edge_path = find_edge_executable()
    if not edge_path:
        raise ConversionError(
            "Microsoft Edge não foi encontrado no sistema. Ele é necessário para "
            "gerar PDF a partir de HTML/Markdown sem dependências pesadas."
        )

    output_pdf = Path(output_pdf).resolve()
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    if output_pdf.exists():
        output_pdf.unlink()

    emit_progress(on_progress, 45, "Renderizando PDF com Microsoft Edge offline...")
    with tempfile.TemporaryDirectory(prefix="conversor_edge_") as tmp_dir:
        tmp = Path(tmp_dir)
        html_path = tmp / "input.html"
        profile_dir = tmp / "profile"
        profile_dir.mkdir()
        html_path.write_text(html_content, encoding="utf-8")

        cmd = [
            edge_path,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--disable-extensions",
            f"--user-data-dir={profile_dir}",
            f"--print-to-pdf={output_pdf}",
            "--print-to-pdf-no-header",
            html_path.resolve().as_uri(),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ConversionError(
                "A geração do PDF demorou mais que o esperado e foi interrompida."
            ) from exc
        except Exception as exc:
            raise ConversionError(f"Falha ao executar Microsoft Edge headless: {exc}") from exc

        if not is_valid_pdf(output_pdf):
            detail = (proc.stderr or proc.stdout or "").strip()[:240]
            msg = "Não foi possível gerar um arquivo PDF válido via Edge headless."
            if detail:
                msg = f"{msg} Detalhe: {detail}"
            raise ConversionError(msg)

    emit_progress(on_progress, 95, "Finalizando PDF...")
    return output_pdf


def inspect_pdf(pdf_path: Path) -> dict[str, int | bool]:
    """Valida integridade, criptografia e presença de camada de texto em um PDF."""
    if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
        raise ConversionError("Arquivo PDF inválido ou vazio.")

    try:
        with pymupdf.open(str(pdf_path)) as doc:
            if doc.needs_pass:
                raise ConversionError(
                    "O arquivo PDF está protegido por senha e não pode ser convertido."
                )
            page_count = len(doc)
            if page_count == 0:
                raise ConversionError("O arquivo PDF não possui páginas válidas.")

            text_parts = []
            for page in doc:
                text_parts.append(page.get_text("text") or "")
            full_text = "".join(text_parts)
            return {
                "page_count": page_count,
                "has_text": bool(full_text.strip()),
            }
    except ConversionError:
        raise
    except Exception as exc:
        raise ConversionError(f"Arquivo PDF inválido ou corrompido: {exc}") from exc


def pdf_to_markdown(
    pdf_path: Path,
    output_md: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    """Converte PDF digital (com camada de texto) para Markdown via pymupdf4llm."""
    pdf_path = Path(pdf_path)
    output_md = Path(output_md)
    output_md.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 15, "Analisando estrutura do PDF...")
    info = inspect_pdf(pdf_path)
    if not info["has_text"]:
        raise ConversionError(
            "Este PDF parece ser escaneado (apenas imagens, sem camada de texto). "
            "Para manter o aplicativo leve, OCR não está incluído nesta versão."
        )

    emit_progress(on_progress, 50, "Extraindo conteúdo para Markdown...")
    try:
        md_text = pymupdf4llm.to_markdown(str(pdf_path))
    except Exception as exc:
        raise ConversionError(f"Falha ao converter PDF para Markdown: {exc}") from exc

    if not md_text or not md_text.strip():
        raise ConversionError(
            "Nenhum texto pôde ser extraído deste PDF para gerar Markdown."
        )

    output_md.write_text(md_text, encoding="utf-8")
    emit_progress(on_progress, 100, "Conversão concluída.")

    warnings: list[str] = []
    pair_warning = get_pair_warning("pdf", "md")
    if pair_warning:
        warnings.append(pair_warning)

    return ConversionResult(output_path=output_md, warnings=warnings)


def pdf_to_docx(
    pdf_path: Path,
    output_docx: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    """Converte PDF digital para DOCX editável via pdf2docx."""
    pdf_path = Path(pdf_path)
    output_docx = Path(output_docx)
    output_docx.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 15, "Analisando estrutura do PDF...")
    info = inspect_pdf(pdf_path)
    if not info["has_text"]:
        raise ConversionError(
            "Este PDF parece ser escaneado (apenas imagens, sem camada de texto). "
            "Para manter o aplicativo leve, OCR não está incluído nesta versão."
        )

    emit_progress(on_progress, 45, "Reconstruindo documento Word (.docx)...")
    cv: Pdf2DocxConverter | None = None
    try:
        cv = Pdf2DocxConverter(str(pdf_path))
        cv.convert(str(output_docx))
    except Exception as exc:
        raise ConversionError(f"Falha ao converter PDF para DOCX: {exc}") from exc
    finally:
        if cv is not None:
            cv.close()

    if not output_docx.is_file() or output_docx.stat().st_size == 0:
        raise ConversionError("Não foi possível gerar um arquivo DOCX válido a partir do PDF.")

    emit_progress(on_progress, 100, "Conversão concluída.")

    warnings: list[str] = []
    pair_warning = get_pair_warning("pdf", "docx")
    if pair_warning:
        warnings.append(pair_warning)

    return ConversionResult(output_path=output_docx, warnings=warnings)


def pdf_to_txt(
    pdf_path: Path,
    output_txt: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    """Extrai texto simples de um PDF digital (com camada de texto)."""
    pdf_path = Path(pdf_path)
    output_txt = Path(output_txt)
    output_txt.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 15, "Analisando estrutura do PDF...")
    info = inspect_pdf(pdf_path)
    if not info["has_text"]:
        raise ConversionError(
            "Este PDF parece ser escaneado (apenas imagens, sem camada de texto). "
            "Para manter o aplicativo leve, OCR não está incluído nesta versão."
        )

    emit_progress(on_progress, 55, "Extraindo texto do PDF...")
    try:
        with pymupdf.open(str(pdf_path)) as doc:
            pages = [(page.get_text("text") or "").strip() for page in doc]
        content = "\n\n".join(p for p in pages if p)
    except Exception as exc:
        raise ConversionError(f"Falha ao extrair texto do PDF: {exc}") from exc

    if not content.strip():
        raise ConversionError("Nenhum texto pôde ser extraído deste PDF.")

    output_txt.write_text(content, encoding="utf-8")
    emit_progress(on_progress, 100, "Conversão concluída.")

    warnings: list[str] = []
    pair_warning = get_pair_warning("pdf", "txt")
    if pair_warning:
        warnings.append(pair_warning)

    return ConversionResult(output_path=output_txt, warnings=warnings)
