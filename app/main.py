from __future__ import annotations

import shutil
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.core.env_check import check_library
from app.core.jobs import JobManager, sanitize_filename
from app.core.registry import (
    FORMAT_MAP,
    build_formats_response,
    is_supported,
    normalize_ext,
)
from app.core.schemas import FormatsResponse, JobResponse, JobStatus

STATIC_DIR = Path(__file__).resolve().parent / "static"
job_manager = JobManager()


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.dxpdf_available = check_library("dxpdf", "dxpdf", required=False).available
    yield
    job_manager.cleanup_all()


app = FastAPI(
    title="Conversor Simples",
    version="1.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/health")
def health() -> dict[str, object]:
    return {
        "status": "ok",
        "dxpdf_available": bool(getattr(app.state, "dxpdf_available", False)),
    }


@app.get("/api/formats", response_model=FormatsResponse)
def get_formats() -> FormatsResponse:
    dxpdf_available = bool(getattr(app.state, "dxpdf_available", False))
    return build_formats_response(dxpdf_available=dxpdf_available)


@app.post("/api/convert", response_model=JobResponse, status_code=202)
async def create_conversion_job(
    files: list[UploadFile] = File(...),
    target_format: str = Form(...),
) -> JobResponse:
    if not files:
        raise HTTPException(status_code=400, detail="Envie pelo menos um arquivo para converter.")

    dst = normalize_ext(target_format)
    if dst == "jpeg":
        dst = "jpg"
    if not dst:
        raise HTTPException(status_code=400, detail="Informe o formato de destino.")

    source_names: list[str] = []
    for upload in files:
        raw_name = upload.filename or ""
        safe_name = sanitize_filename(raw_name)
        ext = normalize_ext(Path(safe_name).suffix)
        if not ext or ext not in FORMAT_MAP:
            raise HTTPException(
                status_code=400,
                detail=f"Formato de arquivo não suportado: '{safe_name}'.",
            )
        if not is_supported(ext, dst):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Conversão não suportada de {ext.upper()} para {dst.upper()} "
                    f"('{safe_name}')."
                ),
            )
        source_names.append(safe_name)

    job_id, job_dir = job_manager.allocate_job_dir()
    input_dir = job_dir / "input"
    saved_paths: list[Path] = []
    used_names: dict[str, int] = {}

    try:
        for upload, safe_name in zip(files, source_names):
            stem = Path(safe_name).stem
            suffix = Path(safe_name).suffix
            if safe_name in used_names:
                used_names[safe_name] += 1
                unique_name = f"{stem}_{used_names[safe_name]}{suffix}"
            else:
                used_names[safe_name] = 1
                unique_name = safe_name

            content = await upload.read()
            if not content:
                raise HTTPException(
                    status_code=400,
                    detail=f"O arquivo '{safe_name}' está vazio.",
                )

            dest_path = input_dir / unique_name
            dest_path.write_bytes(content)
            saved_paths.append(dest_path)
    except HTTPException:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise
    except Exception as exc:
        shutil.rmtree(job_dir, ignore_errors=True)
        raise HTTPException(
            status_code=500,
            detail=f"Falha ao salvar arquivos enviados: {exc}",
        ) from exc

    return job_manager.submit_job(
        job_id=job_id,
        saved_paths=saved_paths,
        source_names=source_names,
        target_format=dst,
        job_dir=job_dir,
    )


@app.get("/api/jobs/{job_id}", response_model=JobResponse)
def get_job_status(job_id: str) -> JobResponse:
    job = job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Conversão não encontrada ou expirada.")
    return job


@app.get("/api/jobs/{job_id}/download")
def download_job_output(job_id: str) -> FileResponse:
    job = job_manager.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Conversão não encontrada ou expirada.")
    if job.status != JobStatus.DONE:
        raise HTTPException(
            status_code=409,
            detail="O arquivo convertido ainda não está pronto para download.",
        )
    output = job_manager.get_output_file(job_id)
    if output is None:
        raise HTTPException(
            status_code=404,
            detail="Arquivo convertido não está mais disponível.",
        )
    output_path, filename = output
    return FileResponse(path=str(output_path), filename=filename)
