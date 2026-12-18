"""Decode human-readable command output only. Codex JSON streams stay UTF-8."""

import codecs
import sys
from functools import lru_cache


@lru_cache(maxsize=1)
def _windows_encodings() -> tuple[str, ...]:
    if sys.platform != "win32":
        return ()
    import ctypes

    api = ctypes.windll.kernel32
    pages = (api.GetConsoleOutputCP(), api.GetOEMCP(), api.GetACP())
    return tuple(dict.fromkeys(f"cp{cp}" for cp in pages if cp and cp != 65001))


def decode_output(data: bytes) -> str:
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    data = data.removeprefix(codecs.BOM_UTF8)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    encodings = _windows_encodings()
    if not encodings:
        return data.decode("utf-8", errors="replace")

    # Git headers and diagnostics may be UTF-8 even when file lines use an OEM page.
    def line_text(line: bytes) -> str:
        for encoding in ("utf-8", *encodings):
            try:
                return line.decode(encoding)
            except (LookupError, UnicodeDecodeError):
                continue
        return line.decode("utf-8", errors="replace")

    return "\n".join(map(line_text, data.split(b"\n")))
