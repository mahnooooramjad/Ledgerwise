"""Builds the submission archive dist/Ledgerwise-Assignment2-Python.zip.

Run from anywhere with any Python 3.10+ (no third-party packages):
    python scripts/make_submission.py

The zip holds one top-level folder, Ledgerwise-Assignment2-Python/, with the
files listed in INCLUDE (directories are walked recursively), minus anything
matching EXCLUDE. SUBMISSION.pdf is added at the top level if it exists, so
rerun this script after adding the report.
"""

from __future__ import annotations

import fnmatch
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOP = "Ledgerwise-Assignment2-Python"
ZIP_PATH = ROOT / "dist" / f"{TOP}.zip"

#: Files and directories to package, relative to the repository root.
INCLUDE: tuple[str, ...] = (
    "README.md",
    "requirements.txt",
    "requirements-dev.txt",
    "pyproject.toml",
    "scripts",
    "ledgerwise",
    "policies",
    "tests",
    "docs",
    ".vscode/launch.json",
    ".vscode/settings.json",
    ".vscode/extensions.json",
    "SUBMISSION.pdf",
)

#: Names (any path component) or file patterns never to package.
EXCLUDE: tuple[str, ...] = (
    ".venv", "venv", "__pycache__", "*.pyc", "*.pyo", ".pytest_cache", ".coverage",
    "htmlcov", ".git", "dist", ".idea", ".DS_Store", ".env", "*.env", ".env.*",
)


def excluded(rel: Path) -> bool:
    """Decides whether a path is left out of the archive.

    Requires: ``rel`` is relative to the repository root.
    Returns: True iff some component of ``rel`` matches an EXCLUDE pattern.
    Raises: nothing.
    """
    return any(fnmatch.fnmatch(part, pattern) for part in rel.parts for pattern in EXCLUDE)


def collect() -> list[Path]:
    """Lists the files to package.

    Requires: nothing.
    Returns: sorted relative paths of the existing INCLUDE entries' files,
        without EXCLUDE matches. Missing optional entries are skipped.
    Raises: nothing.
    """
    files: set[Path] = set()
    for entry in INCLUDE:
        path = ROOT / entry
        if path.is_file():
            files.add(path.relative_to(ROOT))
        elif path.is_dir():
            files.update(p.relative_to(ROOT) for p in path.rglob("*") if p.is_file())
    return sorted(f for f in files if not excluded(f))


def main() -> None:
    """Writes the zip and prints a summary.

    Requires: write access to dist/.
    Effects: (re)creates dist/Ledgerwise-Assignment2-Python.zip.
    Raises: OSError if a file cannot be read or the zip cannot be written.
    """
    files = collect()
    ZIP_PATH.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(ZIP_PATH, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for rel in files:
            archive.write(ROOT / rel, f"{TOP}/{rel.as_posix()}")
    has_pdf = Path("SUBMISSION.pdf") in files
    print(f"Wrote {ZIP_PATH.relative_to(ROOT).as_posix()}: {len(files)} files, "
          f"{ZIP_PATH.stat().st_size:,} bytes; SUBMISSION.pdf included: {'yes' if has_pdf else 'no'}")


if __name__ == "__main__":
    main()
