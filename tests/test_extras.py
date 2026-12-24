from __future__ import annotations

import csv
import json
import zipfile
from pathlib import Path

import openpyxl
import pymupdf
import pytest
from docx import Document
from PIL import Image

from app.converters import dispatcher
from app.converters.base import ConversionError, is_valid_pdf
from app.core.registry import FORMAT_MAP


def _create_rgba_png(path: Path, color: tuple[int, int, int, int] = (255, 0, 0, 128)) -> Path:
    img = Image.new("RGBA", (120, 80), color)
    img.save(str(path), format="PNG")
    return path


def _create_rgb_image(path: Path, fmt: str, color: tuple[int, int, int] = (20, 120, 220)) -> Path:
    img = Image.new("RGB", (300, 200), color)
    img.save(str(path), format=fmt)
    return path


def _create_sample_docx(path: Path) -> Path:
    doc = Document()
    doc.add_heading("Título de Teste", level=1)
    doc.add_paragraph("Conteúdo com ação e coração.")
    doc.save(str(path))
    return path


def _create_multipage_pdf(path: Path, pages: int = 2, text: bool = True) -> Path:
    doc = pymupdf.open()
    for i in range(1, pages + 1):
        page = doc.new_page()
        if text:
            page.insert_text((72, 72), f"Pagina {i} - Relatorio", fontsize=16)
        else:
            # Desenho vetorial sem camada de texto (simula PDF escaneado)
            page.draw_rect(pymupdf.Rect(50, 50, 250, 200), fill=(0.2, 0.5, 0.8))
    doc.save(str(path))
    doc.close()
    return path


# --- Imagens ---

def test_image_conversions_chain(tmp_path: Path) -> None:
    png = _create_rgba_png(tmp_path / "alpha.png")

    jpg_res = dispatcher.convert_files([png], "jpg", tmp_path / "out1")
    assert jpg_res.output_path.suffix == ".jpg"
    with Image.open(jpg_res.output_path) as im:
        assert im.format == "JPEG"
        assert im.mode == "RGB"

    webp_res = dispatcher.convert_files([jpg_res.output_path], "webp", tmp_path / "out2")
    assert webp_res.output_path.suffix == ".webp"
    with Image.open(webp_res.output_path) as im:
        assert im.format == "WEBP"

    bmp_res = dispatcher.convert_files([webp_res.output_path], "bmp", tmp_path / "out3")
    assert bmp_res.output_path.suffix == ".bmp"
    with Image.open(bmp_res.output_path) as im:
        assert im.format == "BMP"

    big_png = _create_rgb_image(tmp_path / "big.png", "PNG")
    ico_res = dispatcher.convert_files([big_png], "ico", tmp_path / "out4")
    assert ico_res.output_path.suffix == ".ico"
    with Image.open(ico_res.output_path) as im:
        assert im.format == "ICO"
        assert im.width <= 256 and im.height <= 256


def test_images_to_pdf_single_and_multi(tmp_path: Path) -> None:
    img1 = _create_rgba_png(tmp_path / "img1.png", (255, 0, 0, 100))
    img2 = _create_rgb_image(tmp_path / "img2.jpg", "JPEG", (0, 150, 50))

    single = dispatcher.convert_files([img1], "pdf", tmp_path / "single")
    assert is_valid_pdf(single.output_path)
    with pymupdf.open(str(single.output_path)) as doc:
        assert len(doc) == 1

    multi = dispatcher.convert_files([img1, img2], "pdf", tmp_path / "multi")
    assert is_valid_pdf(multi.output_path)
    assert multi.output_path.name.endswith("_combinado.pdf")
    with pymupdf.open(str(multi.output_path)) as doc:
        assert len(doc) == 2


def test_pdf_to_images_single_and_scanned_multipage(tmp_path: Path) -> None:
    single_pdf = _create_multipage_pdf(tmp_path / "one.pdf", pages=1, text=True)
    res_single = dispatcher.convert_files([single_pdf], "png", tmp_path / "out_single")
    assert res_single.output_path.suffix == ".png"
    with Image.open(res_single.output_path) as im:
        assert im.format == "PNG"

    # PDF sem texto (escaneado) DEVE converter para imagem normalmente
    scanned_pdf = _create_multipage_pdf(tmp_path / "scan2.pdf", pages=2, text=False)
    res_multi = dispatcher.convert_files([scanned_pdf], "jpg", tmp_path / "out_multi")
    assert res_multi.output_path.suffix == ".zip"
    assert res_multi.warnings
    with zipfile.ZipFile(res_multi.output_path, "r") as zf:
        names = sorted(zf.namelist())
        assert names == ["pagina_001.jpg", "pagina_002.jpg"]


def test_corrupted_image_raises_error(tmp_path: Path) -> None:
    bad = tmp_path / "broken.png"
    bad.write_bytes(b"not an image")
    with pytest.raises(ConversionError):
        dispatcher.convert_files([bad], "jpg", tmp_path / "out")


