from __future__ import annotations

import html
import importlib
import re
import subprocess
from pathlib import Path

import mammoth
import markdown
import markdownify
from bs4 import BeautifulSoup
from docx import Document

from app.converters.base import (
    ConversionError,
    ConversionResult,
    ProgressCallback,
    emit_progress,
    is_valid_pdf,
    read_text_safe,
)
from app.converters.pdf_engine import (
    html_to_pdf_via_edge,
    pdf_to_docx,
    pdf_to_markdown,
    pdf_to_txt,
)
from app.core.env_check import find_pandoc_executable
from app.core.registry import get_pair_warning, normalize_ext

DOCUMENT_CSS = """
@page {
    size: A4;
    margin: 18mm;
}
* {
    box-sizing: border-box;
}
body {
    font-family: "Segoe UI", Arial, sans-serif;
    font-size: 11pt;
    line-height: 1.55;
    color: #1f2937;
    margin: 0;
    padding: 0;
}
h1, h2, h3, h4, h5, h6 {
    color: #111827;
    margin-top: 1.25em;
    margin-bottom: 0.45em;
    line-height: 1.25;
    page-break-after: avoid;
}
h1 { font-size: 20pt; border-bottom: 1px solid #d1d5db; padding-bottom: 0.2em; }
h2 { font-size: 15pt; border-bottom: 1px solid #e5e7eb; padding-bottom: 0.15em; }
h3 { font-size: 12.5pt; }
p { margin: 0.5em 0 0.8em; }
ul, ol { margin: 0.4em 0 0.8em; padding-left: 1.5em; }
li { margin: 0.2em 0; }
blockquote {
    margin: 0.8em 0;
    padding: 0.5em 1em;
    border-left: 3px solid #6b7280;
    background: #f9fafb;
    color: #374151;
}
code {
    font-family: "Cascadia Mono", Consolas, monospace;
    font-size: 9.5pt;
    background: #f3f4f6;
    padding: 0.1em 0.35em;
    border-radius: 3px;
}
pre {
    background: #f3f4f6;
    border: 1px solid #e5e7eb;
    border-radius: 6px;
    padding: 0.8em 1em;
    overflow-x: auto;
    page-break-inside: avoid;
}
pre code {
    background: transparent;
    padding: 0;
}
table {
    border-collapse: collapse;
    width: 100%;
    margin: 0.8em 0 1em;
    page-break-inside: avoid;
}
th, td {
    border: 1px solid #d1d5db;
    padding: 6px 10px;
    text-align: left;
    vertical-align: top;
}
th {
    background: #f3f4f6;
    font-weight: 600;
}
img {
    max-width: 100%;
    height: auto;
}
a {
    color: #1d4ed8;
    text-decoration: underline;
}
hr {
    border: 0;
    border-top: 1px solid #d1d5db;
    margin: 1.2em 0;
}
""".strip()


def wrap_html_document(body_html: str, title: str = "Documento") -> str:
    safe_title = html.escape(title)
    return (
        "<!doctype html>"
        '<html lang="pt-BR">'
        "<head>"
        '<meta charset="utf-8">'
        f"<title>{safe_title}</title>"
        f"<style>{DOCUMENT_CSS}</style>"
        "</head>"
        f"<body>{body_html}</body>"
        "</html>"
    )


def _validate_docx_readable(src_path: Path) -> None:
    if not src_path.is_file() or src_path.stat().st_size == 0:
        raise ConversionError("Arquivo DOCX inválido ou vazio.")
    try:
        Document(str(src_path))
    except Exception as exc:
        raise ConversionError(f"Arquivo DOCX inválido ou corrompido: {exc}") from exc


