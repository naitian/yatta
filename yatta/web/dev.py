"""Utilities for the development server."""

import atexit
import os
import shutil
import signal
import subprocess
import time
import sys
import urllib.request

from yatta.utils import FRONTEND_DIR, SRC_DIR

SERVER_DEV_PORT = 4123


def _is_port_serving(port: int) -> bool:
    """Check if an HTTP server is responding on localhost:port."""
    try:
        urllib.request.urlopen(f"http://localhost:{port}", timeout=1)
        return True
    except Exception:
        return False


def _kill_port(port: int) -> None:
    """Kill whatever process is listening on the given port (macOS/Linux)."""
    try:
        result = subprocess.run(
            ["lsof", "-ti", f":{port}", "-sTCP:LISTEN"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        for pid in result.stdout.strip().split("\n"):
            if pid:
                try:
                    os.kill(int(pid), signal.SIGTERM)
                except ProcessLookupError:
                    pass
    except (FileNotFoundError, subprocess.TimeoutExpired):
        # lsof not available (e.g. Windows) — not much we can do
        pass


def _wait_for_port(port: int, timeout: float = 30.0) -> bool:
    """Poll until an HTTP server responds on localhost:port. Returns True if ready."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _is_port_serving(port):
            return True
        time.sleep(0.5)
    return False


def setup_frontend_dev():
    """Set up the frontend for development."""
    # check if npm is installed
    if not shutil.which("npm"):
        print("npm is required to run the development server", file=sys.stderr)
        return False

    # skip npm install if already set up
    if (FRONTEND_DIR / "node_modules").is_dir():
        print("Frontend dependencies already installed. Skipping npm install.")
        return True

    print("Installing frontend dependencies...")
    subprocess.run(["npm", "install"], cwd=FRONTEND_DIR)
    return True


def run_frontend_dev(port: int = 5173) -> None:
    """Run the frontend development server."""
    if _is_port_serving(port):
        print(f"Vite already running on port {port}. Skipping startup.")
    else:
        print("Running frontend development server...")
        shutil.rmtree(SRC_DIR / "client" / "dist", ignore_errors=True)
        subprocess.Popen(
            ["npm", "run", "dev", "--", "--port", str(port)],
            cwd=FRONTEND_DIR,
        )
        if not _wait_for_port(port):
            print(f"Warning: Vite didn't respond on port {port} within 30s.", file=sys.stderr)
        else:
            print(f"Vite dev server ready on port {port}.")

    atexit.register(lambda: _kill_port(port))