# --- TXT e HTML ---

def test_md_docx_pdf_to_html_and_txt(tmp_path: Path) -> None:
    md_file = tmp_path / "doc.md"
    md_file.write_text("# Título\n\nParágrafo com **ação** e coração.\n", encoding="utf-8")

    md_html = dispatcher.convert_files([md_file], "html", tmp_path / "md_html")
    assert "<h1>Título</h1>" in md_html.output_path.read_text(encoding="utf-8")

    md_txt = dispatcher.convert_files([md_file], "txt", tmp_path / "md_txt")
    txt_out = md_txt.output_path.read_text(encoding="utf-8")
    assert "Título" in txt_out and "ação" in txt_out

    docx_file = _create_sample_docx(tmp_path / "doc.docx")
    d_html = dispatcher.convert_files([docx_file], "html", tmp_path / "d_html")
    assert "Título de Teste" in d_html.output_path.read_text(encoding="utf-8")
    assert d_html.warnings

    d_txt = dispatcher.convert_files([docx_file], "txt", tmp_path / "d_txt")
    assert "coração" in d_txt.output_path.read_text(encoding="utf-8")

    pdf_file = _create_multipage_pdf(tmp_path / "doc.pdf", pages=1, text=True)
    p_txt = dispatcher.convert_files([pdf_file], "txt", tmp_path / "p_txt")
    assert "Pagina 1" in p_txt.output_path.read_text(encoding="utf-8")

    scanned_pdf = _create_multipage_pdf(tmp_path / "scan.pdf", pages=1, text=False)
    with pytest.raises(ConversionError):
        dispatcher.convert_files([scanned_pdf], "txt", tmp_path / "p_scan_txt")


def test_txt_and_html_outgoing_conversions(tmp_path: Path) -> None:
    txt_file = tmp_path / "note.txt"
    txt_file.write_text("Linha um com ação.\n\nParágrafo dois.", encoding="utf-8")

    assert "ação" in dispatcher.convert_files([txt_file], "md", tmp_path / "t_md").output_path.read_text(encoding="utf-8")
    assert "<p>" in dispatcher.convert_files([txt_file], "html", tmp_path / "t_html").output_path.read_text(encoding="utf-8")
    t_pdf = dispatcher.convert_files([txt_file], "pdf", tmp_path / "t_pdf").output_path
    assert is_valid_pdf(t_pdf)
    with pymupdf.open(str(t_pdf)) as doc:
        t_pdf_text = "\n".join(page.get_text("text") for page in doc)
    for forbidden in ("file://", "conversor_edge", "input.html", "AppData"):
        assert forbidden not in t_pdf_text
    t_docx = dispatcher.convert_files([txt_file], "docx", tmp_path / "t_docx")
    assert "Parágrafo dois." in "\n".join(p.text for p in Document(str(t_docx.output_path)).paragraphs)

    html_file = tmp_path / "page.html"
    html_file.write_text(
        "<html><body><h1>Olá Mundo</h1><p>Texto com <b>coração</b>.</p><script>alert(1)</script></body></html>",
        encoding="utf-8",
    )
    h_pdf = dispatcher.convert_files([html_file], "pdf", tmp_path / "h_pdf").output_path
    assert is_valid_pdf(h_pdf)
    with pymupdf.open(str(h_pdf)) as doc:
        h_pdf_text = "\n".join(page.get_text("text") for page in doc)
    for forbidden in ("file://", "conversor_edge", "input.html", "AppData"):
        assert forbidden not in h_pdf_text
    assert "Olá Mundo" in dispatcher.convert_files([html_file], "md", tmp_path / "h_md").output_path.read_text(encoding="utf-8")
    h_docx = dispatcher.convert_files([html_file], "docx", tmp_path / "h_docx")
    assert "Olá Mundo" in "\n".join(p.text for p in Document(str(h_docx.output_path)).paragraphs)
    h_txt = dispatcher.convert_files([html_file], "txt", tmp_path / "h_txt").output_path.read_text(encoding="utf-8")
    assert "coração" in h_txt and "alert(1)" not in h_txt


# --- Dados estruturados ---

def test_csv_semicolon_to_json_xlsx_md(tmp_path: Path) -> None:
    csv_file = tmp_path / "vendas.csv"
    csv_file.write_text("nome;cidade;valor\nAna;São Paulo;100\nJoão;Belém;250\n", encoding="utf-8")

    j_res = dispatcher.convert_files([csv_file], "json", tmp_path / "c_json")
    data = json.loads(j_res.output_path.read_text(encoding="utf-8"))
    assert len(data) == 2 and data[0]["cidade"] == "São Paulo"

    x_res = dispatcher.convert_files([csv_file], "xlsx", tmp_path / "c_xlsx")
    wb = openpyxl.load_workbook(str(x_res.output_path))
    try:
        assert wb.active.cell(2, 1).value == "Ana"
        assert wb.active.cell(3, 2).value == "Belém"
    finally:
        wb.close()

    m_res = dispatcher.convert_files([csv_file], "md", tmp_path / "c_md")
    md_text = m_res.output_path.read_text(encoding="utf-8")
    assert "| nome | cidade | valor |" in md_text
    assert "| Ana | São Paulo | 100 |" in md_text


