from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from docx import Document
from PIL import Image

from app.converters import documents
from app.converters.base import ConversionError, is_valid_pdf

SAMPLE_MD = """# Relatório de Ação

Texto em português com acentuação: ação, coração, relatório e configuração.

- Primeiro item
- Segundo item

| Coluna A | Coluna B |
| --- | --- |
| Alfa | 123 |
| Beta | 456 |
"""


def _create_sample_docx(path: Path) -> Path:
    doc = Document()
    doc.add_heading("Relatório de Ação", level=1)
    doc.add_paragraph("Documento com acentuação: ação, coração e relatório final.")
    doc.add_paragraph("Item principal", style="List Bullet")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Coluna A"
    table.cell(0, 1).text = "Coluna B"
    table.cell(1, 0).text = "Alfa"
    table.cell(1, 1).text = "123"
    doc.save(str(path))
    return path


def _create_digital_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Relatorio de Acao", fontsize=18)
    page.insert_text(
        (72, 110),
        "Conteudo digital de teste com texto selecionavel para conversao offline.",
        fontsize=12,
    )
    page.insert_text((72, 140), "Item Alfa - 123", fontsize=12)
    doc.save(str(path))
    doc.close()
    return path


def _create_scanned_pdf(path: Path, tmp_path: Path) -> Path:
    img_path = tmp_path / "blank_scan.png"
    img = Image.new("RGB", (600, 800), color="white")
    img.save(str(img_path))

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(page.rect, filename=str(img_path))
    doc.save(str(path))
    doc.close()
    return path


def _create_encrypted_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Documento protegido")
    doc.save(
        str(path),
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="1234",
        owner_pw="5678",
    )
    doc.close()
    return path


def _extract_pdf_text(path: Path) -> str:
    with pymupdf.open(str(path)) as doc:
        return "\n".join(page.get_text("text") for page in doc)


def _assert_no_browser_chrome(text: str) -> None:
    for forbidden in ("file://", "conversor_edge", "input.html", "AppData", "sample"):
        assert forbidden not in text, f"Cabeçalho/rodapé do navegador vazou no PDF: {forbidden!r}"


def test_md_to_pdf(tmp_path: Path) -> None:
    src = tmp_path / "sample.md"
    dst = tmp_path / "out.pdf"
    src.write_text(SAMPLE_MD, encoding="utf-8")

    result = documents.convert_document(src, "pdf", dst)
    assert result.output_path == dst
    assert is_valid_pdf(dst)
    text = _extract_pdf_text(dst)
    assert "Relatório de Ação" in text
    assert "coração" in text
    assert "Alfa" in text
    _assert_no_browser_chrome(text)


def test_md_to_docx_pandoc(tmp_path: Path) -> None:
    src = tmp_path / "sample.md"
    dst = tmp_path / "out.docx"
    src.write_text(SAMPLE_MD, encoding="utf-8")

    result = documents.convert_document(src, "docx", dst)
    assert result.output_path == dst
    assert dst.is_file() and dst.stat().st_size > 0
    doc = Document(str(dst))
    all_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Relatório de Ação" in all_text
    assert "coração" in all_text
    assert len(doc.tables) == 1
    assert doc.tables[0].cell(1, 0).text.strip() == "Alfa"


def test_md_to_docx_fallback_without_pandoc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(documents, "find_pandoc_executable", lambda: None)
    src = tmp_path / "sample.md"
    dst = tmp_path / "out_fallback.docx"
    src.write_text(SAMPLE_MD, encoding="utf-8")

    result = documents.convert_document(src, "docx", dst)
    assert dst.is_file() and dst.stat().st_size > 0
    assert any("python-docx" in w for w in result.warnings)
    doc = Document(str(dst))
    all_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Relatório de Ação" in all_text
    assert len(doc.tables) == 1
    assert doc.tables[0].cell(1, 0).text.strip() == "Alfa"


