from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class JobStatus(str, Enum):
    QUEUED = "queued"
    PROCESSING = "processing"
    DONE = "done"
    ERROR = "error"


class FormatsResponse(BaseModel):
    formats: dict[str, list[str]] = Field(
        description="Mapa de extensão de origem (minúscula, sem ponto) para destinos suportados."
    )
    warnings: dict[str, str] = Field(
        description="Avisos de limitação real por par 'origem->destino'."
    )
    multi_input_extensions: list[str] = Field(
        description="Extensões que aceitam envio de múltiplos arquivos em um único job."
    )
    categories: dict[str, list[str]] = Field(
        description="Agrupamento das extensões de origem por categoria."
    )


class JobResponse(BaseModel):
    job_id: str
    status: JobStatus
    progress: int = Field(ge=0, le=100)
    stage: str
    source_files: list[str]
    target_format: str
    output_filename: Optional[str] = None
    warnings: list[str] = Field(default_factory=list)
    error: Optional[str] = None
    download_url: Optional[str] = None


class EngineCheckResult(BaseModel):
    name: str
    available: bool
    required: bool = True
    version: Optional[str] = None
    path: Optional[str] = None
    smoke_test_ok: Optional[bool] = None
    detail: Optional[str] = None


class EnvReport(BaseModel):
    python_version: str
    python_executable: str
    all_required_ok: bool
    dxpdf_available: bool
    edge: EngineCheckResult
    pandoc: EngineCheckResult
    dxpdf: EngineCheckResult
    libraries: list[EngineCheckResult]
