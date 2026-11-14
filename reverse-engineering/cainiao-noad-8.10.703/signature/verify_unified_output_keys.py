#!/usr/bin/env python3
"""Verify Unified input fields, output keys, and fixed output slots in the IPA."""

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
    (0x1068FC6FA, 0x104826C7D, 0x104826C87, 10, 3, 165, "xor_add", "requestId"),
    (0x1068FC705, 0x104826C8A, 0x104826C90, 6, 3, 249, "subtract_xor", "bizId"),
    (0x1068FC70C, 0x104825D50, 0x104825980, 8, 4, 231, "xor_add", "miniWua"),
    (0x1068FC715, 0x104825D58, 0x104826C93, 8, 2, 83, "xor_subtract", "signKey"),
    (0x1068FC71E, 0x104826C95, 0x104826CA1, 12, 3, 105, "xor_subtract", "extendParas"),
    (0x1068FC72B, 0x104827F30, 0x104825984, 4, 4, 85, "xor_add", "env"),
    (0x1068FC730, 0x104827F34, 0x104825988, 4, 4, 245, "xor_subtract", "api"),
    (0x1068FC735, 0x104826CA4, 0x10482598C, 7, 4, 131, "xor_add", "useWua"),
    (0x1068FC73D, 0x104826CAB, 0x104826CB0, 5, 3, 65, "xor_add", "data"),
    (0x1068FC743, 0x104826CB3, 0x104826CBA, 7, 3, 47, "subtract_xor", "appkey"),
    (0x1068FC7A7, 0x104826D1E, 0x104825994, 5, 4, 151, "xor_subtract", "flag"),
    (0x1068FC7AD, 0x104826D23, 0x104825998, 9, 4, 121, "subtract_xor", "authCode"),
    (0x1068FC694, 0x104826C20, 0x104825990, 3, 4, 17, "xor_add", "%s"),
    (0x1068FC6B3, 0x104826C3D, 0x104826C43, 6, 2, 221, "subtract_xor", "%@=%@"),
    (0x1068FC6BA, 0x104826C45, 0x1048259B0, 9, 4, 129, "xor_add", "NSString"),
    (0x1068FC6C4, 0x104826C4E, 0x104826C50, 2, 3, 113, "subtract_xor", "&"),
    (0x1068FC6C7, 0x104826C53, 0x104826C56, 3, 3, 109, "xor_subtract", "%@"),
    (0x1068FD002, 0x104827489, 0x10482749A, 17, 3, 125, "subtract_xor", "0123456789ABCDEF"),
    (0x1068FD014, 0x10482749D, 0x104825994, 2, 4, 151, "xor_subtract", "%"),
    (0x1068FD017, 0x10482749F, 0x104825998, 5, 4, 121, "subtract_xor", ".-*_"),
)

# The Unified wrapper looks up these CFString keys from the input dictionary.
REQUEST_KEY_REFS = (
    (0x10574FAF8, "appkey"), (0x10574FB18, "data"),
    (0x10574FB38, "useWua"), (0x10574FB58, "api"),
    (0x10574FB78, "env"), (0x10574FB98, "extendParas"),
    (0x10574FBB8, "signKey"), (0x10574FBD8, "miniWua"),
    (0x10574FBF8, "bizId"), (0x10574FC18, "flag"),
    (0x10574FC38, "authCode"), (0x10574FC58, "requestId"),
)

# The final four fields are placed in NSDictionary from these post-dispatch stack slots.
OUTPUT_SLOTS = (
    ("x-mini-wua", 0x10574FCB8, 0x102B5A350, 0x9132E063, 0x102B5A360, 0xF9401FE2, "sp+0x38"),
    ("x-umt", 0x10574FCD8, 0x102B5A36C, 0x91336063, 0x102B5A378, 0xF9401BE2, "sp+0x30"),
    ("x-sgext", 0x10574FCF8, 0x102B5A384, 0x9133E063, 0x102B5A390, 0xF94013E2, "sp+0x20"),
    ("x-sign", 0x10574FD18, 0x102B5A39C, 0x91346063, 0x102B5A3A8, 0xF9400FF6, "sp+0x18"),
)

