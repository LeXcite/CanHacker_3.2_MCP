"""Firmware package listing (P6.5): .fw/.fw2 headers from the vendor tree.

Each package is an INI-like ``[Firmware]`` header (PkgVersion,
Signature, Device, Index, Version, DeviceOptions, Name, PkgOption)
followed by a ``[Data]`` binary payload (custom compression; flashing
it is the UBT job -- P6.6, deferred). ``firmware_flash`` needs the
payload RE; listing and identity do not.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

#: Payload marker separating the INI header from the binary data.
_DATA_MARKER = b"[Data]"

#: Default scan root: the extracted CarBUSAnalyzer UBT tree.
DEFAULT_FIRMWARE_DIR = (Path(__file__).resolve().parent.parent
                        / "vendor" / "carbus-analyzer" / "UBT"
                        / "firmware files")


@dataclass(frozen=True)
class FirmwareInfo:
    """Parsed identity of one firmware package (header fields only)."""

    path: str
    pkg_version: str | None
    signature: str
    device: str
    index: str
    version: str
    device_options: str
    name: str
    pkg_option: str
    data_size: int
    format: str          # file suffix: "fw" or "fw2" for vendor pkgs

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "pkg_version": self.pkg_version,
            "signature": self.signature,
            "device": self.device,
            "index": self.index,
            "version": self.version,
            "device_options": self.device_options,
            "name": self.name,
            "pkg_option": self.pkg_option,
            "data_size": self.data_size,
            "format": self.format,
        }


def _version_key(version: str) -> tuple:
    try:
        return tuple(int(part) for part in version.split("."))
    except ValueError:
        return (0,)


def parse_firmware_header(path) -> FirmwareInfo:
    """Parse one .fw/.fw2 package header; payload size is measured."""
    raw = Path(path).read_bytes()
    cut = raw.find(_DATA_MARKER)
    if cut < 0:
        raise ValueError(
            f"{path}: no [{_DATA_MARKER.decode()}] section -- "
            "not a firmware package")
    header_text = raw[:cut].decode("ascii", errors="replace")
    fields: dict[str, str] = {}
    in_section = False
    for line in header_text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            in_section = (line == "[Firmware]")
            continue
        if in_section and "=" in line:
            key, _, value = line.partition("=")
            fields[key.strip()] = value.strip()
    if "Version" not in fields:
        raise ValueError(
            f"{path}: [Firmware] section without Version -- "
            "not a firmware package")
    suffix = Path(path).suffix.lstrip(".")
    # the payload starts after the [Data] marker AND its line
    # separator -- data_size must not count the separator (LOW-3)
    payload_start = cut + len(_DATA_MARKER)
    while (payload_start < len(raw)
           and raw[payload_start] in (0x0D, 0x0A)):
        payload_start += 1
    return FirmwareInfo(
        path=str(path),
        pkg_version=fields.get("PkgVersion"),
        signature=fields.get("Signature", ""),
        device=fields.get("Device", ""),
        index=fields.get("Index", ""),
        version=fields["Version"],
        device_options=fields.get("DeviceOptions", ""),
        name=fields.get("Name", ""),
        pkg_option=fields.get("PkgOption", ""),
        data_size=len(raw) - payload_start,
        format=suffix,
    )


def firmware_scan(directory
                  ) -> tuple[list[FirmwareInfo], list[dict]]:
    """Scan a directory tree; return ``(parsed, skipped)``.

    ``skipped`` entries are ``{"path": ..., "error": ...}`` for
    corrupt packages -- one bad file must not lose the whole listing
    (LOW-4). ``infos`` is sorted by identity, ``skipped`` by path.
    """
    root = Path(directory)
    if not root.is_dir():
        raise FileNotFoundError(
            f"firmware directory not found: {root}")
    paths = sorted(root.rglob("*.fw")) + sorted(root.rglob("*.fw2"))
    infos: list[FirmwareInfo] = []
    skipped: list[dict] = []
    for path in paths:
        try:
            infos.append(parse_firmware_header(path))
        except (ValueError, OSError) as exc:
            skipped.append({"path": str(path), "error": str(exc)})
    infos.sort(key=lambda info: (
        info.device, _version_key(info.version), info.format,
        info.path))
    skipped.sort(key=lambda entry: entry["path"])
    return infos, skipped


def firmware_list(directory) -> list[FirmwareInfo]:
    """Scan a directory tree for .fw/.fw2 packages, sorted by identity."""
    infos, _ = firmware_scan(directory)
    return infos