"""CRC templates (P5.5): Tank 500 / Haval F7 / byte 44-45 counters.

CarBUSAnalyzer changelog evidence:
- 0.6.x: "расчёт CRC8 SAE J1850 для CAN сообщений" -- the canonical
  CRC-8/SAE-J1850 (poly 0x1D, init 0xFF, final XOR 0xFF; check value
  0x4B for "123456789", RevEng catalogue).
- 0.10.14: "Для данных в шине CANFD добавлен расчёт CRC в бомбере
  для Tank 500."
- 0.10.15: "Расширен алгоритм расчёта CRC для Tank 500 и Haval F7
  для id x137. Для включения счётчика в байтах 44/45, нужно просто
  поставить галку для соответствующих байтов."
- 0.10.16: counter-in-44/45 formulation fix.

Tank 500 and Haval F7 share the SAE J1850 CRC-8 family in CBA; the
byte 44/45 template checks a counter/CRC pair inside long (CAN-FD)
payloads: ``data[crc_index]`` must equal the CRC over
``data[0:crc_index]`` (the counter byte included).
"""
from __future__ import annotations

#: CRC-8/SAE-J1850 polynomial: x^8 + x^4 + x^3 + x^2 + 1.
_SAE_J1850_POLY = 0x1D

#: Templates accepted by the tool (Tank 500 / Haval F7 are aliases of
#: the SAE J1850 family in CBA -- changelog 0.10.15). The J1850
#: profile is poly 0x1D / init 0xFF / final XOR 0xFF (check 0x4B for
#: "123456789", RevEng catalogue).
TEMPLATES = ("sae_j1850", "tank500", "haval_f7")

#: Default counter/CRC byte positions (changelog 0.10.15/16).
DEFAULT_COUNTER_INDEX = 44
DEFAULT_CRC_INDEX = 45


def sae_j1850_crc8(data: bytes) -> int:
    """CRC-8/SAE-J1850: poly 0x1D, init 0xFF, final XOR 0xFF."""
    crc = 0xFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ _SAE_J1850_POLY) & 0xFF \
                if crc & 0x80 else (crc << 1) & 0xFF
    return crc ^ 0xFF


def template_crc(template: str, data: bytes) -> int:
    """Checksum byte for a named template over ``data``."""
    if template not in TEMPLATES:
        raise ValueError(
            f"template must be one of {TEMPLATES}, got {template}")
    return sae_j1850_crc8(data)


def counter_crc_check(data: bytes, *,
                      counter_index: int = DEFAULT_COUNTER_INDEX,
                      crc_index: int = DEFAULT_CRC_INDEX,
                      ) -> tuple[bool, int, int]:
    """Byte 44/45 template: CRC over data[:crc_index] vs data[crc_index].

    Returns ``(ok, expected, actual)``. The counter byte (at
    ``counter_index``) is part of the CRC input, matching CBA's
    "counter + checksum in 44/45" pattern.
    """
    if not 0 <= counter_index < crc_index < len(data):
        raise ValueError(
            f"need 0 <= counter_index({counter_index}) < "
            f"crc_index({crc_index}) < len(data)({len(data)})")
    expected = sae_j1850_crc8(data[:crc_index])
    actual = data[crc_index]
    return expected == actual, expected, actual