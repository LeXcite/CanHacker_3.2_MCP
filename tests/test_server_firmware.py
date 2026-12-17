"""Firmware MCP tool tests (test_server split, cycle L)."""
from canhacker.server import build_server
from tests.helpers import call, mock_state

# -------------------------------------------------- firmware (P6.5)


def test_firmware_list_tool_default_directory():
    server = build_server(mock_state())
    envelope = call(server, "firmware_list")
    assert envelope["ok"] is True
    assert envelope["count"] == 13
    versions = {entry["version"] for entry in envelope["firmware"]}
    assert "2.2.8.67" in versions and "2.3.24.122" in versions
    formats = {entry["format"] for entry in envelope["firmware"]}
    assert formats <= {"fw", "fw2"}


def test_firmware_list_tool_explicit_directory(tmp_path):
    server = build_server(mock_state())
    envelope = call(server, "firmware_list", directory=str(tmp_path))
    assert envelope["ok"] is True
    assert envelope["count"] == 0
    assert envelope["firmware"] == []


def test_firmware_list_tool_reports_skipped(tmp_path):
    """LOW-4: the tool surfaces skipped corrupt packages."""
    (tmp_path / "good.fw").write_bytes(
        b"[Firmware]\nVersion=1.0\n[Data]\r\n\x00")
    (tmp_path / "bad.fw").write_bytes(b"no section")
    server = build_server(mock_state())
    envelope = call(server, "firmware_list", directory=str(tmp_path))
    assert envelope["ok"] is True
    assert envelope["count"] == 1
    assert len(envelope["skipped"]) == 1


def test_firmware_list_tool_missing_directory(tmp_path):
    server = build_server(mock_state())
    envelope = call(server, "firmware_list",
                    directory=str(tmp_path / "nowhere"))
    assert envelope["ok"] is True
    assert envelope["count"] == 0