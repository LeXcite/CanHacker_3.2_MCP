"""DBC + CRC template MCP tool tests (test_server split, cycle L)."""
from canhacker.server import build_server
from tests.helpers import AUDI, MQB, call, mock_state

# -------------------------------------------------- crc templates (P5.5)


def test_dbc_crc_template_trailing_mode():
    server = build_server(mock_state())
    body = bytes(range(8))
    from canhacker.crc import sae_j1850_crc8
    good = body.hex().upper() + f"{sae_j1850_crc8(body):02X}"
    envelope = call(server, "dbc_crc_template", data_hex=good,
                    template="tank500")
    assert envelope["ok"] is True
    assert envelope["match"] is True
    assert envelope["mode"] == "trailing"
    broken = body.hex().upper() + \
        f"{(sae_j1850_crc8(body) ^ 0xFF):02X}"
    envelope2 = call(server, "dbc_crc_template", data_hex=broken,
                     template="haval_f7")
    assert envelope2["match"] is False


def test_dbc_crc_template_counter_mode():
    server = build_server(mock_state())
    from canhacker.crc import sae_j1850_crc8
    body = bytes(range(45))               # counter at 44 included
    data = body + bytes([sae_j1850_crc8(body)])
    envelope = call(server, "dbc_crc_template",
                    data_hex=data.hex().upper())
    assert envelope["ok"] is True
    assert envelope["mode"] == "counter"
    assert envelope["match"] is True


def test_dbc_crc_template_rejects_unknown_template():
    server = build_server(mock_state())
    envelope = call(server, "dbc_crc_template", data_hex="0102",
                    template="magic")
    assert envelope["ok"] is False
    assert "template" in envelope["error"]

# -------------------------------------------------------------------- dbc

def test_dbc_load_list_message_decode():
    server = build_server(mock_state())
    loaded = call(server, "dbc_load", path=str(MQB))
    assert loaded["ok"] is True
    assert loaded["messages"] == 108
    assert loaded["strict"] is True

    listing = call(server, "dbc_list", path=str(MQB), limit=5)
    assert listing["ok"] is True
    assert len(listing["messages"]) == 5

    message = call(server, "dbc_message", path=str(MQB), frame_id=0x40)
    assert message["ok"] is True
    assert message["message"]["name"] == "Airbag_01"
    signal_names = [s["name"] for s in message["message"]["signals"]]
    assert "Airbag_01_CRC" in signal_names

    decoded = call(server, "dbc_decode", path=str(MQB), frame_id=0x40,
                   data_hex="00" * 8)
    assert decoded["ok"] is True
    assert decoded["decoded"]["Airbag_01_CRC"] == 0


def test_dbc_decode_rows():
    server = build_server(mock_state())
    call(server, "dbc_load", path=str(MQB))
    envelope = call(server, "dbc_decode_rows", path=str(AUDI),
                    dbc_path=str(MQB), limit=5)
    assert envelope["ok"] is True
    assert envelope["count"] == 5
    assert any(row["decoded"] is not None for row in envelope["rows"])


def test_dbc_missing_file_error_envelope():
    server = build_server(mock_state())
    envelope = call(server, "dbc_load", path="no_such_file.dbc")
    assert envelope["ok"] is False
    assert envelope["error_type"] == "DbcError"