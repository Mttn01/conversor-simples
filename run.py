from __future__ import annotations

import argparse
import ctypes
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path


def _is_windowless() -> bool:
    return sys.executable.lower().endswith("pythonw.exe")


def _get_log_path() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        log_dir = Path(local_app_data) / "ConversorLocal"
    else:
        log_dir = Path(tempfile.gettempdir()) / "conversor_local"
    log_dir.mkdir(parents=True, exist_ok=True)
    return log_dir / "conversor.log"


def _ensure_stdio() -> None:
    """Garante stdout/stderr válidos sob pythonw.exe para evitar crash no Uvicorn."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        log_file = _get_log_path().open("a", encoding="utf-8", buffering=1)
    except OSError:
        log_file = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = log_file
    if sys.stderr is None:
        sys.stderr = log_file


_ensure_stdio()

import uvicorn

from app.core.env_check import find_edge_executable
from app.main import app


def find_free_port(host: str = "127.0.0.1") -> int:
    """Encontra uma porta TCP livre em localhost."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def wait_for_health(base_url: str, timeout: float = 15.0) -> bool:
    """Aguarda o servidor local responder HTTP 200 em /api/health."""
    health_url = f"{base_url}/api/health"
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(health_url, timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.1)
    return False


def get_edge_profile_dir() -> Path:
    """Retorna pasta de perfil dedicada para persistir tema e controlar fechamento."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        profile_dir = Path(local_app_data) / "ConversorLocal" / "edge_profile"
    else:
        profile_dir = Path(tempfile.gettempdir()) / "conversor_local_edge_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    return profile_dir


def launch_edge_app(url: str) -> subprocess.Popen[bytes] | None:
    """Abre a interface em janela dedicada do Microsoft Edge (--app)."""
    edge_path = find_edge_executable()
    if not edge_path:
        return None
    profile_dir = get_edge_profile_dir()
    cmd = [
        edge_path,
        f"--app={url}",
        f"--user-data-dir={profile_dir}",
        "--window-size=880,840",
        "--no-first-run",
        "--disable-extensions",
        "--disable-background-mode",
    ]
    return subprocess.Popen(cmd)


def _notify_error(message: str) -> None:
    if sys.stderr is not None and not _is_windowless():
        print(message, file=sys.stderr, flush=True)
        return
    try:
        ctypes.windll.user32.MessageBoxW(0, message, "Conversor Local", 0x10)
    except Exception:
        pass


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Inicia o Conversor Local Offline em 127.0.0.1."
    )
    parser.add_argument(
        "--port",
        type=int,
        default=0,
        help="Porta local (0 escolhe automaticamente uma porta livre).",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Inicia apenas o servidor local, sem abrir janela ou navegador.",
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help="Abre no navegador padrão em vez da janela dedicada do Edge.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    host = "127.0.0.1"
    port = args.port if args.port > 0 else find_free_port(host)
    base_url = f"http://{host}:{port}"

    windowless = _is_windowless()
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="warning",
        use_colors=False if windowless else None,
        log_config=None if windowless else uvicorn.config.LOGGING_CONFIG,
    )
    server = uvicorn.Server(config)
    # Desativa handlers na thread secundária; o controle de sinal fica na thread principal.
    server.install_signal_handlers = lambda: None

    server_thread = threading.Thread(target=server.run, daemon=False)
    server_thread.start()

    stop_event = threading.Event()

    def _handle_stop(_signum: int, _frame: object) -> None:
        stop_event.set()
        server.should_exit = True

    signal.signal(signal.SIGINT, _handle_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_stop)

    try:
        if not wait_for_health(base_url, timeout=15.0):
            server.should_exit = True
            server_thread.join(timeout=5)
            _notify_error(f"Não foi possível iniciar o servidor local em {base_url}.")
            return 1

        if args.no_browser:
            if sys.stdout is not None:
                print(f"Conversor Local rodando em {base_url}", flush=True)
            while not stop_event.is_set() and server_thread.is_alive():
                stop_event.wait(timeout=0.3)
            return 0

        edge_proc: subprocess.Popen[bytes] | None = None
        if not args.browser:
            edge_proc = launch_edge_app(base_url)

        if edge_proc is not None:
            while edge_proc.poll() is None and not stop_event.is_set():
                time.sleep(0.25)
            if edge_proc.poll() is None and stop_event.is_set():
                edge_proc.terminate()
            return 0

        # Fallback: navegador padrão do sistema
        webbrowser.open(base_url)
        if sys.stdout is not None:
            print(f"Conversor Local aberto no navegador: {base_url}", flush=True)
        while not stop_event.is_set() and server_thread.is_alive():
            stop_event.wait(timeout=0.3)
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        server.should_exit = True
        server_thread.join(timeout=5)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        err_text = traceback.format_exc()
        try:
            _get_log_path().write_text(err_text, encoding="utf-8")
        except OSError:
            pass
        _notify_error(f"Erro ao iniciar o Conversor Local:\n{exc}\n\nLog: {_get_log_path()}")
        raise SystemExit(1)