def _run_pandoc(args: list[str], output_path: Path) -> bool:
    pandoc_exe = find_pandoc_executable()
    if not pandoc_exe:
        return False
    try:
        proc = subprocess.run(
            [pandoc_exe, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
        return (
            proc.returncode == 0
            and output_path.is_file()
            and output_path.stat().st_size > 0
        )
    except Exception:
        return False


def _markdown_to_docx_fallback(md_text: str, output_docx: Path) -> None:
    """Conversão simples de Markdown para DOCX usando python-docx (sem Pandoc)."""
    doc = Document()
    lines = md_text.splitlines()
    i = 0
    in_code = False
    code_lines: list[str] = []

    while i < len(lines):
        raw_line = lines[i]
        stripped = raw_line.strip()

        if stripped.startswith("```"):
            if in_code:
                para = doc.add_paragraph("\n".join(code_lines))
                if para.runs:
                    para.runs[0].font.name = "Consolas"
                code_lines = []
                in_code = False
            else:
                in_code = True
            i += 1
            continue

        if in_code:
            code_lines.append(raw_line)
            i += 1
            continue

        if not stripped:
            i += 1
            continue

        # Tabelas simples em Markdown
        if stripped.startswith("|") and stripped.endswith("|"):
            table_rows: list[list[str]] = []
            while i < len(lines):
                row_line = lines[i].strip()
                if not (row_line.startswith("|") and row_line.endswith("|")):
                    break
                cells = [c.strip() for c in row_line.strip("|").split("|")]
                # Ignora linha separadora | --- | --- |
                if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) for c in cells):
                    i += 1
                    continue
                table_rows.append(cells)
                i += 1
            if table_rows:
                cols = max(len(r) for r in table_rows)
                table = doc.add_table(rows=len(table_rows), cols=cols)
                table.style = "Table Grid"
                for r_idx, row_cells in enumerate(table_rows):
                    for c_idx, val in enumerate(row_cells):
                        table.cell(r_idx, c_idx).text = val
            continue

        heading_match = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if heading_match:
            level = min(len(heading_match.group(1)), 6)
            doc.add_heading(heading_match.group(2).strip(), level=level)
            i += 1
            continue

        if re.match(r"^[-*+]\s+", stripped):
            doc.add_paragraph(re.sub(r"^[-*+]\s+", "", stripped), style="List Bullet")
            i += 1
            continue

        if re.match(r"^\d+\.\s+", stripped):
            doc.add_paragraph(re.sub(r"^\d+\.\s+", "", stripped), style="List Number")
            i += 1
            continue

        if stripped.startswith(">"):
            doc.add_paragraph(stripped.lstrip(">").strip())
            i += 1
            continue

        doc.add_paragraph(stripped)
        i += 1

    if code_lines:
        para = doc.add_paragraph("\n".join(code_lines))
        if para.runs:
            para.runs[0].font.name = "Consolas"

    doc.save(str(output_docx))


def _try_dxpdf_convert(src_docx: Path, output_pdf: Path) -> bool:
    """Tenta converter DOCX -> PDF via dxpdf; retorna False se indisponível ou falhar."""
    try:
        dxpdf = importlib.import_module("dxpdf")
    except Exception:
        return False

    try:
        if output_pdf.exists():
            output_pdf.unlink()
        if hasattr(dxpdf, "convert_file"):
            dxpdf.convert_file(str(src_docx), str(output_pdf))
        elif hasattr(dxpdf, "convert"):
            result = dxpdf.convert(str(src_docx), str(output_pdf))
            if isinstance(result, (bytes, bytearray)) and not output_pdf.exists():
                output_pdf.write_bytes(result)
        else:
            return False
        return is_valid_pdf(output_pdf)
    except Exception:
        return False


def md_to_pdf(
    src_md: Path,
    output_pdf: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_md = Path(src_md)
    output_pdf = Path(output_pdf)

    emit_progress(on_progress, 15, "Lendo arquivo Markdown...")
    md_text = read_text_safe(src_md)

    emit_progress(on_progress, 30, "Convertendo Markdown para HTML tipográfico...")
    body_html = markdown.markdown(
        md_text,
        extensions=["extra", "tables", "fenced_code", "sane_lists"],
    )
    full_html = wrap_html_document(body_html, title=src_md.stem)

    html_to_pdf_via_edge(full_html, output_pdf, on_progress=on_progress)
    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_pdf)


def md_to_docx(
    src_md: Path,
    output_docx: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_md = Path(src_md)
    output_docx = Path(output_docx)
    output_docx.parent.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []

    emit_progress(on_progress, 20, "Lendo arquivo Markdown...")
    md_text = read_text_safe(src_md)

    emit_progress(on_progress, 50, "Gerando documento Word (.docx)...")
    used_pandoc = _run_pandoc(
        [str(src_md), "-f", "gfm", "-t", "docx", "-o", str(output_docx)],
        output_docx,
    )
    if not used_pandoc:
        try:
            _markdown_to_docx_fallback(md_text, output_docx)
        except Exception as exc:
            raise ConversionError(f"Falha ao converter Markdown para DOCX: {exc}") from exc
        warnings.append(
            "Pandoc não utilizado; a conversão usou fallback python-docx básico."
        )

    if not output_docx.is_file() or output_docx.stat().st_size == 0:
        raise ConversionError("Não foi possível gerar um arquivo DOCX válido.")

    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_docx, warnings=warnings)


