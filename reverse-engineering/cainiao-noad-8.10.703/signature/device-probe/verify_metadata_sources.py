#!/usr/bin/env python3
"""Verify fixed native metadata sources using public guest pointers and the matching binary."""
import argparse
import json
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from probe_native import ARGUMENT_REGISTERS, NativeProbe, read_binary
from unicorn.arm64_const import UC_ARM64_REG_X19, UC_ARM64_REG_X23, UC_ARM64_REG_X25


def verify(sample):
    """Execute key decryption, descriptor assembly and getters without running SDK callbacks on a device."""
    probe = NativeProbe(read_binary(sample))
    probe.run(0x102abb7a4, stop=0x102abb7cc)
    assert bytes(probe.cpu.mem_read(0x1068f85b6, 27)) == b'CFBundleShortVersionString\0'
    for slot, expected in ((0x10623d138, b'infoDictionary'), (0x1062573a8, b'objectForKey:'),
                           (0x10621e4b0, b'currentDevice'), (0x1062a24f8, b'systemVersion')):
        pointer = struct.unpack('<Q', probe.cpu.mem_read(slot, 8))[0]
        assert bytes(probe.cpu.mem_read(pointer, len(expected) + 1)) == expected + b'\0'
    short_version, os_version = probe.heap + 0x1000, probe.heap + 0x1100
    public_object = probe.heap + 0x1200
    probe.run(0x102abbaa8, stop=0x102abbab8)
    assert probe.cpu.reg_read(ARGUMENT_REGISTERS[2]) == 0x10574ec38
    probe.run(0x102abbac4, (public_object,), stop=0x102abbac8)
    probe.run(0x102abbcdc, stop=0x102abbce4)
    assert probe.cpu.reg_read(ARGUMENT_REGISTERS[0]) == public_object
    probe.run(0x102abbb8c, stop=0x102abbb94)
    utf8_selector = struct.unpack('<Q', probe.cpu.mem_read(0x106210420, 8))[0]
    assert bytes(probe.cpu.mem_read(utf8_selector, len(b'cStringUsingEncoding:\0'))) == b'cStringUsingEncoding:\0'
    probe.run(0x102abbd3c, (public_object,), stop=0x102abbd44)
    assert probe.cpu.reg_read(ARGUMENT_REGISTERS[1]) == utf8_selector
    assert probe.cpu.reg_read(ARGUMENT_REGISTERS[2]) == 4
    probe.run(0x102abbd48, (short_version,), stop=0x102abbd4c)
    assert probe.cpu.reg_read(UC_ARM64_REG_X25) == short_version
    probe.run(0x102abbaf4, (public_object,), stop=0x102abbb00)
    system_selector = struct.unpack('<Q', probe.cpu.mem_read(0x1062a24f8, 8))[0]
    assert probe.cpu.reg_read(ARGUMENT_REGISTERS[0]) == public_object
    assert probe.cpu.reg_read(ARGUMENT_REGISTERS[1]) == system_selector
    probe.run(0x102abbb0c, (public_object,), stop=0x102abbb10)
    probe.run(0x102abbd50, stop=0x102abbd54)
    assert probe.cpu.reg_read(ARGUMENT_REGISTERS[0]) == public_object
    probe.run(0x102abbb8c, stop=0x102abbb94)
    probe.run(0x102abbd58, (public_object,), stop=0x102abbd60)
    assert probe.cpu.reg_read(ARGUMENT_REGISTERS[1]) == utf8_selector
    probe.run(0x102abbd64, (os_version,), stop=0x102abbd68)
    assert probe.cpu.reg_read(UC_ARM64_REG_X23) == os_version
    probe.run(0x102abbe18, stop=0x102abbe20)
    probe.run(0x102abbe28, (5,), stop=0x102abbe34)
    probe.run(0x102abbe34, stop=0x102abbe40)
    probe.run(0x102abbe48, (4,), stop=0x102abbe54)
    probe.run(0x102abbe54, stop=0x102abbe9c)
    config = probe.stack + 0xff068
    for offset, pointer, length in ((0x48, short_version, 6), (0x50, os_version, 5)):
        descriptor = struct.unpack('<Q', probe.cpu.mem_read(config + offset, 8))[0]
        assert struct.unpack('<QI', probe.cpu.mem_read(descriptor, 12)) == (pointer, length)
    context, field = probe.heap + 0x2000, probe.heap + 0x3000
    for getter, offset in ((0x102a715f4, 0xa8), (0x102a71610, 0xb8), (0x102a7162c, 0xc8)):
        probe.cpu.mem_write(context + offset, struct.pack('<Q', field))
        probe.run(getter, (context,), stop=0x102af1608)
        assert probe.cpu.reg_read(ARGUMENT_REGISTERS[0]) == field
        assert probe.cpu.reg_read(ARGUMENT_REGISTERS[1]) == 1
    probe.cpu.reg_write(UC_ARM64_REG_X19, context)
    probe.run(0x102a7135c, stop=0x102a71374)
    assert struct.unpack('<Q', probe.cpu.mem_read(context + 0xb0, 8))[0] == 0x102a715f4
    assert struct.unpack('<Q', probe.cpu.mem_read(context + 0xc0, 8))[0] == 0x102a71610
    probe.run(0x102a712cc, (field,), stop=0x102a712d8)
    assert struct.unpack('<Q', probe.cpu.mem_read(context + 0xd0, 8))[0] == 0x102a7162c
    return {'fixed_binary_verified': True, 'native_key_decrypted_and_matched': True,
            'config_0x48_source': 'mainBundle.infoDictionary.CFBundleShortVersionString UTF-8 descriptor',
            'config_0x50_source': 'UIDevice.currentDevice.systemVersion UTF-8 descriptor',
            'getter_fields': {'0xb0': '0xa8', '0xc0': '0xb8', '0xd0': '0xc8'},
            'sdk_callback_functions_executed_on_device': False, 'private_values_exported': False}


def main():
    """Print only native data-flow conclusions and public source names."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    print(json.dumps(verify(parser.parse_args().sample), indent=2))


if __name__ == '__main__':
    main()
