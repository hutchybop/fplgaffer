"""Publish complete text reports and keep history reads safe during concurrent runs."""

import os
import stat
from itertools import count
from pathlib import Path
from tempfile import NamedTemporaryFile

REPORTS = Path("reports")


def save_report(base_name: str, content: str) -> str:
    """Atomically publish a complete file under the next available report name."""
    REPORTS.mkdir(exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(
            dir=REPORTS, suffix=".pending", delete=False, mode="w", encoding="utf-8"
        ) as draft:
            temporary = Path(draft.name)
            draft.write(content)
        for run in count(1):
            suffix = f"_{run}" if run > 1 else ""
            name = f"{base_name}{suffix}.txt"
            try:
                # Link on the same filesystem without replacing a concurrent run.
                os.link(temporary, REPORTS / name)
            except FileExistsError:
                continue
            return name
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def list_reports() -> list[str]:
    """Return regular reports newest first, skipping concurrent deletions."""
    reports = []
    try:
        with os.scandir(REPORTS) as entries:
            for entry in entries:
                if entry.name.endswith(".txt"):
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    if stat.S_ISREG(info.st_mode):
                        reports.append((info.st_mtime, entry.name))
    except FileNotFoundError:
        return []
    return [name for _, name in sorted(reports, reverse=True)]


def _report_path(filename: str) -> Path:
    if (
        "\x00" in filename
        or not filename.endswith(".txt")
        or Path(filename).name != filename
    ):
        raise FileNotFoundError
    path = REPORTS / filename
    if not stat.S_ISREG(path.lstat().st_mode):
        raise FileNotFoundError
    return path


def read_report(filename: str) -> str:
    return _report_path(filename).read_text(encoding="utf-8")


def delete_report(filename: str) -> None:
    _report_path(filename).unlink()
