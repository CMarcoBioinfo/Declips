"""Resolve bundled application resources and external tools."""

import shutil
import sys
from pathlib import Path


def resource_path(*parts):
    """Return a path inside the source tree or PyInstaller bundle."""
    bundle_root = getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])
    return Path(bundle_root).joinpath(*parts)


def executable_path(name):
    """Find an executable bundled with the app, then fall back to PATH."""
    executable_name = f"{name}.exe" if sys.platform == "win32" else name
    bundled = resource_path("bin", executable_name)
    if bundled.is_file():
        return str(bundled)
    return shutil.which(name)
