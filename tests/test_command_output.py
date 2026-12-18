import subprocess
import sys

import pytest

from server import command_output
from server.delegation_store import _read_stderr_tail, run_git


def test_mixed_lines_and_bom(monkeypatch):
    monkeypatch.setattr(command_output, "_windows_encodings", lambda: ("cp936",))
    text = "项目/中文目录 🚀"
    for encoding in ("utf-8", "utf-8-sig", "utf-16"):
        assert command_output.decode_output(text.encode(encoding)) == text
    mixed = (text + "\r\n").encode() + "错误信息".encode("gbk")
    assert command_output.decode_output(mixed) == text + "\r\n错误信息"


def test_git_stdout_stderr(monkeypatch, tmp_path):
    monkeypatch.setattr(command_output, "_windows_encodings", lambda: ("cp936",))
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(
        args, 1, "中文路径\r\n".encode(), "无法读取".encode("gbk")))
    result = run_git(tmp_path, ["status"])
    assert (result.returncode, result.stdout, result.stderr) == (1, "中文路径\n", "无法读取")


def test_stderr_tail(tmp_path, monkeypatch):
    monkeypatch.setattr(command_output, "_windows_encodings", lambda: ("cp936",))
    path = tmp_path / "stderr.log"
    path.write_bytes("错误信息".encode("gbk"))
    assert _read_stderr_tail(str(path)) == "错误信息"
    path.write_bytes("中🚀结束".encode())
    assert _read_stderr_tail(str(path), max_read_bytes=12) == "🚀结束"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell")
def test_windows_powershell_pipe():
    raw = subprocess.check_output([
        "powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
        "[Console]::Write('中文路径 🚀')",
    ], creationflags=subprocess.CREATE_NO_WINDOW)
    assert command_output.decode_output(raw) == "中文路径 🚀"
