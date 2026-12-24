from __future__ import annotations

from app.core.schemas import FormatsResponse

IMAGE_EXTENSIONS: tuple[str, ...] = ("png", "jpg", "jpeg", "webp", "bmp", "ico")
IMAGE_TARGETS: tuple[str, ...] = ("png", "jpg", "webp", "bmp", "ico")

FORMAT_MAP: dict[str, list[str]] = {
    # Documentos (núcleo obrigatório + texto/HTML)
    "md": ["pdf", "docx", "html", "txt"],
    "docx": ["pdf", "md", "html", "txt"],
    "pdf": ["md", "docx", "png", "jpg", "txt"],
    "txt": ["md", "pdf", "docx", "html"],
    "html": ["pdf", "md", "docx", "txt"],
    # Imagens
    "png": ["jpg", "webp", "bmp", "ico", "pdf"],
    "jpg": ["png", "webp", "bmp", "ico", "pdf"],
    "jpeg": ["png", "webp", "bmp", "ico", "pdf"],
    "webp": ["png", "jpg", "bmp", "ico", "pdf"],
    "bmp": ["png", "jpg", "webp", "ico", "pdf"],
    "ico": ["png", "jpg", "webp", "bmp", "pdf"],
    # Dados estruturados
    "csv": ["json", "xlsx", "md"],
    "json": ["csv", "xlsx", "md"],
    "xlsx": ["csv", "json", "md"],
}

CATEGORIES: dict[str, list[str]] = {
    "documentos": ["md", "docx", "pdf", "txt", "html"],
    "imagens": list(IMAGE_EXTENSIONS),
    "dados": ["csv", "json", "xlsx"],
}

MULTI_INPUT_EXTENSIONS: list[str] = list(IMAGE_EXTENSIONS)

_STATIC_WARNINGS: dict[str, str] = {
    "pdf->docx": (
        "PDFs armazenam coordenadas absolutas; layouts complexos (múltiplas colunas, "
        "caixas flutuantes ou tabelas sem bordas) podem exigir ajuste manual no Word. "
        "PDFs escaneados sem camada de texto não são suportados (sem OCR)."
    ),
    "pdf->md": (
        "Markdown não suporta células mescladas; tabelas complexas podem perder "
        "alinhamento e layouts irregulares podem alterar a ordem de leitura. "
        "PDFs escaneados sem camada de texto não são suportados (sem OCR)."
    ),
    "pdf->txt": (
        "PDFs escaneados (apenas imagem) não possuem camada de texto extraível sem OCR."
    ),
    "docx->md": (
        "Markdown é semântico: cores, fontes, margens, cabeçalhos e rodapés do Word "
        "são descartados na conversão."
    ),
    "docx->html": (
        "A conversão prioriza estrutura semântica limpa; cabeçalhos, rodapés e estilos "
        "visuais complexos do Word podem não ser preservados fielmente."
    ),
    "json->csv": (
        "Funciona melhor para listas de objetos planos; estruturas JSON aninhadas "
        "serão achatadas ou serializadas nas células."
    ),
    "json->xlsx": (
        "Funciona melhor para listas de objetos planos; estruturas JSON aninhadas "
        "serão achatadas ou serializadas nas células."
    ),
}


def normalize_ext(ext: str) -> str:
    """Normaliza uma extensão para minúsculo e sem ponto inicial."""
    cleaned = ext.strip().lower().lstrip(".")
    return cleaned


def get_supported_targets(src_ext: str) -> list[str]:
    """Retorna os formatos de destino válidos para a extensão de origem."""
    return list(FORMAT_MAP.get(normalize_ext(src_ext), []))


def is_supported(src_ext: str, dst_ext: str) -> bool:
    """Verifica se o par origem->destino é suportado."""
    src = normalize_ext(src_ext)
    dst = normalize_ext(dst_ext)
    return dst in FORMAT_MAP.get(src, [])


def get_pair_warning(
    src_ext: str,
    dst_ext: str,
    dxpdf_available: bool = False,
) -> str | None:
    """Retorna aviso de limitação real para o par informado, se existir."""
    src = normalize_ext(src_ext)
    dst = normalize_ext(dst_ext)
    if src == "jpeg":
        src = "jpg"
    if dst == "jpeg":
        dst = "jpg"

    key = f"{src}->{dst}"
    if key == "docx->pdf":
        if dxpdf_available:
            return (
                "Usa motor offline dxpdf (sem MS Word/LibreOffice): ótima fidelidade em "
                "documentos comuns, mas recursos proprietários (SmartArt, WordArt, macros "
                "ou fontes ausentes) podem apresentar variações."
            )
        return (
            "Usa fallback offline (mammoth + Edge headless): cabeçalhos, rodapés, "
            "quebras de página exatas e bordas customizadas de tabela não são preservados."
        )

    return _STATIC_WARNINGS.get(key)


def build_formats_response(dxpdf_available: bool = False) -> FormatsResponse:
    """Constrói o payload de contrato GET /api/formats."""
    warnings: dict[str, str] = {}
    for src, targets in FORMAT_MAP.items():
        for dst in targets:
            warning = get_pair_warning(src, dst, dxpdf_available=dxpdf_available)
            if warning:
                warnings[f"{src}->{dst}"] = warning

    return FormatsResponse(
        formats={src: list(targets) for src, targets in FORMAT_MAP.items()},
        warnings=warnings,
        multi_input_extensions=list(MULTI_INPUT_EXTENSIONS),
        categories={cat: list(exts) for cat, exts in CATEGORIES.items()},
    )
