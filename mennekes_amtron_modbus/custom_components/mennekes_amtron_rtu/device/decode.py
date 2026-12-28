"""Register word decoding and encoding.

Byte and word order are both big endian on this device, which is pymodbus'
default, so the conversion helpers are used without a word-order override.
Keeping every conversion here means the client never looks at raw words and a
decoding bug has exactly one place to live.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from typing import TypeGuard

from pymodbus.client.mixin import ModbusClientMixin

from .register_blocks import RegisterBlock
from .registers import RegisterDataType, RegisterSpec

type RegisterValue = int | float | str | None


def valid_words(words: Sequence[int], count: int) -> bool:
    """A complete sequence of unsigned 16-bit integers, without coercion."""
    return len(words) == count and all(
        isinstance(word, int) and not isinstance(word, bool) and 0 <= word <= 0xFFFF
        for word in words
    )


def decode_register(spec: RegisterSpec, words: Sequence[int]) -> RegisterValue:
    """Decode the words of one register range into a Python value.

    Returns ``None`` for a short read, invalid text and a float the device
    reports as NaN or infinity, so invalid values do not break the whole poll.
    """

    if len(words) < spec.count:
        return None
    if spec.datatype is RegisterDataType.UINT16:
        return int(words[0])
    if spec.datatype is RegisterDataType.UINT32:
        return (words[0] << 16) | words[1]
    if spec.datatype is RegisterDataType.STRING:
        # The register strings are NUL terminated. Unused bytes after the
        # terminator are not text and need not contain valid UTF-8.
        encoded = b"".join(word.to_bytes(2, "big") for word in words[:spec.count]).split(b"\x00", 1)[0]
        try:
            text = encoded.decode("utf-8").strip()
        except UnicodeDecodeError:
            return None
        return "".join(char for char in text if char.isprintable()) or None
    value = ModbusClientMixin.convert_from_registers(
        list(words[:spec.count]), ModbusClientMixin.DATATYPE.FLOAT32
    )
    return value if isinstance(value, float) and math.isfinite(value) else None


def decode_block(
    block: RegisterBlock, words: Sequence[int]
) -> dict[str, RegisterValue]:
    """Decode one block read into a register-key to value mapping."""

    decoded: dict[str, RegisterValue] = {}
    for spec in block.specs:
        offset = spec.address - block.address
        decoded[spec.key] = decode_register(spec, words[offset : offset + spec.count])
    return decoded


def encode_register(spec: RegisterSpec, value: float) -> list[int]:
    """Encode a value into the words of one register range."""

    if spec.datatype is RegisterDataType.FLOAT32:
        return [
            int(word)
            for word in ModbusClientMixin.convert_to_registers(
                float(value), ModbusClientMixin.DATATYPE.FLOAT32
            )
        ]
    if spec.datatype is RegisterDataType.UINT16:
        word = int(value)
        if not 0 <= word <= 0xFFFF:
            raise ValueError(f"{spec.key} value {value} does not fit a uint16 register")
        return [word]
    raise ValueError(f"{spec.key} is not writable as {spec.datatype}")


def enum_option(spec: RegisterSpec, value: RegisterValue) -> str | None:
    """Return the state option a register value maps to, if any."""

    if spec.enum_map is None or not isinstance(value, int):
        return None
    return spec.enum_map.get(value)


HEX32 = re.compile(r"[0-9a-f]{32}")


def is_hex32(value: object) -> TypeGuard[str]:
    """A 128-bit token, revision or id as lower-case hex."""
    return isinstance(value, str) and HEX32.fullmatch(value) is not None


def as_number(value: object) -> float | None:
    """A numeric register value; a bool or text is not one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def as_integer(value: object) -> int | None:
    """A count or code; a bool is not one."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None