def test_json_nested_to_csv_xlsx_md_and_xlsx_outgoing(tmp_path: Path) -> None:
    json_file = tmp_path / "items.json"
    json_file.write_text(
        json.dumps(
            [
                {"id": 1, "produto": "Café|Torrado", "meta": {"origem": "MG"}},
                {"id": 2, "produto": "Pão", "meta": {"origem": "SP"}},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    c_res = dispatcher.convert_files([json_file], "csv", tmp_path / "j_csv")
    assert c_res.warnings  # aviso de JSON aninhado
    with c_res.output_path.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 2 and "MG" in rows[0]["meta"]

    x_res = dispatcher.convert_files([json_file], "xlsx", tmp_path / "j_xlsx")
    assert x_res.warnings
    assert x_res.output_path.is_file()

    m_res = dispatcher.convert_files([json_file], "md", tmp_path / "j_md")
    assert r"Café\|Torrado" in m_res.output_path.read_text(encoding="utf-8")

    # XLSX de saída para CSV, JSON e MD
    x_to_c = dispatcher.convert_files([x_res.output_path], "csv", tmp_path / "x_csv")
    assert "Café" in x_to_c.output_path.read_text(encoding="utf-8-sig")
    x_to_j = dispatcher.convert_files([x_res.output_path], "json", tmp_path / "x_json")
    assert len(json.loads(x_to_j.output_path.read_text(encoding="utf-8"))) == 2
    x_to_m = dispatcher.convert_files([x_res.output_path], "md", tmp_path / "x_md")
    assert "| id | produto | meta |" in x_to_m.output_path.read_text(encoding="utf-8")


def test_data_invalid_inputs_raise_error(tmp_path: Path) -> None:
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{invalido", encoding="utf-8")
    with pytest.raises(ConversionError):
        dispatcher.convert_files([bad_json], "csv", tmp_path / "out1")

    empty_csv = tmp_path / "empty.csv"
    empty_csv.write_text("   \n", encoding="utf-8")
    with pytest.raises(ConversionError):
        dispatcher.convert_files([empty_csv], "json", tmp_path / "out2")


# --- Cobertura total do registro ---

def test_dispatcher_covers_all_format_map_pairs(tmp_path: Path) -> None:
    fixtures: dict[str, Path] = {
        "md": tmp_path / "f.md",
        "docx": _create_sample_docx(tmp_path / "f.docx"),
        "pdf": _create_multipage_pdf(tmp_path / "f.pdf", pages=1, text=True),
        "txt": tmp_path / "f.txt",
        "html": tmp_path / "f.html",
        "png": _create_rgb_image(tmp_path / "f.png", "PNG"),
        "jpg": _create_rgb_image(tmp_path / "f.jpg", "JPEG"),
        "jpeg": _create_rgb_image(tmp_path / "f.jpeg", "JPEG"),
        "webp": _create_rgb_image(tmp_path / "f.webp", "WEBP"),
        "bmp": _create_rgb_image(tmp_path / "f.bmp", "BMP"),
        "ico": _create_rgb_image(tmp_path / "f.ico", "ICO"),
        "csv": tmp_path / "f.csv",
        "json": tmp_path / "f.json",
        "xlsx": tmp_path / "f.xlsx",
    }
    fixtures["md"].write_text("# Olá\n\nTexto.", encoding="utf-8")
    fixtures["txt"].write_text("Texto simples.", encoding="utf-8")
    fixtures["html"].write_text("<html><body><p>HTML</p></body></html>", encoding="utf-8")
    fixtures["csv"].write_text("a,b\n1,2\n", encoding="utf-8")
    fixtures["json"].write_text('[{"a": 1, "b": 2}]', encoding="utf-8")
    wb = openpyxl.Workbook()
    wb.active.append(["a", "b"])
    wb.active.append([1, 2])
    wb.save(str(fixtures["xlsx"]))
    wb.close()

    count = 0
    for src_ext, targets in FORMAT_MAP.items():
        for dst_ext in targets:
            out_dir = tmp_path / f"pair_{src_ext}_{dst_ext}"
            res = dispatcher.convert_files([fixtures[src_ext]], dst_ext, out_dir)
            assert res.output_path.is_file() and res.output_path.stat().st_size > 0
            count += 1

    assert count == sum(len(v) for v in FORMAT_MAP.values())
