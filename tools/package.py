"""Builds dist/thryve-submission.zip: `python tools/package.py`

Only the files listed here are included, so an environment, cache, database or .env cannot slip in.
Every file is also scanned for anything that looks like a secret, and one hit stops the build.
"""
from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "dist" / "thryve-submission.zip"
FOLDERS = {"app": {".py"}, "docs": {".md"}, "evals": {".yaml"}, "knowledge": {".md", ".yaml"}, "policies": {".yaml"},
           "scenarios": {".json"}, "tests": {".py", ".json"}, "tools": {".py"}, "web": {".html", ".css", ".js", ".md", ".webp", ".png"}}
BINARY = {".webp", ".png"}
FILES = ["README.md", ".env.example", ".gitignore", "requirements.txt", "requirements-dev.txt", "requirements-ai.txt", "requirements-optimizer.txt", "run.ps1"]
SECRET = re.compile(r"sk-ant-[\w-]{8,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|^\s*ANTHROPIC_API_KEY\s*=\s*[^\s#]+", re.M)


def wanted() -> list[Path]:
    found = [ROOT / name for name in FILES]
    for folder, kinds in FOLDERS.items():
        found += [p for p in (ROOT / folder).rglob("*") if p.is_file() and p.suffix in kinds and "__pycache__" not in p.parts]
    return sorted(found)


def main() -> int:
    files = wanted()
    if leaks := [p.relative_to(ROOT).as_posix() for p in files if p.suffix not in BINARY and SECRET.search(p.read_text(encoding="utf-8"))]:
        print(f"Stopped. These files look like they hold a secret: {', '.join(leaks)}")
        return 1
    TARGET.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(TARGET, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, f"thryve/{path.relative_to(ROOT).as_posix()}")
    print(f"{TARGET.relative_to(ROOT)}: {len(files)} files, {TARGET.stat().st_size / 1024:.0f} KB. No secrets, environment, caches or databases.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