# TBSDKSecurity factorSign:input:extendParas:isUseWua:api: builds these dictionary pairs.
INPUT_FIELDS = (
    ("appkey", 0x1055EB7D8, 0x102813A30, 0xA90053E9, "x2"),
    ("data", 0x1055D8A98, 0x102813A2C, 0xA90163E8, "x3"),
    ("env", 0x105630518, 0x102813A18, 0xA9025BE8, "envMapToSecurityGuardEnv"),
    ("api", 0x1055F9E98, 0x102813A0C, 0xA90357E9, "x6"),
    ("extendParas", 0x10572DCD8, 0x102813A08, 0xA90467E8, "x4"),
    ("useWua", 0x10572DCF8, 0x1028139F4, 0xA9057FE8, "x5 as NSNumber"),
)

# The wrapper request begins at sp+0xd0; these stores are offsets into its 216-byte ABI.
RAW_LAYOUT = (
    ("appkey pointer", 0x00, 0x102B59E50, 0xF9006BE0),
    ("appkey length", 0x08, 0x102B59E60, 0xB900DBE0),
    ("data pointer", 0x18, 0x102B59E68, 0xF90077F9),
    ("data length", 0x20, 0x102B59E7C, 0xB900F3E0),
    ("useWua number", 0x30, 0x102B59E98, 0xF90083E8),
    ("env number", 0x38, 0x102B59E9C, 0xB9010BFA),
    ("api pointer", 0x40, 0x102B59EB8, 0xF9008BE0),
    ("api length", 0x48, 0x102B59EC8, 0xB9011BE0),
    ("assembled extend pointer", 0x58, 0x102B59EE4, 0xF90097E0),
    ("assembled extend length", 0x60, 0x102B59EF4, 0xB90133E0),
    ("authCode pointer", 0x70, 0x102B59F10, 0xF900A3E0),
    ("authCode length", 0x78, 0x102B59F20, 0xB9014BE0),
    ("signKey pointer", 0x88, 0x102B59F64, 0xF900AFE0),
    ("signKey length", 0x90, 0x102B59F74, 0xB90163E0),
    ("miniWua pointer", 0xA0, 0x102B59FC0, 0xF900BBE0),
    ("miniWua length", 0xA8, 0x102B59FD0, 0xB9017BE0),
    ("requestId pointer", 0xB8, 0x102B5A018, 0xF900C7E0),
    ("requestId length", 0xC0, 0x102B5A028, 0xB90193E0),
    ("bizId number", 0xD0, 0x102B59F28, 0xB901A3E8),
    ("flag number", 0xD4, 0x102B59F30, 0xB901A7E8),
)

EXTEND_SELECTORS = (
    (0x10620A998, "assembleExtendParam:"),
    (0x106207778, "allKeys"),
    (0x1062297B0, "enumerateObjectsUsingBlock:"),
    (0x106257480, "objectForKeyedSubscript:"),
    (0x106209768, "appendFormat:"),
    (0x1062AC0E8, "urlEncodeString:"),
    (0x106245F40, "isKindOfClass:"),
    (0x106244FA8, "isEqual:"),
    (0x106210420, "cStringUsingEncoding:"),
)

EXTEND_METHODS = {
    "assembleExtendParam:": 0x102B5A694,
    "urlEncodeString:": 0x102B5A83C,
}

MTOP_EXTEND_STRINGS = (
    (0x105631598, "pageId"),
    (0x10572A5B8, "x-page-url"),
    (0x1055D88F8, ""),
)

