#!/usr/bin/env python3
"""Check that an injected IPA contains and loads the matching iOS probe."""

import argparse
import plistlib
import struct
import uuid
import zipfile

EXPECTED_UUID = "b1608e9a-427d-37ad-9fc9-2697b46c1888"
LOAD_DYLIB_COMMANDS = {0xC, 0x18, 0x1F, 0x23}


def load_commands(data: bytes):
    """Yield validated load commands from a thin 64-bit little-endian Mach-O file."""
    if len(data) < 32 or struct.unpack_from("<I", data)[0] != 0xFEEDFACF:
        raise ValueError("expected a thin arm64 Mach-O file")
    if struct.unpack_from("<I", data, 4)[0] != 0x0100000C:
        raise ValueError("expected an arm64 Mach-O file")
    count, total_size = struct.unpack_from("<II", data, 16)
    if 32 + total_size > len(data):
        raise ValueError("load commands exceed file size")
    offset = 32
    for _ in range(count):
        if offset + 8 > 32 + total_size:
            raise ValueError("truncated load command")
        command, size = struct.unpack_from("<II", data, offset)
        if size < 8 or offset + size > 32 + total_size:
            raise ValueError("invalid load command size")
        yield command, data[offset : offset + size]
        offset += size


def inspect_ipa(path: str):
    """Verify the app UUID, bundled probe, load reference, and iOS platform."""
    with zipfile.ZipFile(path) as archive:
        bad_member = archive.testzip()
        if bad_member:
            raise ValueError(f"damaged ZIP member: {bad_member}")
        names = set(archive.namelist())
        if len(names) != len(archive.namelist()):
            raise ValueError("duplicate ZIP member names")
        if any(name.endswith("/CNTrace.log") for name in names):
            raise ValueError("device log must not be bundled")
        app_prefix = "Payload/Cainiao4iPhone.app/"
        info = plistlib.loads(archive.read(app_prefix + "Info.plist"))
        executable = info["CFBundleExecutable"]
        main = archive.read(app_prefix + executable)
        probe_path = app_prefix + "Frameworks/CNTrace.dylib"
        if probe_path not in names:
            raise ValueError(f"missing {probe_path}")
        probe = archive.read(probe_path)

    image_uuid = None
    loaded = 0
    for command, data in load_commands(main):
        if command == 0x1B:
            image_uuid = str(uuid.UUID(bytes=data[8:24]))
        if command in LOAD_DYLIB_COMMANDS:
            name_offset = struct.unpack_from("<I", data, 8)[0]
            if name_offset >= len(data):
                raise ValueError("invalid dylib name offset")
            name = data[name_offset:].split(b"\0", 1)[0]
            loaded += name.endswith(b"/CNTrace.dylib")
    if image_uuid != EXPECTED_UUID:
        raise ValueError(f"wrong app UUID: {image_uuid}")
    if loaded != 1:
        raise ValueError("app executable must load CNTrace.dylib exactly once")
    if b"CNTrace:9:sdk-metadata\0" not in probe:
        raise ValueError("probe is not the expected metadata collection build")
    if info.get("UIFileSharingEnabled") is not True:
        raise ValueError("file sharing must be enabled for log export")

    ios_platform = False
    for command, data in load_commands(probe):
        if command == 0x32 and len(data) >= 24:
            ios_platform |= struct.unpack_from("<I", data, 8)[0] == 2
        if command == 0x25:
            ios_platform = True
    if not ios_platform:
        raise ValueError("probe does not declare the iOS platform")

    print("ZIP: intact")
    print("App UUID: matches Cainiao 8.10.703 NoAd")
    print("Probe: bundled as Frameworks/CNTrace.dylib")
    print("Load command: present")
    print("Probe platform: iOS arm64")
    print("Probe revision: 9, SDK metadata snapshots")
    print(f"File sharing: {'enabled' if info.get('UIFileSharingEnabled') else 'disabled'}")
    print("Code signing and on-device startup: not verified by this tool")


def main():
    """Accept one IPA path and report checks without extracting private data."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ipa", help="self-signed IPA containing CNTrace.dylib")
    args = parser.parse_args()
    try:
        inspect_ipa(args.ipa)
    except (KeyError, ValueError, zipfile.BadZipFile) as error:
        parser.exit(1, f"verification failed: {error}\n")


if __name__ == "__main__":
    main()