def docx_to_md(
    src_docx: Path,
    output_md: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_docx = Path(src_docx)
    output_md = Path(output_md)
    output_md.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 15, "Validando documento Word...")
    _validate_docx_readable(src_docx)

    emit_progress(on_progress, 50, "Extraindo conteúdo para Markdown...")
    used_pandoc = _run_pandoc(
        [str(src_docx), "-f", "docx", "-t", "gfm", "--wrap=none", "-o", str(output_md)],
        output_md,
    )
    if not used_pandoc:
        try:
            with src_docx.open("rb") as fh:
                result = mammoth.convert_to_html(fh)
            md_text = markdownify.markdownify(result.value, heading_style="ATX")
            output_md.write_text(md_text, encoding="utf-8")
        except Exception as exc:
            raise ConversionError(f"Falha ao converter DOCX para Markdown: {exc}") from exc

    if not output_md.is_file():
        raise ConversionError("Não foi possível gerar o arquivo Markdown.")

    warnings: list[str] = []
    pair_warning = get_pair_warning("docx", "md")
    if pair_warning:
        warnings.append(pair_warning)

    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_md, warnings=warnings)


def docx_to_pdf(
    src_docx: Path,
    output_pdf: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_docx = Path(src_docx)
    output_pdf = Path(output_pdf)
    output_pdf.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 15, "Validando documento Word...")
    _validate_docx_readable(src_docx)

    emit_progress(on_progress, 40, "Convertendo DOCX para PDF offline...")
    if _try_dxpdf_convert(src_docx, output_pdf):
        warnings: list[str] = []
        pair_warning = get_pair_warning("docx", "pdf", dxpdf_available=True)
        if pair_warning:
            warnings.append(pair_warning)
        emit_progress(on_progress, 100, "Conversão concluída.")
        return ConversionResult(output_path=output_pdf, warnings=warnings)

    # Fallback offline: mammoth -> HTML -> Edge headless PDF
    emit_progress(on_progress, 45, "Usando fallback offline (mammoth + Edge)...")
    try:
        with src_docx.open("rb") as fh:
            result = mammoth.convert_to_html(fh)
        full_html = wrap_html_document(result.value, title=src_docx.stem)
    except Exception as exc:
        raise ConversionError(f"Falha ao converter DOCX para PDF: {exc}") from exc

    html_to_pdf_via_edge(full_html, output_pdf, on_progress=on_progress)

    warnings = []
    pair_warning = get_pair_warning("docx", "pdf", dxpdf_available=False)
    if pair_warning:
        warnings.append(pair_warning)
    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_pdf, warnings=warnings)


def _html_to_clean_text(raw_html: str) -> str:
    soup = BeautifulSoup(raw_html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text("\n")
    lines = [line.strip() for line in text.splitlines()]
    collapsed = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    return collapsed.strip()


def _txt_to_html_body(text: str) -> str:
    paragraphs = re.split(r"\r?\n\s*\r?\n", text.strip()) if text.strip() else []
    if not paragraphs:
        return "<p></p>"
    rendered = []
    for para in paragraphs:
        escaped = html.escape(para).replace("\r\n", "\n").replace("\n", "<br>")
        rendered.append(f"<p>{escaped}</p>")
    return "\n".join(rendered)


def md_to_html(
    src_md: Path,
    output_html: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_md = Path(src_md)
    output_html = Path(output_html)
    output_html.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 25, "Lendo arquivo Markdown...")
    md_text = read_text_safe(src_md)
    emit_progress(on_progress, 65, "Gerando HTML...")
    body_html = markdown.markdown(
        md_text,
        extensions=["extra", "tables", "fenced_code", "sane_lists"],
    )
    output_html.write_text(wrap_html_document(body_html, title=src_md.stem), encoding="utf-8")
    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_html)


