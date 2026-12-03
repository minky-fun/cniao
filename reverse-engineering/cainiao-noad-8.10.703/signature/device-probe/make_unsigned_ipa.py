#!/usr/bin/env python3
"""Inject CNTrace into the fixed Cainiao IPA before external code signing."""

import argparse
import hashlib
import plistlib
import struct
import uuid
import zipfile
from pathlib import Path

from verify_ipa import EXPECTED_UUID, load_commands

APP_PREFIX = "Payload/Cainiao4iPhone.app/"
DYLIB_NAME = b"@rpath/CNTrace.dylib\0"
EXPECTED_SOURCE_SHA256 = "d305a955a56094e30bc693249e455fdae9fd8ba04cc2ec66e573ca02bb0e5b61"


def inject_load_command(executable: bytes) -> bytes:
    """Add one LC_LOAD_DYLIB inside verified zero padding of the main Mach-O."""
    commands = list(load_commands(executable))
    found_uuid = next(
        (str(uuid.UUID(bytes=data[8:24])) for command, data in commands if command == 0x1B),
        None,
    )
    if found_uuid != EXPECTED_UUID:
        raise ValueError(f"unexpected app UUID: {found_uuid}")
    if any(
        command == 0xC and DYLIB_NAME[:-1] in data
        for command, data in commands
    ):
        raise ValueError("CNTrace is already injected")

    first_section = len(executable)
    for command, data in commands:
        if command != 0x19:
            continue
        section_count = struct.unpack_from("<I", data, 64)[0]
        for index in range(section_count):
            section = 72 + index * 80
            if section + 80 > len(data):
                raise ValueError("invalid section table")
            offset = struct.unpack_from("<I", data, section + 48)[0]
            if offset:
                first_section = min(first_section, offset)

    count, size = struct.unpack_from("<II", executable, 16)
    command_size = (24 + len(DYLIB_NAME) + 7) & ~7
    start = 32 + size
    end = start + command_size
    if end > first_section or any(executable[start:end]):
        raise ValueError("no verified zero padding for a new load command")
    command = bytearray(command_size)
    struct.pack_into("<IIIIII", command, 0, 0xC, command_size, 24, 0, 0, 0)
    command[24 : 24 + len(DYLIB_NAME)] = DYLIB_NAME
    patched = bytearray(executable)
    patched[start:end] = command
    struct.pack_into("<II", patched, 16, count + 1, size + command_size)
    return bytes(patched)


def create_ipa(source: Path, dylib: Path, output: Path):
    """Copy the IPA with one injected dylib and an exportable Documents folder."""
    if source.resolve() == output.resolve():
        raise ValueError("output must differ from source IPA")
    if not dylib.is_file():
        raise ValueError(f"missing compiled dylib: {dylib}")
    with zipfile.ZipFile(source) as archive:
        names = set(archive.namelist())
        info_path = APP_PREFIX + "Info.plist"
        if info_path not in names:
            raise ValueError("Cainiao Info.plist is missing")
        info = plistlib.loads(archive.read(info_path))
        executable_path = APP_PREFIX + info["CFBundleExecutable"]
        probe_path = APP_PREFIX + "Frameworks/CNTrace.dylib"
        if probe_path in names:
            raise ValueError("CNTrace.dylib is already present")
        if executable_path not in names:
            raise ValueError("Cainiao executable is missing")
        executable = archive.read(executable_path)
        if hashlib.sha256(executable).hexdigest() != EXPECTED_SOURCE_SHA256:
            raise ValueError("source executable differs from the verified fixed sample")
        patched_executable = inject_load_command(executable)
        info["UIFileSharingEnabled"] = True
        updated_info = plistlib.dumps(info, fmt=plistlib.FMT_BINARY)
        output.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output, "w") as result:
            result.comment = archive.comment
            for member in archive.infolist():
                if member.filename == executable_path:
                    data = patched_executable
                elif member.filename == info_path:
                    data = updated_info
                else:
                    data = archive.read(member)
                result.writestr(member, data)
            result.write(dylib, probe_path, compress_type=zipfile.ZIP_DEFLATED)


def main():
    """Parse source, dylib, and output paths for one deterministic injection."""
    directory = Path(__file__).resolve().parent
    default_source = directory.parent.parent / "Cainiao_8.10.703_NoAd.ipa"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=default_source)
    parser.add_argument("--dylib", type=Path, default=directory / "CNTrace.dylib")
    parser.add_argument("--output", type=Path, default=directory.parents[3] / "bao/CainiaoTrace.ipa")
    args = parser.parse_args()
    try:
        create_ipa(args.source, args.dylib, args.output)
    except (KeyError, ValueError, zipfile.BadZipFile) as error:
        parser.exit(1, f"injection failed: {error}\n")
    print(args.output.resolve())


if __name__ == "__main__":
    main()
