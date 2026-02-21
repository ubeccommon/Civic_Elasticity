#!/usr/bin/env python3
"""
CSRE Project Structure Discovery Script

Generates a comprehensive directory tree with file metadata.
Run from the project root:

    cd ~/CSRE
    python3 discover_structure.py > structure.txt

Or specify a path:

    python3 discover_structure.py /path/to/project > structure.txt
"""
import os
import sys
from datetime import datetime
from pathlib import Path

# Directories / patterns to skip
SKIP_DIRS = {
    '.git', '__pycache__', 'node_modules', '.venv', 'venv',
    'env', '.env', '.mypy_cache', '.pytest_cache', '.tox',
    'egg-info', '.eggs', 'dist', 'build',
}
SKIP_SUFFIXES = {'.pyc', '.pyo', '.egg', '.whl'}


def human_size(nbytes: int) -> str:
    for unit in ('B', 'KB', 'MB', 'GB'):
        if abs(nbytes) < 1024:
            return f"{nbytes:6.1f} {unit}"
        nbytes /= 1024
    return f"{nbytes:6.1f} TB"


def should_skip(name: str) -> bool:
    if name in SKIP_DIRS:
        return True
    if any(name.endswith(s) for s in SKIP_SUFFIXES):
        return True
    return False


def walk_tree(root: Path, prefix: str = "", is_last: bool = True,
              lines: list = None, stats: dict = None):
    """Recursively build tree lines with metadata."""
    if lines is None:
        lines = []
    if stats is None:
        stats = {"files": 0, "dirs": 0, "total_bytes": 0, "by_ext": {}}

    try:
        entries = sorted(root.iterdir(), key=lambda e: (e.is_file(), e.name.lower()))
    except PermissionError:
        lines.append(f"{prefix}[permission denied]")
        return lines, stats

    # Filter
    entries = [e for e in entries if not should_skip(e.name)]

    for i, entry in enumerate(entries):
        is_last_entry = (i == len(entries) - 1)
        connector = "└── " if is_last_entry else "├── "
        extension = "    " if is_last_entry else "│   "

        if entry.is_dir():
            stats["dirs"] += 1
            n_children = sum(1 for _ in entry.iterdir()) if entry.exists() else 0
            lines.append(f"{prefix}{connector}{entry.name}/  ({n_children} items)")
            walk_tree(entry, prefix + extension, is_last_entry, lines, stats)

        elif entry.is_file():
            stats["files"] += 1
            try:
                size = entry.stat().st_size
                mtime = datetime.fromtimestamp(entry.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            except OSError:
                size = 0
                mtime = "unknown"

            stats["total_bytes"] += size
            ext = entry.suffix.lower() or "(no ext)"
            stats["by_ext"][ext] = stats["by_ext"].get(ext, 0) + 1

            lines.append(f"{prefix}{connector}{entry.name}  [{human_size(size)}]  {mtime}")

    return lines, stats


def discover(root_path: str) -> str:
    root = Path(root_path).resolve()
    if not root.exists():
        return f"ERROR: Path does not exist: {root}"

    output = []
    output.append("=" * 72)
    output.append("CSRE PROJECT STRUCTURE DISCOVERY")
    output.append(f"Root:      {root}")
    output.append(f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    output.append("=" * 72)
    output.append("")

    # --- Section 1: Full tree ---
    output.append("─" * 72)
    output.append("1. DIRECTORY TREE")
    output.append("─" * 72)
    output.append(f"{root.name}/")
    lines, stats = walk_tree(root)
    output.extend(lines)
    output.append("")

    # --- Section 2: Summary stats ---
    output.append("─" * 72)
    output.append("2. SUMMARY")
    output.append("─" * 72)
    output.append(f"  Total directories:  {stats['dirs']}")
    output.append(f"  Total files:        {stats['files']}")
    output.append(f"  Total size:         {human_size(stats['total_bytes'])}")
    output.append("")

    # --- Section 3: File type breakdown ---
    output.append("─" * 72)
    output.append("3. FILE TYPES")
    output.append("─" * 72)
    for ext, count in sorted(stats["by_ext"].items(), key=lambda x: -x[1]):
        output.append(f"  {ext:12s}  {count:4d} file(s)")
    output.append("")

    # --- Section 4: Python module index ---
    output.append("─" * 72)
    output.append("4. PYTHON MODULE INDEX")
    output.append("─" * 72)
    py_files = sorted(root.rglob("*.py"))
    py_files = [f for f in py_files if not any(p in f.parts for p in SKIP_DIRS)]
    for pf in py_files:
        rel = pf.relative_to(root)
        # Extract first docstring or top comment
        doc = ""
        try:
            with open(pf, "r", encoding="utf-8", errors="replace") as fh:
                content = fh.read(2000)
                # Try triple-quote docstring
                for delim in ('"""', "'''"):
                    idx = content.find(delim)
                    if idx != -1:
                        end = content.find(delim, idx + 3)
                        if end != -1:
                            doc = content[idx+3:end].strip().split("\n")[0][:80]
                            break
                # Fallback: first comment line
                if not doc:
                    for line in content.split("\n"):
                        stripped = line.strip()
                        if stripped.startswith("#") and len(stripped) > 2:
                            doc = stripped[1:].strip()[:80]
                            break
        except Exception:
            doc = "[unreadable]"
        output.append(f"  {str(rel):50s}  {doc}")
    output.append("")

    # --- Section 5: SQL file index ---
    output.append("─" * 72)
    output.append("5. SQL FILE INDEX")
    output.append("─" * 72)
    sql_files = sorted(root.rglob("*.sql"))
    sql_files = [f for f in sql_files if not any(p in f.parts for p in SKIP_DIRS)]
    for sf in sql_files:
        rel = sf.relative_to(root)
        comment = ""
        try:
            with open(sf, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    stripped = line.strip()
                    if stripped.startswith("--") and len(stripped) > 3:
                        comment = stripped[2:].strip()[:80]
                        break
        except Exception:
            comment = "[unreadable]"
        output.append(f"  {str(rel):50s}  {comment}")
    output.append("")

    # --- Section 6: Config / env files ---
    output.append("─" * 72)
    output.append("6. CONFIGURATION FILES")
    output.append("─" * 72)
    config_patterns = [
        "*.yml", "*.yaml", "*.toml", "*.cfg", "*.ini", "*.conf",
        "*.env", "*.env.*", "Caddyfile", "Makefile", "Dockerfile",
        "requirements*.txt", "pyproject.toml", "setup.py", "setup.cfg",
    ]
    found_configs = set()
    for pat in config_patterns:
        for cf in root.rglob(pat):
            if not any(p in cf.parts for p in SKIP_DIRS):
                found_configs.add(cf)
    for cf in sorted(found_configs):
        rel = cf.relative_to(root)
        output.append(f"  {rel}")
    if not found_configs:
        output.append("  (none found)")
    output.append("")

    output.append("=" * 72)
    output.append("END OF STRUCTURE REPORT")
    output.append("=" * 72)

    return "\n".join(output)


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "."
    print(discover(target))
