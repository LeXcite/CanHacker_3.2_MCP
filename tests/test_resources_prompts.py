"""Resources + prompts tests (P7.2/P7.3).

mcp 2.x notes: list/read/get are async; template resources live in
``list_resource_templates`` (not ``list_resources``); the read
payload field is ``.content``; ``{+path}`` templates need
``ResourceSecurity(reject_absolute_paths=False)`` for Windows paths.
"""
from __future__ import annotations

import asyncio
import json

from canhacker.server import build_server
from tests.test_server import FIXTURES, call, mock_state

AUDI = FIXTURES / "audi_a3_ignition_off_v3.trc"
MQB = FIXTURES / "vw_mqb_2010.dbc"


def _read(server, uri: str):
    """Read a resource; return the first content item."""
    return next(iter(asyncio.run(server.read_resource(uri))))


def _resource_uris(server) -> set[str]:
    resources = asyncio.run(server.list_resources())
    return {str(resource.uri) for resource in resources}


def _template_uris(server) -> set[str]:
    templates = asyncio.run(server.list_resource_templates())
    return {template.uri_template for template in templates}


# ----------------------------------------------------------- resources


def test_static_resources_registered():
    server = build_server(mock_state())
    uris = _resource_uris(server)
    assert "device://info" in uris
    assert "protocol://spec" in uris
    assert "filters://current" in uris
    assert "gateway://current" in uris


def test_template_resources_registered():
    server = build_server(mock_state())
    uris = _template_uris(server)
    assert "trace://{+path}" in uris
    assert "dbc://{+path}" in uris


def test_device_info_resource_disconnected_and_connected():
    state = mock_state()
    server = build_server(state)
    payload = json.loads(_read(server, "device://info").content)
    assert payload["connected"] is False

    call(server, "device_connect", port="COM8")
    payload = json.loads(_read(server, "device://info").content)
    assert payload["connected"] is True
    assert payload["identity"]["firmware_version"] == "VB_2020_11_10r"


def test_protocol_spec_resource():
    server = build_server(mock_state())
    text = _read(server, "protocol://spec").content
    assert "CAN-Hacker" in text
    assert "S<c><ii>" in text


def test_trace_resource_reads_golden_file():
    server = build_server(mock_state())
    content = _read(server, f"trace://{AUDI.as_posix()}").content
    assert "@ TEXT @" in content


def test_dbc_resource_reads_golden_file():
    server = build_server(mock_state())
    content = _read(server, f"dbc://{MQB.as_posix()}").content
    assert "BU_" in content


def test_filters_and_gateway_resources_are_json():
    state = mock_state()
    server = build_server(state)
    call(server, "filter_configure", channel=1, ranges=[[0x100, 0x1FF]])
    filters = json.loads(_read(server, "filters://current").content)
    assert filters["1"]["ranges"] == [[256, 511, False]]
    call(server, "gateway_configure", channel=2, enabled=True)
    gateway = json.loads(_read(server, "gateway://current").content)
    assert gateway["2"]["enabled"] is True


# ------------------------------------------------------------- prompts


def _prompt(server, name: str, arguments: dict | None = None):
    return asyncio.run(server.get_prompt(name, arguments))


def _prompt_text(result) -> str:
    texts = []
    for message in result.messages:
        content = message.content
        texts.append(content if isinstance(content, str)
                     else str(content))
    return "\n".join(texts)


def test_prompts_registered():
    server = build_server(mock_state())
    prompts = asyncio.run(server.list_prompts())
    names = {prompt.name for prompt in prompts}
    assert names == {"capture_session", "dbc_explore",
                     "trace_analysis", "bomber_sweep",
                     "firmware_upgrade"}


def test_capture_session_prompt_embeds_parameters():
    server = build_server(mock_state())
    result = _prompt(server, "capture_session",
                     {"duration": 2.5, "save_as": "x.trc"})
    text = _prompt_text(result)
    assert "2.5" in text
    assert "x.trc" in text
    assert result.messages[0].role == "user"


def test_bomber_prompt_embeds_range():
    server = build_server(mock_state())
    result = _prompt(server, "bomber_sweep",
                     {"id_start": 256, "id_end": 511, "channel": 2})
    text = _prompt_text(result)
    assert "100" in text          # 0x100 hex rendering of 256
    assert "channel 2" in text


def test_firmware_prompt_mentions_ubt():
    server = build_server(mock_state())
    result = _prompt(server, "firmware_upgrade")
    assert "UBT" in _prompt_text(result)