MTOP_EXTEND_INSTRUCTIONS = (
    (0x10281F768, 0x9A800268),  # Missing x-page-url selects the empty CFString.
    (0x10281F780, 0xD101A3A2),  # One value pointer.
    (0x10281F784, 0xD101C3A3),  # One key pointer.
    (0x10281F788, 0x52800024),  # Dictionary count is one.
    (0x10281F818, 0xAA1903E4),  # The dictionary is factorSign argument x4.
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
    """Check Unified input/output slots and extension encoder metadata."""
    with zipfile.ZipFile(ipa_path) as archive:
        data = archive.read("Payload/Cainiao4iPhone.app/Cainiao4iPhone")
    if hashlib.sha256(data).hexdigest() != EXPECTED_SHA256:
        raise ValueError("unexpected Cainiao executable digest")
    read = image_reader(data)
    for name, cfstring, instruction, opcode, source in INPUT_FIELDS:
        pointer, length = struct.unpack("<QQ", read(cfstring + 16, 16))
        if read(pointer, length) != name.encode() or length != len(name):
            raise ValueError(f"input field mismatch for {name}")
        if struct.unpack("<I", read(instruction, 4))[0] != opcode:
            raise ValueError(f"input dictionary instruction mismatch for {name}")
        print(f"input {name} <- {source}")
    decoded = {}
    for destination, source, mask, length, key_length, constant, mode, expected in KEYS:
        encoded = read(source, length)
        key = read(mask, key_length)
        if mode == "subtract_xor":
            value = bytes((((byte - constant) & 255) ^ key[index % key_length])
                          for index, byte in enumerate(encoded))
        elif mode == "xor_subtract":
            value = bytes((((byte ^ constant) - key[index % key_length]) & 255)
                          for index, byte in enumerate(encoded))
        else:
            value = bytes((((byte ^ key[index % key_length]) + constant) & 255)
                          for index, byte in enumerate(encoded))
        if value != expected.encode() + b"\0":
            raise ValueError(f"key decode mismatch at {destination:#x}")
        decoded[destination] = expected
        print(f"{destination:#x} {expected}")

    for cfstring, name in REQUEST_KEY_REFS:
        runtime_string, length = struct.unpack("<QQ", read(cfstring + 16, 16))
        if decoded.get(runtime_string) != name or length != len(name):
            raise ValueError(f"request key mismatch for {name}")
        print(f"request key {name}")

    for name, offset, instruction, opcode in RAW_LAYOUT:
        if offset >= 216 or struct.unpack("<I", read(instruction, 4))[0] != opcode:
            raise ValueError(f"raw ABI store mismatch for {name}")
        print(f"request +{offset:#x} <- {name}")

    for slot, expected in EXTEND_SELECTORS:
        pointer = struct.unpack("<Q", read(slot, 8))[0]
        if read(pointer, len(expected) + 1) != expected.encode() + b"\0":
            raise ValueError(f"extension selector mismatch for {expected}")
        print(f"extension selector {expected}")

    unified_class = 0x10643E938
    class_ro = struct.unpack("<Q", read(unified_class + 32, 8))[0] & ~7
    methods = struct.unpack("<Q", read(class_ro + 32, 8))[0]
    entry_size, count = struct.unpack("<II", read(methods, 8))
    if entry_size != 24 or count != 5:
        raise ValueError("Unified method table shape changed")
    found = {}
    for index in range(count):
        name_pointer, _, implementation = struct.unpack("<QQQ", read(methods + 8 + index * 24, 24))
        for expected in EXTEND_METHODS:
            if read(name_pointer, len(expected) + 1) == expected.encode() + b"\0":
                found[expected] = implementation
    if found != EXTEND_METHODS:
        raise ValueError("extension method table mismatch")
    for name, implementation in found.items():
        print(f"extension method {name} {implementation:#x}")

    for cfstring, expected in MTOP_EXTEND_STRINGS:
        pointer, length = struct.unpack("<QQ", read(cfstring + 16, 16))
        if length != len(expected) or read(pointer, length) != expected.encode():
            raise ValueError(f"MTOP extension string mismatch for {expected}")
        print(f"MTOP extension string {expected!r}")
    for instruction, opcode in MTOP_EXTEND_INSTRUCTIONS:
        if struct.unpack("<I", read(instruction, 4))[0] != opcode:
            raise ValueError(f"MTOP extension instruction mismatch at {instruction:#x}")
    print("MTOP extension dictionary has one pageId item")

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
