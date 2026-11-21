"""按 dyld 的 64 位地址运算解析 Mach-O 绑定指令，不依赖格式化 fixups 输出。"""
import json
import struct
from probe_native import EXPECTED_SHA256, read_binary

BINARY = 'work/signature-analysis/Cainiao4iPhone'
TARGETS = {0x1053bc078, 0x1053bb838, 0x1062b3550, 0x1062c18a0}
UINT64_MASK = (1 << 64) - 1


def uleb(data, position, end):
    """读取最多十字节的无符号 64 位 LEB128，拒绝截断和溢出编码。"""
    result = 0
    for shift in range(0, 70, 7):
        if position >= end:
            raise ValueError('ULEB128 truncated')
        byte = data[position]
        position += 1
        if shift == 63 and byte > 1:
            raise ValueError('ULEB128 overflow')
        result |= (byte & 0x7f) << shift
        if not byte & 0x80:
            return result, position
    raise ValueError('ULEB128 overflow')


def read_bind_targets(data, targets):
    """重放普通、弱及惰性绑定流，只返回指定槽的符号和原始指令位置。"""
    if struct.unpack_from('<I', data)[0] != 0xfeedfacf:
        raise ValueError('Expected a little-endian 64-bit Mach-O')
    segments = []
    dyld = None
    position = 32
    for _ in range(struct.unpack_from('<I', data, 16)[0]):
        command, size = struct.unpack_from('<II', data, position)
        if size < 8 or position + size > len(data):
            raise ValueError('Invalid Mach-O load command')
        if command == 25:
            segments.append(struct.unpack_from('<QQ', data, position + 24))
        elif command in (0x22, 0x80000022):
            dyld = struct.unpack_from('<10I', data, position + 8)
        position += size
    if dyld is None:
        raise ValueError('Missing LC_DYLD_INFO')
    found = []
    for stream, start, length in (('bind', *dyld[2:4]), ('weak', *dyld[4:6]), ('lazy', *dyld[6:8])):
        position, end = start, start + length
        if end > len(data):
            raise ValueError('Bind stream exceeds file')
        segment, segment_offset, ordinal, flags, binding_type, addend = 0, 0, 0, 0, 1, 0
        symbol = None
        while position < end:
            instruction = position
            opcode, immediate = data[position] & 0xf0, data[position] & 15
            position += 1
            if opcode == 0:
                if stream != 'lazy':
                    break
                segment, segment_offset, ordinal, flags, binding_type, addend = 0, 0, 0, 0, 1, 0
                symbol = None
            elif opcode == 0x10:
                ordinal = immediate
            elif opcode == 0x20:
                ordinal, position = uleb(data, position, end)
            elif opcode == 0x30:
                ordinal = immediate - 16 if immediate else 0
            elif opcode == 0x40:
                terminator = data.index(0, position, end)
                symbol = data[position:terminator].decode('ascii')
                position, flags = terminator + 1, immediate
            elif opcode == 0x50:
                binding_type = immediate
            elif opcode == 0x60:
                addend = 0
                for shift in range(0, 70, 7):
                    if position >= end:
                        raise ValueError('SLEB128 truncated')
                    byte = data[position]
                    position += 1
                    if shift == 63 and byte not in (0, 0x7f):
                        raise ValueError('SLEB128 overflow')
                    addend |= (byte & 0x7f) << shift
                    if not byte & 0x80:
                        if byte & 0x40:
                            addend -= 1 << (shift + 7)
                        break
            elif opcode == 0x70:
                segment = immediate
                segment_offset, position = uleb(data, position, end)
            elif opcode == 0x80:
                delta, position = uleb(data, position, end)
                segment_offset = (segment_offset + delta) & UINT64_MASK
            elif opcode in (0x90, 0xa0, 0xb0, 0xc0):
                count, skip = 1, 0
                if opcode == 0xa0:
                    skip, position = uleb(data, position, end)
                elif opcode == 0xb0:
                    skip = immediate * 8
                elif opcode == 0xc0:
                    count, position = uleb(data, position, end)
                    skip, position = uleb(data, position, end)
                if segment >= len(segments) or symbol is None or binding_type not in (1, 2, 3):
                    raise ValueError('Invalid bind state')
                base, segment_size = segments[segment]
                width = 8 if binding_type == 1 else 4
                if count > segment_size // width:
                    raise ValueError('Bind count exceeds segment')
                for _ in range(count):
                    if segment_offset + width > segment_size:
                        raise ValueError('Bind destination exceeds segment')
                    address = (base + segment_offset) & UINT64_MASK
                    if address in targets:
                        found.append({
                            'address': hex(address), 'symbol': symbol, 'ordinal': ordinal,
                            'flags': flags, 'type': binding_type, 'addend': addend,
                            'stream': stream, 'opcode_file_offset': hex(instruction),
                            'opcode_stream_offset': hex(instruction - start),
                        })
                    segment_offset = (segment_offset + 8 + skip) & UINT64_MASK
            else:
                raise ValueError(f'Unsupported bind opcode {opcode:#x} at {instruction:#x}')
    return found


def main():
    """复核 cJSON 钩子与两处类引用，只输出公开符号和固定地址。"""
    found = read_bind_targets(read_binary(BINARY), TARGETS)
    expected = {
        '0x1053bc078': '_malloc', '0x1053bb838': '_free',
        '0x1062b3550': '_OBJC_CLASS_$_NSString',
        '0x1062c18a0': '_OBJC_CLASS_$_NSTextCheckingResult',
    }
    if len(found) != len(expected) or {item['address']: item['symbol'] for item in found} != expected:
        raise RuntimeError('原始 dyld bind 目标与固定样本不符')
    print(json.dumps({'binary_sha256': EXPECTED_SHA256, 'address_arithmetic_bits': 64,
                      'bindings': found}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
