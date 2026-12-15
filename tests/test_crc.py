"""CRC template tests (P5.5): reference vector + 44/45 pair check."""
from __future__ import annotations

import pytest

from canhacker.crc import (
    counter_crc_check,
    sae_j1850_crc8,
    template_crc,
)


def test_sae_j1850_reference_vector():
    # CRC-8/SAE-J1850 (poly 0x1D, init 0xFF, xor-out 0xFF):
    # check value 0x4B for "123456789" (RevEng catalogue).
    assert sae_j1850_crc8(b"123456789") == 0x4B


def test_sae_j1850_empty_and_single():
    assert sae_j1850_crc8(b"") == 0x00       # init FF then xor-out FF
    assert sae_j1850_crc8(b"\x00") == 0x3B   # 0xC4 intermediate ^ 0xFF


def test_templates_tank500_haval_are_sae_family():
    data = bytes(range(8))
    assert template_crc("tank500", data) == template_crc("sae_j1850", data)
    assert template_crc("haval_f7", data) == template_crc("sae_j1850", data)
    with pytest.raises(ValueError):
        template_crc("magic", data)


def test_counter_crc_pair_ok():
    body = bytes(range(45))                  # 45 bytes: 0..44
    crc = sae_j1850_crc8(body)
    data = body + bytes([crc])               # byte 45 = CRC
    ok, expected, actual = counter_crc_check(data)
    assert ok and expected == actual == crc


def test_counter_crc_pair_broken_byte():
    body = bytearray(range(45))
    body[10] ^= 0xFF                         # corrupt a payload byte
    data = bytes(body) + bytes([sae_j1850_crc8(bytes(body))])
    # CRC covers the corrupted body, so the pair still matches only
    # if the stored CRC was computed over the SAME body:
    ok, _, _ = counter_crc_check(data)
    assert ok                           # self-consistent pair
    wrong = bytes(body) + bytes([sae_j1850_crc8(bytes(body)) ^ 0x01])
    ok2, expected, actual = counter_crc_check(wrong)
    assert not ok2 and actual == expected ^ 0x01


def test_counter_crc_custom_indices():
    body = b"\x01\x02\x03"
    data = body + bytes([sae_j1850_crc8(body)])
    ok, expected, actual = counter_crc_check(
        data, counter_index=2, crc_index=3)
    assert ok and actual == expected


def test_counter_crc_rejects_bad_indices():
    with pytest.raises(ValueError):
        counter_crc_check(b"\x00" * 10, counter_index=9, crc_index=10)
    with pytest.raises(ValueError):
        counter_crc_check(b"\x00" * 10, counter_index=9, crc_index=8)