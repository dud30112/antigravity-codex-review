"""Side-by-side benchmark comparing agy-codex-orbit vs antigravity-codex-review."""

from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import time
from pathlib import Path

NEW_ROOT = Path(__file__).resolve().parent.parent
OLD_ROOT = Path.home() / ".gemini" / "config" / "plugins" / "agy-codex-orbit"


def _load_create_server(repo_root: Path):
    sys.path.insert(0, str(repo_root))
    for mod in list(sys.modules):
        if mod == "server" or mod.startswith("server."):
            del sys.modules[mod]
    spec = importlib.util.spec_from_file_location("server.main", repo_root / "server" / "main.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["server.main"] = module
    spec.loader.exec_module(module)
    # Keep network latency out of the local data-loading benchmark.
    module.read_cached_codex_quota = lambda **_: ({"codex": {"available": True}}, True)
    return module.create_server


def _bench_html_reads(html_path: Path, cached: bool, rounds: int = 30) -> float:
    t0 = time.perf_counter()
    cache = None
    for _ in range(rounds):
        if cached:
            _ = html_path.stat().st_mtime_ns
            if cache is None:
                cache = html_path.read_text(encoding="utf-8")
        else:
            _ = html_path.read_text(encoding="utf-8")
    return (time.perf_counter() - t0) * 1000.0 / rounds


def main() -> None:
    new_html = NEW_ROOT / "dist" / "index.html"
    old_html = OLD_ROOT / "dist" / "index.html"

    new_size = new_html.stat().st_size if new_html.exists() else 0
    old_size = old_html.stat().st_size if old_html.exists() else 0

    print("=== Bundle Size ===")
    print(f"Old (agy-codex-orbit):          {old_size:>10,} bytes ({old_size / 1024:.1f} KB)")
    print(f"New (antigravity-codex-review): {new_size:>10,} bytes ({new_size / 1024:.1f} KB)")
    if old_size > 0:
        print(f"Reduction:                      {(1 - new_size / old_size) * 100:.1f}%")

    print("\n=== HTML Resource Serve (avg over 30 opens) ===")
    old_read_ms = _bench_html_reads(old_html, cached=False) if old_html.exists() else 0.0
    new_read_ms = _bench_html_reads(new_html, cached=True) if new_html.exists() else 0.0
    print(f"Old disk read:   {old_read_ms:.3f} ms/open")
    print(f"New mtime cache: {new_read_ms:.3f} ms/open ({old_read_ms / max(new_read_ms, 0.001):.1f}x faster)")

    print("\n=== Warm backend calls (no host rendering, same page size) ===")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)

        # Benchmark New (0-RTT: open_codex_review already includes first 25 sessions + settings + quota)
        new_create = _load_create_server(NEW_ROOT)
        new_srv = new_create(data_dir=tmp_path / "new_data", warmup=False)
        new_tools = {t.name: t for t in new_srv._tool_manager.list_tools()}
        open_new_fn = new_tools["open_codex_review"].fn

        # Warm once to avoid cold OS page-cache skew, then average 5 runs
        open_new_fn()
        t0 = time.perf_counter()
        for _ in range(5):
            res_new = open_new_fn()
        new_first_ms = (time.perf_counter() - t0) * 1000.0 / 5
        new_payload_bytes = len(json.dumps(res_new.structured_content, ensure_ascii=False).encode("utf-8"))

        # Benchmark Old (2-step: open_codex_orbit + orbit_bootstrap(limit=25))
        if OLD_ROOT.exists():
            old_create = _load_create_server(OLD_ROOT)
            old_srv = old_create(data_dir=tmp_path / "old_data", warmup=False)
            old_tools = {t.name: t for t in old_srv._tool_manager.list_tools()}
            open_old_fn = old_tools["open_codex_orbit"].fn
            boot_old_fn = old_tools["orbit_bootstrap"].fn

            open_old_fn()
            boot_old_fn(limit=25)
            t0 = time.perf_counter()
            for _ in range(5):
                _ = open_old_fn()
                res_old = boot_old_fn(limit=25)
            old_first_ms = (time.perf_counter() - t0) * 1000.0 / 5
            old_payload_bytes = len(json.dumps(res_old.structured_content, ensure_ascii=False).encode("utf-8"))

            print(f"Old (open + bootstrap 25):     {old_first_ms:.2f} ms | payload {old_payload_bytes / 1024:.1f} KB")
            print(f"New (embedded open 25 sessions):   {new_first_ms:.2f} ms | payload {new_payload_bytes / 1024:.1f} KB")
            print(f"Warm backend ratio:    {old_first_ms / max(new_first_ms, 0.01):.2f}x")
        else:
            print(f"New (embedded open 25 sessions):   {new_first_ms:.2f} ms | payload {new_payload_bytes / 1024:.1f} KB")


if __name__ == "__main__":
    main()
