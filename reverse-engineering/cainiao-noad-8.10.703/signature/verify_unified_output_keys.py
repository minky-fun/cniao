#!/usr/bin/env python3
"""Verify Unified output key decoding and four fixed output slots in the IPA."""

import hashlib
import struct
import sys
import zipfile

EXPECTED_SHA256 = "d305a955a56094e30bc693249e455fdae9fd8ba04cc2ec66e573ca02bb0e5b61"

# Key metadata: decoded destination, encoded source, mask, length, key length, constant, mode, name.
KEYS = (
    (0x1068FC6F5, 0x104827F2C, 0x104826C7A, 4, 3, 137, "subtract_xor", "wua"),
    (0x1068FC6EF, 0x104826C73, 0x104826C78, 5, 2, 55, "xor_subtract", "x-us"),
    (0x1068FC6E3, 0x104826C68, 0x1048259A0, 11, 4, 3, "subtract_xor", "x-mini-wua"),
    (0x1068FC6DC, 0x104826C62, 0x1048259A8, 6, 4, 95, "xor_subtract", "x-umt"),
    (0x1068FC6D3, 0x104825D48, 0x1048259A4, 8, 4, 123, "subtract_xor", "x-sgext"),
    (0x1068FC6CB, 0x104826C59, 0x104826C60, 7, 2, 95, "subtract_xor", "x-sign"),
)

# The final four fields are placed in NSDictionary from these post-dispatch stack slots.
OUTPUT_SLOTS = (
    ("x-mini-wua", 0x10574FCB8, 0x102B5A350, 0x9132E063, 0x102B5A360, 0xF9401FE2, "sp+0x38"),
    ("x-umt", 0x10574FCD8, 0x102B5A36C, 0x91336063, 0x102B5A378, 0xF9401BE2, "sp+0x30"),
    ("x-sgext", 0x10574FCF8, 0x102B5A384, 0x9133E063, 0x102B5A390, 0xF94013E2, "sp+0x20"),
    ("x-sign", 0x10574FD18, 0x102B5A39C, 0x91346063, 0x102B5A3A8, 0xF9400FF6, "sp+0x18"),
)


def image_reader(data: bytes):
    """Return a bounded VM-address reader for the fixed thin Mach-O executable."""
    if struct.unpack_from("<I", data)[0] != 0xFEEDFACF:
        raise ValueError("expected a thin arm64 Mach-O")
    count = struct.unpack_from("<I", data, 16)[0]
    offset = 32
    segments = []
    for _ in range(count):
        command, size = struct.unpack_from("<II", data, offset)
        if command == 0x19:
            vmaddr, _, fileoff, filesize = struct.unpack_from("<QQQQ", data, offset + 24)
            segments.append((vmaddr, filesize, fileoff))
        offset += size

    # Read bytes only when the entire range lies in a file-backed segment.
    def read(address: int, size: int) -> bytes:
        """Map one unslid VM range to its bytes in the executable."""
        for vmaddr, filesize, fileoff in segments:
            if vmaddr <= address and address + size <= vmaddr + filesize:
                start = fileoff + address - vmaddr
                return data[start : start + size]
        raise ValueError(f"unmapped VM range: {address:#x}+{size}")

    return read


def verify(ipa_path: str):
    """Decode six public field names and verify the fixed four-field writeback."""
    with zipfile.ZipFile(ipa_path) as archive:
        data = archive.read("Payload/Cainiao4iPhone.app/Cainiao4iPhone")
    if hashlib.sha256(data).hexdigest() != EXPECTED_SHA256:
        raise ValueError("unexpected Cainiao executable digest")
    read = image_reader(data)
    decoded = {}
    for destination, source, mask, length, key_length, constant, mode, expected in KEYS:
        encoded = read(source, length)
        key = read(mask, key_length)
        if mode == "subtract_xor":
            value = bytes((((byte - constant) & 255) ^ key[index % key_length])
                          for index, byte in enumerate(encoded))
        else:
            value = bytes((((byte ^ constant) - key[index % key_length]) & 255)
                          for index, byte in enumerate(encoded))
        if value != expected.encode() + b"\0":
            raise ValueError(f"key decode mismatch at {destination:#x}")
        decoded[destination] = expected
        print(f"{destination:#x} {expected}")

    for name, cfstring, key_instruction, key_opcode, value_instruction, value_opcode, slot in OUTPUT_SLOTS:
        runtime_string, length = struct.unpack("<QQ", read(cfstring + 16, 16))
        if decoded.get(runtime_string) != name or length != len(name):
            raise ValueError(f"CFString key mismatch for {name}")
        if struct.unpack("<I", read(key_instruction, 4))[0] != key_opcode:
            raise ValueError(f"key writeback instruction mismatch for {name}")
        if struct.unpack("<I", read(value_instruction, 4))[0] != value_opcode:
            raise ValueError(f"value writeback instruction mismatch for {name}")
        print(f"{name} <- {slot}")


def main():
    """Run the fixed-sample verification with one IPA path argument."""
    if len(sys.argv) != 2:
        raise SystemExit(f"usage: {sys.argv[0]} Cainiao_8.10.703_NoAd.ipa")
    verify(sys.argv[1])


if __name__ == "__main__":
    main()
