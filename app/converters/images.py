from __future__ import annotations

import zipfile
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

from app.converters.base import (
    ConversionError,
    ConversionResult,
    ProgressCallback,
    emit_progress,
    is_valid_pdf,
)
from app.converters.pdf_engine import inspect_pdf
from app.core.registry import normalize_ext


def _to_rgb_white_bg(img: Image.Image) -> Image.Image:
    """Converte imagem para RGB compondo transparência sobre fundo branco."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    if img.mode != "RGB":
        return img.convert("RGB")
    return img.copy()


def _open_image_safe(src_path: Path) -> Image.Image:
    if not src_path.is_file() or src_path.stat().st_size == 0:
        raise ConversionError("Arquivo de imagem inválido ou vazio.")
    try:
        with Image.open(src_path) as raw:
            transposed = ImageOps.exif_transpose(raw)
            transposed.load()
            return transposed.copy()
    except Exception as exc:
        raise ConversionError(f"Arquivo de imagem inválido ou corrompido: {exc}") from exc


def images_to_pdf(
    src_paths: list[Path],
    output_pdf: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    """Converte uma ou mais imagens em um único arquivo PDF multipágina."""
    if not src_paths:
        raise ConversionError("Nenhuma imagem informada para conversão em PDF.")

    output_pdf = Path(output_pdf)
    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    if output_pdf.exists():
        output_pdf.unlink()

    rgb_pages: list[Image.Image] = []
    try:
        total = len(src_paths)
        for idx, path in enumerate(src_paths, start=1):
            pct = 10 + int((idx / total) * 60)
            emit_progress(on_progress, pct, f"Processando imagem {idx}/{total}...")
            img = _open_image_safe(Path(path))
            try:
                rgb_pages.append(_to_rgb_white_bg(img))
            finally:
                img.close()

        emit_progress(on_progress, 80, "Gerando PDF...")
        first, rest = rgb_pages[0], rgb_pages[1:]
        first.save(
            str(output_pdf),
            format="PDF",
            resolution=100.0,
            save_all=True,
            append_images=rest,
        )
    except ConversionError:
        raise
    except Exception as exc:
        raise ConversionError(f"Falha ao converter imagens para PDF: {exc}") from exc
    finally:
        for page_img in rgb_pages:
            page_img.close()

    if not is_valid_pdf(output_pdf):
        raise ConversionError("Não foi possível gerar um arquivo PDF válido.")

    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_pdf)


def convert_image(
    src_path: Path,
    dst_ext: str,
    output_path: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    """Converte imagem entre PNG, JPG, WEBP, BMP, ICO ou para PDF."""
    src_path = Path(src_path)
    output_path = Path(output_path)
    dst = normalize_ext(dst_ext)
    if dst == "jpeg":
        dst = "jpg"

    if dst == "pdf":
        return images_to_pdf([src_path], output_path, on_progress=on_progress)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    emit_progress(on_progress, 20, "Lendo imagem...")
    img = _open_image_safe(src_path)
    processed: Image.Image | None = None
    try:
        emit_progress(on_progress, 55, f"Convertendo para {dst.upper()}...")
        if dst == "jpg":
            processed = _to_rgb_white_bg(img)
            processed.save(str(output_path), format="JPEG", quality=90, optimize=True)
        elif dst == "bmp":
            processed = _to_rgb_white_bg(img)
            processed.save(str(output_path), format="BMP")
        elif dst == "webp":
            img.save(str(output_path), format="WEBP", quality=90)
        elif dst == "png":
            img.save(str(output_path), format="PNG", optimize=True)
        elif dst == "ico":
            processed = img.convert("RGBA")
            processed.thumbnail((256, 256), Image.Resampling.LANCZOS)
            processed.save(str(output_path), format="ICO")
        else:
            raise ConversionError(f"Formato de imagem de destino não suportado: {dst.upper()}.")
    except ConversionError:
        raise
    except Exception as exc:
        raise ConversionError(f"Falha ao converter imagem para {dst.upper()}: {exc}") from exc
    finally:
        if processed is not None:
            processed.close()
        img.close()

    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise ConversionError("Não foi possível gerar o arquivo de imagem de saída.")

    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_path)


def pdf_to_images(
    pdf_path: Path,
    dst_ext: str,
    output_path: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    """Renderiza páginas de PDF (inclusive escaneados) em PNG ou JPG."""
    pdf_path = Path(pdf_path)
    output_path = Path(output_path)
    dst = normalize_ext(dst_ext)
    if dst == "jpeg":
        dst = "jpg"
    if dst not in ("png", "jpg"):
        raise ConversionError(f"Formato de imagem inválido para PDF: {dst.upper()}.")

    emit_progress(on_progress, 10, "Validando PDF...")
    info = inspect_pdf(pdf_path)
    page_count = int(info["page_count"])
    output_path.parent.mkdir(parents=True, exist_ok=True)
    matrix = pymupdf.Matrix(2, 2)

    try:
        with pymupdf.open(str(pdf_path)) as doc:
            if page_count == 1:
                emit_progress(on_progress, 60, "Renderizando página 1/1...")
                pix = doc[0].get_pixmap(matrix=matrix, alpha=False)
                img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                try:
                    if dst == "png":
                        img.save(str(output_path), format="PNG", optimize=True)
                    else:
                        img.save(str(output_path), format="JPEG", quality=90, optimize=True)
                finally:
                    img.close()
                emit_progress(on_progress, 100, "Conversão concluída.")
                return ConversionResult(output_path=output_path)

            zip_path = output_path.with_suffix(".zip")
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for idx, page in enumerate(doc, start=1):
                    pct = 15 + int((idx / page_count) * 80)
                    emit_progress(on_progress, pct, f"Renderizando página {idx}/{page_count}...")
                    pix = page.get_pixmap(matrix=matrix, alpha=False)
                    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                    try:
                        from io import BytesIO

                        buf = BytesIO()
                        if dst == "png":
                            img.save(buf, format="PNG", optimize=True)
                        else:
                            img.save(buf, format="JPEG", quality=90, optimize=True)
                        zf.writestr(f"pagina_{idx:03d}.{dst}", buf.getvalue())
                    finally:
                        img.close()

            emit_progress(on_progress, 100, "Conversão concluída.")
            return ConversionResult(
                output_path=zip_path,
                warnings=[f"PDF com {page_count} páginas exportado em arquivo ZIP."],
            )
    except ConversionError:
        raise
    except Exception as exc:
        raise ConversionError(f"Falha ao renderizar páginas do PDF: {exc}") from exc