def test_docx_to_pdf_dxpdf(tmp_path: Path) -> None:
    src = _create_sample_docx(tmp_path / "sample.docx")
    dst = tmp_path / "out.pdf"

    result = documents.convert_document(src, "pdf", dst)
    assert is_valid_pdf(dst)
    text = _extract_pdf_text(dst)
    assert "Relatório" in text or "Alfa" in text
    assert any("dxpdf" in w for w in result.warnings)
    _assert_no_browser_chrome(text)


def test_docx_to_pdf_fallback_mammoth_edge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(documents, "_try_dxpdf_convert", lambda src, dst: False)
    src = _create_sample_docx(tmp_path / "sample.docx")
    dst = tmp_path / "out_fallback.pdf"

    result = documents.convert_document(src, "pdf", dst)
    assert is_valid_pdf(dst)
    text = _extract_pdf_text(dst)
    assert "Relatório de Ação" in text
    assert "Alfa" in text
    assert any("fallback" in w.lower() for w in result.warnings)
    _assert_no_browser_chrome(text)


def test_docx_to_md_pandoc(tmp_path: Path) -> None:
    src = _create_sample_docx(tmp_path / "sample.docx")
    dst = tmp_path / "out.md"

    result = documents.convert_document(src, "md", dst)
    content = dst.read_text(encoding="utf-8")
    assert "Relatório de Ação" in content
    assert "Alfa" in content
    assert len(result.warnings) >= 1


def test_docx_to_md_fallback_without_pandoc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(documents, "find_pandoc_executable", lambda: None)
    src = _create_sample_docx(tmp_path / "sample.docx")
    dst = tmp_path / "out_fallback.md"

    result = documents.convert_document(src, "md", dst)
    content = dst.read_text(encoding="utf-8")
    assert "Relatório de Ação" in content
    assert "Alfa" in content
    assert len(result.warnings) >= 1


def test_pdf_to_md(tmp_path: Path) -> None:
    src = _create_digital_pdf(tmp_path / "sample.pdf")
    dst = tmp_path / "out.md"

    result = documents.convert_document(src, "md", dst)
    content = dst.read_text(encoding="utf-8")
    assert "Relatorio de Acao" in content
    assert "Alfa" in content
    assert len(result.warnings) >= 1


def test_pdf_to_docx(tmp_path: Path) -> None:
    src = _create_digital_pdf(tmp_path / "sample.pdf")
    dst = tmp_path / "out.docx"

    result = documents.convert_document(src, "docx", dst)
    assert dst.is_file() and dst.stat().st_size > 0
    doc = Document(str(dst))
    all_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Relatorio" in all_text
    assert "Alfa" in all_text
    assert len(result.warnings) >= 1


def test_pdf_scanned_raises_clear_error(tmp_path: Path) -> None:
    src = _create_scanned_pdf(tmp_path / "scanned.pdf", tmp_path)

    with pytest.raises(ConversionError) as exc_md:
        documents.convert_document(src, "md", tmp_path / "out.md")
    assert "escaneado" in str(exc_md.value).lower() or "ocr" in str(exc_md.value).lower()

    with pytest.raises(ConversionError) as exc_docx:
        documents.convert_document(src, "docx", tmp_path / "out.docx")
    assert "escaneado" in str(exc_docx.value).lower() or "ocr" in str(exc_docx.value).lower()


def test_pdf_encrypted_raises_clear_error(tmp_path: Path) -> None:
    src = _create_encrypted_pdf(tmp_path / "locked.pdf")

    with pytest.raises(ConversionError) as exc_info:
        documents.convert_document(src, "md", tmp_path / "out.md")
    msg = str(exc_info.value).lower()
    assert "senha" in msg or "protegido" in msg


def test_corrupted_files_raise_clear_error(tmp_path: Path) -> None:
    bad_pdf = tmp_path / "bad.pdf"
    bad_pdf.write_bytes(b"not a real pdf")
    with pytest.raises(ConversionError):
        documents.convert_document(bad_pdf, "md", tmp_path / "out.md")

    bad_docx = tmp_path / "bad.docx"
    bad_docx.write_bytes(b"not a real docx")
    with pytest.raises(ConversionError):
        documents.convert_document(bad_docx, "pdf", tmp_path / "out.pdf")
