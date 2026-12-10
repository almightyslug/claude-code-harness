"""The languages that the practice checks know, and the rule that maps a path to one of them."""
from __future__ import annotations

from pathlib import Path

LANGUAGES: tuple[str, ...] = ("python", "typescript", "rust", "shell")

_BY_EXTENSION = {
    ".py": "python",
    ".ts": "typescript", ".tsx": "typescript", ".js": "typescript",
    ".jsx": "typescript", ".mjs": "typescript", ".cjs": "typescript",
    ".rs": "rust",
    ".sh": "shell", ".bash": "shell",
}
_SHELLS = {"sh", "bash", "dash", "ksh"}
_SHEBANG_BYTES = 128


def language_of(path: Path) -> str | None:
    """Return the language of a file by its extension or shell shebang, or None."""
    if path.suffix:
        return _BY_EXTENSION.get(path.suffix)
    try:
        resolved = path.resolve()
        if not resolved.is_file():
            return None
        with resolved.open("rb") as handle:
            head = handle.read(_SHEBANG_BYTES)
    except (OSError, RuntimeError):
        return None
    return "shell" if _is_shell_shebang(head.decode("utf-8", errors="replace")) else None


def _is_shell_shebang(head: str) -> bool:
    lines = head.splitlines()
    if not lines or not lines[0].startswith("#!"):
        return False
    words = lines[0][2:].split()
    if words and Path(words[0]).name == "env":
        words = [word for word in words[1:] if not word.startswith("-") and "=" not in word]
    return bool(words) and Path(words[0]).name in _SHELLS
