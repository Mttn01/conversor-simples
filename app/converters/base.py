from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

ProgressCallback = Callable[[int, str], None]


class ConversionError(Exception):
    """Erro esperado durante conversão, com mensagem amigável em pt-BR."""


@dataclass
class ConversionResult:
    output_path: Path
    warnings: list[str] = field(default_factory=list)


def emit_progress(cb: ProgressCallback | None, progress: int, stage: str) -> None:
    if cb is not None:
        clamped = max(0, min(100, int(progress)))
        cb(clamped, stage)


def read_text_safe(path: Path) -> str:
    """Lê texto tentando UTF-8 com BOM, UTF-8 puro, cp1252 e latin-1."""
    if not path.is_file():
        raise ConversionError("Arquivo de origem não encontrado.")

    raw = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue

    raise ConversionError("Não foi possível decodificar o texto do arquivo.")


def is_valid_pdf(path: Path) -> bool:
    """Confirma se o arquivo existe, não é vazio e começa com assinatura %PDF-."""
    if not path.is_file() or path.stat().st_size == 0:
        return False
    with path.open("rb") as fh:
        return fh.read(5) == b"%PDF-"
