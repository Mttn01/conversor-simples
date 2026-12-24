from __future__ import annotations

import csv
import datetime as dt
import io
import json
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from app.converters.base import (
    ConversionError,
    ConversionResult,
    ProgressCallback,
    emit_progress,
    read_text_safe,
)
from app.core.registry import get_pair_warning, normalize_ext


def _serialize_cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


def _detect_csv_delimiter(sample: str) -> str:
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        if dialect.delimiter in (",", ";", "\t"):
            return dialect.delimiter
    except csv.Error:
        pass
    first_line = sample.splitlines()[0] if sample.splitlines() else ""
    if ";" in first_line and "," not in first_line:
        return ";"
    if "\t" in first_line and "," not in first_line:
        return "\t"
    return ","


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, Any]]]:
    text = read_text_safe(path)
    if not text.strip():
        raise ConversionError("O arquivo CSV está vazio.")

    delimiter = _detect_csv_delimiter(text[:4096])
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        raise ConversionError("O arquivo CSV não possui cabeçalho válido.")

    headers = [
        (h.strip() if h and h.strip() else f"coluna_{idx}")
        for idx, h in enumerate(reader.fieldnames, start=1)
    ]
    rows: list[dict[str, Any]] = []
    for raw_row in reader:
        row_dict: dict[str, Any] = {}
        for orig_key, norm_key in zip(reader.fieldnames, headers):
            row_dict[norm_key] = raw_row.get(orig_key, "")
        rows.append(row_dict)
    return headers, rows


def _read_json(path: Path) -> tuple[list[str], list[dict[str, Any]]]:
    text = read_text_safe(path)
    if not text.strip():
        raise ConversionError("O arquivo JSON está vazio.")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConversionError(f"Arquivo JSON inválido: {exc.msg}") from exc

    records: list[dict[str, Any]] = []
    if isinstance(payload, list):
        if not payload:
            raise ConversionError("A lista JSON está vazia.")
        for item in payload:
            if isinstance(item, dict):
                records.append(item)
            else:
                records.append({"valor": item})
    elif isinstance(payload, dict):
        if not payload:
            raise ConversionError("O objeto JSON está vazio.")
        list_candidates = [
            v for v in payload.values()
            if isinstance(v, list) and v and all(isinstance(i, dict) for i in v)
        ]
        if len(payload) == 1 and len(list_candidates) == 1:
            records = list(list_candidates[0])
        else:
            records = [payload]
    else:
        raise ConversionError("O JSON deve conter um objeto ou uma lista de objetos.")

    headers: list[str] = []
    seen: set[str] = set()
    for rec in records:
        for key in rec.keys():
            skey = str(key)
            if skey not in seen:
                seen.add(skey)
                headers.append(skey)

    rows = [{h: rec.get(h, "") for h in headers} for rec in records]
    return headers, rows


def _read_xlsx(path: Path) -> tuple[list[str], list[dict[str, Any]]]:
    if not path.is_file() or path.stat().st_size == 0:
        raise ConversionError("Arquivo XLSX inválido ou vazio.")

    wb = None
    try:
        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        ws = wb.active
        if ws is None:
            raise ConversionError("A planilha XLSX não possui abas válidas.")

        raw_rows = list(ws.iter_rows(values_only=True))
    except ConversionError:
        raise
    except Exception as exc:
        raise ConversionError(f"Arquivo XLSX inválido ou corrompido: {exc}") from exc
    finally:
        if wb is not None:
            wb.close()

    header_idx: int | None = None
    for idx, row in enumerate(raw_rows):
        if any(cell is not None and str(cell).strip() != "" for cell in row):
            header_idx = idx
            break

    if header_idx is None:
        raise ConversionError("A planilha XLSX está vazia.")

    header_row = raw_rows[header_idx]
    headers = [
        (str(val).strip() if val is not None and str(val).strip() else f"coluna_{i}")
        for i, val in enumerate(header_row, start=1)
    ]
    rows: list[dict[str, Any]] = []
    for raw_row in raw_rows[header_idx + 1 :]:
        if not any(cell is not None and str(cell).strip() != "" for cell in raw_row):
            continue
        item: dict[str, Any] = {}
        for i, h in enumerate(headers):
            val = raw_row[i] if i < len(raw_row) else None
            if isinstance(val, (dt.datetime, dt.date)):
                val = val.isoformat()
            item[h] = "" if val is None else val
        rows.append(item)

    return headers, rows


def _write_csv(output_path: Path, headers: list[str], rows: list[dict[str, Any]]) -> None:
    with output_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=headers)
        writer.writeheader()
        for row in rows:
            writer.writerow({h: _serialize_cell(row.get(h)) for h in headers})


def _write_json(output_path: Path, headers: list[str], rows: list[dict[str, Any]]) -> None:
    normalized = [{h: row.get(h) for h in headers} for row in rows]
    output_path.write_text(
        json.dumps(normalized, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )


def _write_xlsx(output_path: Path, headers: list[str], rows: list[dict[str, Any]]) -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Dados"
    bold_font = Font(bold=True)

    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        ws.cell(row=1, column=col_idx).font = bold_font

    for row in rows:
        ws.append([_serialize_cell(row.get(h)) for h in headers])

    for col_idx, header in enumerate(headers, start=1):
        max_len = len(str(header))
        for row in rows:
            val_len = len(str(_serialize_cell(row.get(header))))
            if val_len > max_len:
                max_len = val_len
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 2, 10), 50)

    wb.save(str(output_path))
    wb.close()


def _escape_md_cell(value: Any) -> str:
    text = str(_serialize_cell(value))
    return text.replace("\r\n", "\n").replace("\n", "<br>").replace("|", r"\|")


def _write_md_table(output_path: Path, headers: list[str], rows: list[dict[str, Any]]) -> None:
    lines = [
        "| " + " | ".join(_escape_md_cell(h) for h in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(_escape_md_cell(row.get(h)) for h in headers) + " |")
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def convert_data(
    src_path: Path,
    dst_ext: str,
    output_path: Path,
    on_progress: ProgressCallback | None = None,
) -> ConversionResult:
    """Converte dados estruturados entre CSV, JSON, XLSX e para tabela Markdown."""
    src_path = Path(src_path)
    output_path = Path(output_path)
    src = normalize_ext(src_path.suffix)
    dst = normalize_ext(dst_ext)

    readers = {
        "csv": _read_csv,
        "json": _read_json,
        "xlsx": _read_xlsx,
    }
    writers = {
        "csv": _write_csv,
        "json": _write_json,
        "xlsx": _write_xlsx,
        "md": _write_md_table,
    }

    reader = readers.get(src)
    writer = writers.get(dst)
    if reader is None or writer is None or src == dst:
        raise ConversionError(
            f"Conversão de dados não suportada: {src.upper()} → {dst.upper()}."
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    emit_progress(on_progress, 25, f"Lendo dados {src.upper()}...")
    headers, rows = reader(src_path)

    emit_progress(on_progress, 70, f"Gravando dados {dst.upper()}...")
    try:
        writer(output_path, headers, rows)
    except Exception as exc:
        raise ConversionError(f"Falha ao gravar arquivo {dst.upper()}: {exc}") from exc

    warnings: list[str] = []
    pair_warning = get_pair_warning(src, dst)
    if pair_warning:
        warnings.append(pair_warning)

    emit_progress(on_progress, 100, "Conversão concluída.")
    return ConversionResult(output_path=output_path, warnings=warnings)
