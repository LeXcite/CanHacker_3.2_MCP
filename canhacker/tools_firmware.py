"""Firmware MCP tools (P6.5): list packages from the vendor tree."""
from __future__ import annotations

from typing import TYPE_CHECKING

from .firmware import DEFAULT_FIRMWARE_DIR
from .firmware import firmware_scan as scan_firmware
from .harness import ServerState, guard

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer


def register_firmware_tools(server: MCPServer,
                            state: ServerState) -> None:

    @server.tool()
    @guard(state)
    def firmware_list(directory: str | None = None) -> dict:
        """List .fw/.fw2 firmware packages with parsed headers (P6.5).

        ``directory`` defaults to the extracted CarBUSAnalyzer UBT
        tree inside this repository. Each entry carries Device,
        Version, Index, DeviceOptions, PkgOption, Signature and the
        [Data] payload size. Corrupt packages land in ``skipped``
        instead of losing the listing. Flashing (UBT protocol) is
        P6.6.
        """
        root = directory if directory is not None else str(
            DEFAULT_FIRMWARE_DIR)
        try:
            infos, skipped = scan_firmware(root)
        except FileNotFoundError:
            return {"count": 0, "firmware": [], "skipped": [],
                    "directory": root,
                    "note": "vendor tree not found -- pass a directory"}
        return {"count": len(infos), "skipped": skipped,
                "directory": root,
                "firmware": [info.to_dict() for info in infos]}