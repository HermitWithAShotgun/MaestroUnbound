"""Maestro curl downloader (added by Local AI Helper).

Makes huggingface_hub fetch every file with curl.exe (plain HTTP, IPv4,
resumable, auto-retry, stall detection) instead of the Xet backend.
If curl fails, falls back to huggingface_hub's own plain-HTTP path with
Xet disabled. Disable entirely with env var MAESTRO_CURL_DOWNLOAD=0.
Log lines are prefixed with [curl_download].
"""
import os
import sys

_TARGET = "huggingface_hub.file_download"


def _log(msg):
    try:
        print(f"[curl_download] {msg}", flush=True)
    except Exception:
        pass


def _control():
    m = sys.modules.get("services.download_control") or sys.modules.get("app.services.download_control")
    try:
        return m.current_download_control() if m else None
    except Exception:
        return None


def _q(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _curl_fetch(curl, url, path, headers, expected, name):
    import subprocess
    import tempfile
    import time
    from pathlib import Path

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    size = path.stat().st_size if path.exists() else 0
    if expected and size > expected:
        path.unlink()
        size = 0
    if expected and size == expected:
        return True

    cfg = [
        "url = " + _q(url),
        "output = " + _q(path.as_posix()),
        "location", "ipv4", "fail", "silent", "show-error",
        "continue-at = -",
        "retry = 30", "retry-delay = 5", "retry-all-errors",
        "connect-timeout = 20", "speed-limit = 1", "speed-time = 60",
    ]
    for k, v in (headers or {}).items():
        if str(k).lower() == "range":
            continue
        cfg.append("header = " + _q(f"{k}: {v}"))
    cfg_text = "\n".join(cfg) + "\n"

    try:
        from tqdm import tqdm
        bar = tqdm(total=expected, initial=size, unit="B", unit_scale=True, desc=name)
    except Exception:
        bar = None

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        for attempt in range(1, 6):
            err = tempfile.TemporaryFile()
            proc = subprocess.Popen([curl, "-K", "-"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                    stderr=err, creationflags=flags)
            try:
                proc.stdin.write(cfg_text.encode("utf-8"))
                proc.stdin.close()
                while proc.poll() is None:
                    time.sleep(1)
                    c = _control()
                    if c is not None and c.cancel_requested:
                        proc.kill()
                        c.check()
                    if bar is not None and path.exists():
                        n = path.stat().st_size
                        if n > bar.n:
                            bar.update(n - bar.n)
            finally:
                if proc.poll() is None:
                    proc.kill()
            n = path.stat().st_size if path.exists() else 0
            if bar is not None and n > bar.n:
                bar.update(n - bar.n)
            if proc.returncode == 0 and (not expected or n == expected):
                return True
            err.seek(0)
            _log(f"{name}: curl attempt {attempt} ended (code {proc.returncode}, {n}/{expected} bytes): "
                 + err.read().decode("utf-8", "replace").strip()[-300:])
            err.close()
            if expected and n > expected:
                path.unlink()
            time.sleep(5)
        return False
    finally:
        if bar is not None:
            bar.close()


def _patch(fd):
    if getattr(fd, "_maestro_curl_patched", False):
        return
    import inspect
    import shutil
    from pathlib import Path

    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        _log("curl not found, leaving huggingface_hub downloads unchanged")
        return
    original = fd._download_to_tmp_and_move
    sig = inspect.signature(original)

    def download_with_curl(*args, **kwargs):
        bound = sig.bind(*args, **kwargs)
        a = bound.arguments
        inc = Path(a["incomplete_path"])
        dest = Path(a["destination_path"])
        force = a.get("force_download")
        if (dest.exists() and not force) or a.get("proxies"):
            return original(*args, **kwargs)
        name = a.get("filename") or dest.name
        ok = False
        try:
            if force and inc.exists():
                inc.unlink()
            _log(f"downloading {name} with curl")
            ok = _curl_fetch(curl, a["url_to_download"], inc, a.get("headers"), a.get("expected_size"), name)
        except Exception as e:
            if type(e).__name__ == "DownloadCancelled":
                raise
            _log(f"{name}: curl error {e!r}")
        if ok:
            fd._chmod_and_move(inc, dest)
            _log(f"{name}: done")
            return None
        _log(f"{name}: curl failed, falling back to plain HTTP download")
        if "xet_file_data" in a:
            a["xet_file_data"] = None
        return original(*bound.args, **bound.kwargs)

    fd._download_to_tmp_and_move = download_with_curl
    fd._maestro_curl_patched = True
    _log("installed")


class _Finder:
    """Patch huggingface_hub.file_download right after it is first imported."""

    def find_spec(self, name, path=None, target=None):
        if name != _TARGET:
            return None
        sys.meta_path.remove(self)
        try:
            import importlib.util
            spec = importlib.util.find_spec(name)
        finally:
            pass
        if spec is None or spec.loader is None:
            return spec
        loader = spec.loader
        orig_exec = loader.exec_module

        def exec_module(module):
            orig_exec(module)
            try:
                _patch(module)
            except Exception as e:
                _log(f"patch failed: {e!r}")

        loader.exec_module = exec_module
        return spec


if os.environ.get("MAESTRO_CURL_DOWNLOAD", "1") != "0":
    if _TARGET in sys.modules:
        _patch(sys.modules[_TARGET])
    else:
        sys.meta_path.insert(0, _Finder())
