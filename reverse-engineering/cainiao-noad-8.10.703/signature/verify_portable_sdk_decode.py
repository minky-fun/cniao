"""用公开合成缓冲区对照 SDK 复制异或函数的 ARM64 与 TypeScript 行为。"""
import argparse
import json
import struct

from probe_native import read_binary
from verify_portable_buffer import BufferOracle, BufferWorker, ENTRIES


ENTRY = 0x102ae815c
METHODS = ('append', 'byte', 'grow', 'get', 'find', 'clear', 'cstring', 'clone', 'set', 'appendBuffer')


def verify(sample, compiled_buffer, compiled_sdk, node='node'):
    """比较原生与 TS 的返回指针、堆分配和每个堆字节，不输出解码内容。"""
    data = read_binary(sample)
    native, portable = BufferOracle(data), BufferOracle(data)
    worker = BufferWorker(compiled_buffer, node, sdk=compiled_sdk)
    count = 0
    try:
        for length, capacity, key, absent_data in (
            (0, 8, 60, False), (9, 8, 60, False), (4, 8, 60, True),
            *[(size, size + 3, byte, False) for size in (1, 4, 17, 129) for byte in (0, 1, 60, 255)],
        ):
            pointers = []
            for probe in (native, portable):
                probe.next_address = 0x210000000
                probe.allocations.clear()
                probe.frees.clear()
                probe.attempts = 0
                probe.fail_at = None
                probe.cpu.mem_write(0x1068f9dc8, bytes((1, key)))
                header, source = probe.allocate(104), probe.allocate(capacity)
                table = [ENTRIES[name] for name in METHODS] + [0x102abf47c]
                probe.cpu.mem_write(header, struct.pack('<QII11Q', 0 if absent_data else source,
                                                       length, capacity, *table))
                probe.cpu.mem_write(source, bytes((index * 29 + 13) & 255 for index in range(capacity)))
                pointers.append(header)
            expected = native.run(ENTRY, (pointers[0],))
            actual = worker.calculate(portable, ENTRY, (pointers[1], key))
            if (expected != actual or native.allocations != portable.allocations or native.frees != portable.frees):
                raise RuntimeError('SDK 缓冲区复制的返回或堆操作不符')
            for pointer, size in native.allocations.items():
                if bytes(native.cpu.mem_read(pointer, size)) != bytes(portable.cpu.mem_read(pointer, size)):
                    raise RuntimeError('SDK 缓冲区复制的堆字节不符')
            count += 1
        expected = native.run(ENTRY, (0,))
        actual = worker.calculate(portable, ENTRY, (0, 60))
        if expected != actual:
            raise RuntimeError('SDK 空缓冲区返回值不符')
        count += 1
    finally:
        worker.close()
    return {'native_portable_vectors': count, 'heap_and_return_match': True,
            'runtime_cached_byte_supplied': True, 'signer_available': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    parser.add_argument('compiled_buffer')
    parser.add_argument('compiled_sdk')
    parser.add_argument('--node', default='node')
    args = parser.parse_args()
    print(json.dumps(verify(args.sample, args.compiled_buffer, args.compiled_sdk, args.node),
                     ensure_ascii=False, indent=2))