def md_to_txt(
    src_md: Path,
    output_txt: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_md = Path(src_md)
    output_txt = Path(output_txt)
    output_txt.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 30, "Lendo arquivo Markdown...")
    md_text = read_text_safe(src_md)
    emit_progress(on_progress, 70, "Removendo marcação Markdown...")
    body_html = markdown.markdown(
        md_text,
        extensions=["extra", "tables", "fenced_code", "sane_lists"],
    )
    plain = _html_to_clean_text(body_html)
    output_txt.write_text(plain, encoding="utf-8")
    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_txt)


def docx_to_html(
    src_docx: Path,
    output_html: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_docx = Path(src_docx)
    output_html = Path(output_html)
    output_html.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 20, "Validando documento Word...")
    _validate_docx_readable(src_docx)
    emit_progress(on_progress, 55, "Convertendo DOCX para HTML...")
    try:
        with src_docx.open("rb") as fh:
            result = mammoth.convert_to_html(fh)
        full_html = wrap_html_document(result.value, title=src_docx.stem)
    except Exception as exc:
        raise ConversionError(f"Falha ao converter DOCX para HTML: {exc}") from exc

    output_html.write_text(full_html, encoding="utf-8")
    warnings: list[str] = []
    pair_warning = get_pair_warning("docx", "html")
    if pair_warning:
        warnings.append(pair_warning)
    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_html, warnings=warnings)


def docx_to_txt(
    src_docx: Path,
    output_txt: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_docx = Path(src_docx)
    output_txt = Path(output_txt)
    output_txt.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 20, "Validando documento Word...")
    _validate_docx_readable(src_docx)
    emit_progress(on_progress, 60, "Extraindo texto do DOCX...")
    try:
        doc = Document(str(src_docx))
        parts: list[str] = []
        for para in doc.paragraphs:
            if para.text.strip():
                parts.append(para.text)
        for table in doc.tables:
            for row in table.rows:
                cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
        output_txt.write_text("\n\n".join(parts), encoding="utf-8")
    except Exception as exc:
        raise ConversionError(f"Falha ao extrair texto do DOCX: {exc}") from exc

    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_txt)


def txt_to_md(
    src_txt: Path,
    output_md: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_txt = Path(src_txt)
    output_md = Path(output_md)
    output_md.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 35, "Lendo arquivo de texto...")
    text = read_text_safe(src_txt)
    output_md.write_text(text, encoding="utf-8")
    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_md)


def txt_to_html(
    src_txt: Path,
    output_html: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_txt = Path(src_txt)
    output_html = Path(output_html)
    output_html.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 35, "Lendo arquivo de texto...")
    text = read_text_safe(src_txt)
    body_html = _txt_to_html_body(text)
    output_html.write_text(wrap_html_document(body_html, title=src_txt.stem), encoding="utf-8")
    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_html)


def txt_to_pdf(
    src_txt: Path,
    output_pdf: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_txt = Path(src_txt)
    output_pdf = Path(output_pdf)

    emit_progress(on_progress, 20, "Lendo arquivo de texto...")
    text = read_text_safe(src_txt)
    full_html = wrap_html_document(_txt_to_html_body(text), title=src_txt.stem)
    html_to_pdf_via_edge(full_html, output_pdf, on_progress=on_progress)
    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_pdf)


def txt_to_docx(
    src_txt: Path,
    output_docx: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_txt = Path(src_txt)
    output_docx = Path(output_docx)
    output_docx.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 25, "Lendo arquivo de texto...")
    text = read_text_safe(src_txt)
    emit_progress(on_progress, 65, "Gerando documento Word (.docx)...")
    try:
        doc = Document()
        paragraphs = re.split(r"\r?\n\s*\r?\n", text) if text else []
        for para in paragraphs:
            doc.add_paragraph(para.replace("\r\n", "\n"))
        doc.save(str(output_docx))
    except Exception as exc:
        raise ConversionError(f"Falha ao converter TXT para DOCX: {exc}") from exc

    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_docx)


def _strip_scripts(raw_html: str) -> str:
    soup = BeautifulSoup(raw_html, "html.parser")
    for tag in soup(["script", "noscript"]):
        tag.decompose()
    return str(soup)


