from __future__ import annotations

import re
import shutil
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from app.converters.base import ConversionError
from app.converters.dispatcher import convert_files
from app.core.schemas import JobResponse, JobStatus

DEFAULT_TTL_SECONDS = 20 * 60
TEMP_ROOT_NAME = "conversor_local_jobs"
_INVALID_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename(raw_name: str, fallback: str = "arquivo") -> str:
    """Remove path traversal e caracteres inválidos do Windows preservando acentos."""
    base = Path(raw_name.replace("\\", "/")).name.strip()
    cleaned = _INVALID_WIN_CHARS.sub("_", base).strip(". ")
    if not cleaned:
        return fallback
    return cleaned


@dataclass
class _JobRecord:
    job_id: str
    status: JobStatus
    progress: int
    stage: str
    source_files: list[str]
    target_format: str
    job_dir: Path
    created_at: float = field(default_factory=time.time)
    output_path: Path | None = None
    output_filename: str | None = None
    warnings: list[str] = field(default_factory=list)
    error: str | None = None

    def to_response(self) -> JobResponse:
        download_url = (
            f"/api/jobs/{self.job_id}/download"
            if self.status == JobStatus.DONE and self.output_path is not None
            else None
        )
        return JobResponse(
            job_id=self.job_id,
            status=self.status,
            progress=self.progress,
            stage=self.stage,
            source_files=list(self.source_files),
            target_format=self.target_format,
            output_filename=self.output_filename,
            warnings=list(self.warnings),
            error=self.error,
            download_url=download_url,
        )


class JobManager:
    """Gerencia fila de conversões em background e limpeza automática de temporários."""

    def __init__(
        self,
        max_workers: int = 2,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
        base_dir: Path | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._ttl_seconds = ttl_seconds
        self._max_workers = max_workers
        self._base_dir = base_dir or (Path(tempfile.gettempdir()) / TEMP_ROOT_NAME)
        self._base_dir.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, _JobRecord] = {}
        self._executor: ThreadPoolExecutor | None = ThreadPoolExecutor(
            max_workers=self._max_workers
        )

    def _ensure_executor(self) -> ThreadPoolExecutor:
        if self._executor is None:
            self._executor = ThreadPoolExecutor(max_workers=self._max_workers)
        return self._executor

    def allocate_job_dir(self) -> tuple[str, Path]:
        self._purge_expired()
        job_id = uuid.uuid4().hex
        job_dir = self._base_dir / job_id
        (job_dir / "input").mkdir(parents=True, exist_ok=True)
        (job_dir / "output").mkdir(parents=True, exist_ok=True)
        return job_id, job_dir

    def _purge_expired(self) -> None:
        now = time.time()
        expired_dirs: list[Path] = []
        with self._lock:
            expired_ids = [
                jid
                for jid, rec in self._jobs.items()
                if rec.status in (JobStatus.DONE, JobStatus.ERROR)
                and (now - rec.created_at) > self._ttl_seconds
            ]
            for jid in expired_ids:
                expired_dirs.append(self._jobs.pop(jid).job_dir)
        for directory in expired_dirs:
            shutil.rmtree(directory, ignore_errors=True)

    def submit_job(
        self,
        job_id: str,
        saved_paths: list[Path],
        source_names: list[str],
        target_format: str,
        job_dir: Path,
    ) -> JobResponse:
        record = _JobRecord(
            job_id=job_id,
            status=JobStatus.QUEUED,
            progress=0,
            stage="Aguardando início...",
            source_files=list(source_names),
            target_format=target_format,
            job_dir=job_dir,
        )
        with self._lock:
            self._jobs[job_id] = record
            executor = self._ensure_executor()
            response = record.to_response()

        executor.submit(self._run_job, job_id, saved_paths, target_format)
        return response

    def _update_progress(self, job_id: str, progress: int, stage: str) -> None:
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None or rec.status in (JobStatus.DONE, JobStatus.ERROR):
                return
            rec.status = JobStatus.PROCESSING
            rec.progress = max(0, min(99, int(progress)))
            rec.stage = stage

    def _run_job(self, job_id: str, saved_paths: list[Path], target_format: str) -> None:
        with self._lock:
            rec = self._jobs.get(job_id)
            if rec is None:
                return
            rec.status = JobStatus.PROCESSING
            rec.progress = 5
            rec.stage = "Preparando arquivos..."
            input_dir = rec.job_dir / "input"
            output_dir = rec.job_dir / "output"

        def _on_progress(pct: int, stage: str) -> None:
            self._update_progress(job_id, pct, stage)

        try:
            result = convert_files(
                saved_paths,
                target_format,
                output_dir,
                on_progress=_on_progress,
            )
            with self._lock:
                rec = self._jobs.get(job_id)
                if rec is not None:
                    rec.status = JobStatus.DONE
                    rec.progress = 100
                    rec.stage = "Conversão concluída."
                    rec.output_path = result.output_path
                    rec.output_filename = result.output_path.name
                    rec.warnings = list(result.warnings)
                    rec.error = None
        except ConversionError as exc:
            with self._lock:
                rec = self._jobs.get(job_id)
                if rec is not None:
                    rec.status = JobStatus.ERROR
                    rec.stage = "Erro na conversão"
                    rec.error = str(exc)
        except Exception as exc:
            with self._lock:
                rec = self._jobs.get(job_id)
                if rec is not None:
                    rec.status = JobStatus.ERROR
                    rec.stage = "Erro inesperado"
                    rec.error = f"Falha inesperada na conversão: {exc}"
        finally:
            shutil.rmtree(input_dir, ignore_errors=True)

    def get_job(self, job_id: str) -> JobResponse | None:
        self._purge_expired()
        with self._lock:
            rec = self._jobs.get(job_id)
            return rec.to_response() if rec is not None else None

    def get_output_file(self, job_id: str) -> tuple[Path, str] | None:
        with self._lock:
            rec = self._jobs.get(job_id)
            if (
                rec is None
                or rec.status != JobStatus.DONE
                or rec.output_path is None
                or rec.output_filename is None
            ):
                return None
            if not rec.output_path.is_file():
                return None
            return rec.output_path, rec.output_filename

    def cleanup_all(self) -> None:
        with self._lock:
            executor = self._executor
            self._executor = None
            dirs = [rec.job_dir for rec in self._jobs.values()]
            self._jobs.clear()

        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)

        for directory in dirs:
            shutil.rmtree(directory, ignore_errors=True)
