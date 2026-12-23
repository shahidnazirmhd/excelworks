"""Safe file-system helpers: names, output paths, overwrite policy, atomic writes, ZIP extraction."""
from __future__ import annotations

import os
import re
import shutil
import uuid
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Literal, Sequence

from app.constants import SUPPORTED_INPUT_EXTENSIONS

OverwritePolicy = Literal["rename", "overwrite", "error"]

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}

MAX_ZIP_MEMBERS = 500
MAX_ZIP_UNCOMPRESSED = 4 * 1024**3  # 4 GB


class FileSafetyError(Exception):
    """A path or archive failed a safety check. The message is user-presentable."""


def sanitize_filename(name: str, fallback: str = "output", max_len: int = 150) -> str:
    """Make `name` a valid file name stem on Windows and POSIX."""
    cleaned = _INVALID_CHARS.sub("_", str(name)).strip().rstrip(". ")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = fallback
    if cleaned.split(".")[0].upper() in _RESERVED:
        cleaned = f"_{cleaned}"
    return cleaned[:max_len].rstrip(". ") or fallback


def ensure_output_dir(path: str | Path) -> Path:
    """Create the folder if needed and prove it is writable before any work starts."""
    if not str(path).strip():
        raise FileSafetyError("Choose an output folder.")
    folder = Path(path).expanduser()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / f".ew_write_test_{uuid.uuid4().hex}"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError as exc:
        raise FileSafetyError(f"The output folder is not writable: {folder} ({exc.strerror or exc})") from exc
    return folder


def _same_file(a: Path, b: Path) -> bool:
    try:
        return a.exists() and b.exists() and os.path.samefile(a, b)
    except OSError:
        return False


def resolve_output_path(path: str | Path, policy: OverwritePolicy = "rename",
                        protected: Sequence[str | Path] = ()) -> Path:
    """Decide the final path for a new file.

    * `protected` files (the inputs) are NEVER overwritten, whatever the policy.
    * rename    -> name_1.ext, name_2.ext ... until a free name is found
    * overwrite -> same path (the atomic writer replaces the old file)
    * error     -> FileExistsError if the path exists
    """
    path = Path(path)
    protected_paths = [Path(p) for p in protected]
    if any(_same_file(path, p) for p in protected_paths):
        policy = "rename"
    if not path.exists():
        return path
    if policy == "overwrite":
        return path
    if policy == "error":
        raise FileExistsError(f"The file already exists: {path}")
    n = 1
    while True:
        candidate = path.with_name(f"{path.stem}_{n}{path.suffix}")
        if not candidate.exists() and not any(_same_file(candidate, p) for p in protected_paths):
            return candidate
        n += 1


@contextmanager
def atomic_target(final_path: Path) -> Iterator[Path]:
    """Yield a temporary path next to `final_path`; replace the target only if the body succeeds.

    A crash, cancel or full disk therefore never leaves a half-written file under the final name.
    """
    final_path = Path(final_path)
    tmp = final_path.with_name(f".{final_path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        yield tmp
        os.replace(tmp, final_path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def remove_quietly(paths: Sequence[str | Path]) -> None:
    for p in paths:
        try:
            Path(p).unlink(missing_ok=True)
        except OSError:
            pass


def _unique_member_name(name: str, used: set[str]) -> str:
    stem, suffix = Path(name).stem, Path(name).suffix
    candidate, n = name, 2
    while candidate.lower() in used:
        candidate = f"{stem}_{n}{suffix}"
        n += 1
    used.add(candidate.lower())
    return candidate


def extract_zip(zip_path: str | Path, dest_dir: str | Path) -> list[Path]:
    """Extract the supported, non-nested files of a ZIP into `dest_dir` (flat) and return them.

    Protections: no path traversal (members are written by *name only*), member-count and
    total-size limits (zip bombs), nested archives and unsupported types are skipped.
    """
    zip_path, dest_dir = Path(zip_path), Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        zf = zipfile.ZipFile(zip_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise FileSafetyError(f"The ZIP file is damaged or unreadable: {zip_path.name}") from exc
    extracted: list[Path] = []
    used: set[str] = set()
    with zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        if len(infos) > MAX_ZIP_MEMBERS:
            raise FileSafetyError(f"The ZIP contains {len(infos)} files; the limit is {MAX_ZIP_MEMBERS}.")
        if sum(i.file_size for i in infos) > MAX_ZIP_UNCOMPRESSED:
            raise FileSafetyError("The ZIP expands to more than 4 GB and was rejected.")
        for info in infos:
            base = Path(info.filename.replace("\\", "/")).name
            ext = Path(base).suffix.lower()
            if not base or base.startswith(("~$", ".")) or ext == ".zip" or ext not in SUPPORTED_INPUT_EXTENSIONS:
                continue
            target = dest_dir / _unique_member_name(sanitize_filename(Path(base).stem) + ext, used)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out, length=1024 * 1024)
            extracted.append(target)
    return extracted
