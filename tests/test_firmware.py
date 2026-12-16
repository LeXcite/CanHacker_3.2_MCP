"""Firmware file tests (P6.5): [Firmware] header parsing + directory scan."""
from __future__ import annotations

from pathlib import Path

import pytest

from canhacker.firmware import (
    FirmwareInfo,
    firmware_scan,
    parse_firmware_header,
)

REPO = Path(__file__).resolve().parent.parent
VENDOR_FW = REPO / "vendor" / "carbus-analyzer" / "UBT" / "firmware files"


@pytest.mark.skipif(not VENDOR_FW.is_dir(),
                    reason="vendor tree not present")
def test_parse_real_firmware_header():
    info = parse_firmware_header(
        VENDOR_FW / "CH-407-2.2.8.67.fw")
    assert isinstance(info, FirmwareInfo)
    assert info.device == "CH3x/CH-P"
    assert info.version == "2.2.8.67"
    assert info.index == "E1"
    assert info.pkg_version == "2"
    assert info.pkg_option == "11"
    assert info.format == "fw"
    assert info.data_size > 40000        # binary payload dominates
    assert info.signature                    # non-empty hash
    assert str(info.path).endswith("CH-407-2.2.8.67.fw")


@pytest.mark.skipif(not VENDOR_FW.is_dir(),
                    reason="vendor tree not present")
def test_fw2_variant_detected():
    info = parse_firmware_header(
        VENDOR_FW / "CH-723-2.3.24.122.fw2")
    assert info.format == "fw2"
    assert info.version == "2.3.24.122"


@pytest.mark.skipif(not VENDOR_FW.is_dir(),
                    reason="vendor tree not present")
def test_firmware_scan_scans_and_sorts():
    infos, _ = firmware_scan(VENDOR_FW)
    assert len(infos) == 13              # 13 files in the vendor tree
    devices = {info.device for info in infos}
    assert "CH3x/CH-P" in devices
    # sorted by device then version (numeric-aware)
    keys = [(info.device, info.version) for info in infos]
    assert keys == sorted(keys, key=_version_key)


def _version_key(pair):
    device, version = pair
    return (device, tuple(int(part) for part in version.split(".")))


def test_parse_header_rejects_file_without_section(tmp_path):
    path = tmp_path / "broken.fw"
    path.write_bytes(b"no firmware section here")
    with pytest.raises(ValueError):
        parse_firmware_header(path)


def test_firmware_scan_missing_directory(tmp_path):
    with pytest.raises(OSError):
        firmware_scan(tmp_path / "nowhere")


def test_firmware_info_to_dict():
    info = FirmwareInfo(path="x.fw", pkg_version="2", signature="sig",
                        device="CH3x/CH-P", index="E1",
                        version="2.2.8.67", device_options="000001",
                        name="CAN-Hacker firmware", pkg_option="11",
                        data_size=123, format="fw")
    data = info.to_dict()
    assert data["version"] == "2.2.8.67"
    assert data["format"] == "fw"
    assert data["data_size"] == 123

def test_data_size_excludes_the_section_separator(tmp_path):
    """LOW-3: [Data] payload size must not count the CRLF separator."""
    path = tmp_path / "mini.fw"
    path.write_bytes(b"[Firmware]\nVersion=1.0\n[Data]\r\n\x01\x02\x03")
    info = parse_firmware_header(path)
    assert info.data_size == 3


def test_firmware_scan_skips_corrupt_packages(tmp_path):
    """LOW-4: one bad file must not lose the whole listing."""
    from canhacker.firmware import firmware_scan
    good = tmp_path / "good.fw"
    good.write_bytes(b"[Firmware]\nVersion=1.0\n[Data]\r\n\x00")
    bad = tmp_path / "bad.fw"
    bad.write_bytes(b"no firmware section here")
    infos, skipped = firmware_scan(tmp_path)
    assert [info.version for info in infos] == ["1.0"]
    assert len(skipped) == 1
    assert skipped[0]["path"].endswith("bad.fw")
    assert skipped[0]["error"]