def html_to_pdf(
    src_html: Path,
    output_pdf: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_html = Path(src_html)
    output_pdf = Path(output_pdf)

    emit_progress(on_progress, 20, "Lendo arquivo HTML...")
    raw_html = _strip_scripts(read_text_safe(src_html))
    if re.search(r"<html[\s>]", raw_html, flags=re.IGNORECASE):
        if not re.search(r"charset\s*=", raw_html, flags=re.IGNORECASE):
            if re.search(r"<head[\s>]", raw_html, flags=re.IGNORECASE):
                full_html = re.sub(
                    r"(<head[^>]*>)",
                    r'\1<meta charset="utf-8">',
                    raw_html,
                    count=1,
                    flags=re.IGNORECASE,
                )
            else:
                full_html = re.sub(
                    r"(<html[^>]*>)",
                    r'\1<head><meta charset="utf-8"></head>',
                    raw_html,
                    count=1,
                    flags=re.IGNORECASE,
                )
        else:
            full_html = raw_html
    else:
        full_html = wrap_html_document(raw_html, title=src_html.stem)

    html_to_pdf_via_edge(full_html, output_pdf, on_progress=on_progress)
    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_pdf)


def html_to_md(
    src_html: Path,
    output_md: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_html = Path(src_html)
    output_md = Path(output_md)
    output_md.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 25, "Lendo arquivo HTML...")
    raw_html = read_text_safe(src_html)
    emit_progress(on_progress, 65, "Convertendo HTML para Markdown...")
    md_text = markdownify.markdownify(raw_html, heading_style="ATX")
    output_md.write_text(md_text, encoding="utf-8")
    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_md)


def html_to_docx(
    src_html: Path,
    output_docx: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_html = Path(src_html)
    output_docx = Path(output_docx)
    output_docx.parent.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []

    emit_progress(on_progress, 20, "Lendo arquivo HTML...")
    raw_html = read_text_safe(src_html)
    emit_progress(on_progress, 55, "Gerando documento Word (.docx)...")
    used_pandoc = _run_pandoc(
        [str(src_html), "-f", "html", "-t", "docx", "-o", str(output_docx)],
        output_docx,
    )
    if not used_pandoc:
        try:
            md_text = markdownify.markdownify(raw_html, heading_style="ATX")
            _markdown_to_docx_fallback(md_text, output_docx)
        except Exception as exc:
            raise ConversionError(f"Falha ao converter HTML para DOCX: {exc}") from exc
        warnings.append(
            "Pandoc não utilizado; a conversão usou fallback python-docx básico."
        )

    if not output_docx.is_file() or output_docx.stat().st_size == 0:
        raise ConversionError("Não foi possível gerar um arquivo DOCX válido.")

    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_docx, warnings=warnings)


def html_to_txt(
    src_html: Path,
    output_txt: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_html = Path(src_html)
    output_txt = Path(output_txt)
    output_txt.parent.mkdir(parents=True, exist_ok=True)

    emit_progress(on_progress, 30, "Lendo arquivo HTML...")
    raw_html = read_text_safe(src_html)
    emit_progress(on_progress, 70, "Extraindo texto limpo...")
    output_txt.write_text(_html_to_clean_text(raw_html), encoding="utf-8")
    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_txt)


def convert_document(
    src_path: Path,
    dst_ext: str,
    output_path: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    """Despacha conversões de documentos (MD, PDF, DOCX, TXT e HTML)."""
    src_path = Path(src_path)
    output_path = Path(output_path)
    src_ext = normalize_ext(src_path.suffix)
    dst = normalize_ext(dst_ext)

    handlers = {
        ("md", "pdf"): md_to_pdf,
        ("md", "docx"): md_to_docx,
        ("md", "html"): md_to_html,
        ("md", "txt"): md_to_txt,
        ("docx", "md"): docx_to_md,
        ("docx", "pdf"): docx_to_pdf,
        ("docx", "html"): docx_to_html,
        ("docx", "txt"): docx_to_txt,
        ("pdf", "md"): pdf_to_markdown,
        ("pdf", "docx"): pdf_to_docx,
        ("pdf", "txt"): pdf_to_txt,
        ("txt", "md"): txt_to_md,
        ("txt", "pdf"): txt_to_pdf,
        ("txt", "docx"): txt_to_docx,
        ("txt", "html"): txt_to_html,
        ("html", "pdf"): html_to_pdf,
        ("html", "md"): html_to_md,
        ("html", "docx"): html_to_docx,
        ("html", "txt"): html_to_txt,
    }

    handler = handlers.get((src_ext, dst))
    if handler is None:
        raise ConversionError(
            f"Conversão de documento não suportada: {src_ext.upper()} → {dst.upper()}."
        )

    return handler(src_path, output_path, on_progress=on_progress)
