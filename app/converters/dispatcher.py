from __future__ import annotations

import tempfile
import zipfile
from pathlib import Path

from app.converters.base import (
    ConversionError,
    ConversionResult,
    ProgressCallback,
    emit_progress,
)
from app.converters.data import convert_data
from app.converters.documents import convert_document
from app.converters.images import convert_image, images_to_pdf, pdf_to_images
from app.core.registry import IMAGE_EXTENSIONS, is_supported, normalize_ext

DATA_EXTENSIONS = frozenset({"csv", "json", "xlsx"})


def _convert_single(
    src_path: Path,
    dst_ext: str,
    output_dir: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    src_ext = normalize_ext(src_path.suffix)
    dst = normalize_ext(dst_ext)
    if dst == "jpeg":
        dst = "jpg"

    if not is_supported(src_ext, dst):
        raise ConversionError(
            f"Conversão não suportada: {src_ext.upper()} → {dst.upper()}."
        )

    output_path = output_dir / f"{src_path.stem}.{dst}"

    if src_ext in IMAGE_EXTENSIONS:
        return convert_image(src_path, dst, output_path, on_progress=on_progress)
    if src_ext == "pdf" and dst in ("png", "jpg"):
        return pdf_to_images(src_path, dst, output_path, on_progress=on_progress)
    if src_ext in DATA_EXTENSIONS:
        return convert_data(src_path, dst, output_path, on_progress=on_progress)
    return convert_document(src_path, dst, output_path, on_progress=on_progress)


def convert_files(
    src_paths: list[Path],
    dst_ext: str,
    output_dir: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    """Roteia conversões de um ou múltiplos arquivos para o conversor adequado."""
    if not src_paths:
        raise ConversionError("Nenhum arquivo enviado para conversão.")

    paths = [Path(p) for p in src_paths]
    dst = normalize_ext(dst_ext)
    if dst == "jpeg":
        dst = "jpg"
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    for path in paths:
        src_ext = normalize_ext(path.suffix)
        if not is_supported(src_ext, dst):
            raise ConversionError(
                f"Conversão não suportada: {src_ext.upper()} → {dst.upper()} ({path.name})."
            )

    if len(paths) == 1:
        return _convert_single(paths[0], dst, output_dir, on_progress=on_progress)

    all_images = all(normalize_ext(p.suffix) in IMAGE_EXTENSIONS for p in paths)
    if all_images and dst == "pdf":
        output_pdf = output_dir / f"{paths[0].stem}_combinado.pdf"
        return images_to_pdf(paths, output_pdf, on_progress=on_progress)

    warnings: list[str] = []
    seen_warnings: set[str] = set()
    zip_path = output_dir / f"{paths[0].stem}_lote.zip"
    used_names: dict[str, int] = {}

    with tempfile.TemporaryDirectory(prefix="conversor_lote_") as tmp_dir:
        tmp = Path(tmp_dir)
        total = len(paths)
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for idx, path in enumerate(paths, start=1):
                base_pct = int(((idx - 1) / total) * 90)
                span_pct = max(1, int(90 / total))

                def _sub_progress(pct: int, stage: str, _b: int = base_pct, _s: int = span_pct, _i: int = idx) -> None:
                    overall = _b + int((pct / 100) * _s)
                    emit_progress(on_progress, overall, f"[{_i}/{total}] {stage}")

                res = _convert_single(path, dst, tmp, on_progress=_sub_progress)
                for w in res.warnings:
                    if w not in seen_warnings:
                        seen_warnings.add(w)
                        warnings.append(w)

                arc_name = res.output_path.name
                if arc_name in used_names:
                    used_names[arc_name] += 1
                    arc_name = f"{res.output_path.stem}_{used_names[arc_name]}{res.output_path.suffix}"
                else:
                    used_names[arc_name] = 1
                zf.write(res.output_path, arcname=arc_name)

    emit_progress(on_progress, 100, "Conversão em lote concluída.")
    return ConversionResult(output_path=zip_path, warnings=warnings)
