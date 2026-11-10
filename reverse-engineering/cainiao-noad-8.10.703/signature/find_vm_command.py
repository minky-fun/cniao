"""在 VM 模块字节码中搜索命令编号；只读分析。用法: find_vm_command.py <binary> <hex32|--tuple a b c d>"""
import sys
import struct

from module_container import parse_container
from probe_native import read_binary

MODULES = (
    ('lvm_sig', 0x106682a00, 17608),
    ('lvm_minilibc', 0x106672500, 65119),
    ('lvm_unifiedsec', 0x10669a7c8, 34317),
    ('lvm_llc_core', 0x1066cb560, 77635),
    ('lvm_sds', 0x1066871e0, 26314),
)


def main():
    """搜索固定样本五个容器的连续字面量，不推断 VM 命令构造方式。"""
    binary = sys.argv[1]
    if sys.argv[2] == '--tuple':
        if len(sys.argv) != 7:
            raise ValueError('--tuple 必须提供四个十进制编号')
        values = tuple(int(value, 10) for value in sys.argv[3:7])
        needles = {f'u{width * 8}x4': struct.pack('<4' + format_code, *values)
                   for width, format_code in ((8, 'Q'), (4, 'I'), (1, 'B'))}
    else:
        needles = {'u32': struct.pack('<I', int(sys.argv[2], 16))}
    data = read_binary(binary)

    def read_mem(address, size):
        """读取本样本中与文件偏移相同的虚拟地址区段。"""
        return data[address - 0x100000000: address - 0x100000000 + size]

    for name, addr, size in MODULES:
        code, _, _ = parse_container(read_mem(addr, size), allow_empty_bindings=(name == 'lvm_minilibc'))
        hits = {}
        for label, needle in needles.items():
            offsets = []
            start = 0
            while True:
                position = code.find(needle, start)
                if position < 0:
                    break
                offsets.append(position)
                start = position + 1
            hits[label] = offsets
        print(name, 'code bytes:', len(code), 'hits at offsets:', hits if sys.argv[2] == '--tuple' else hits['u32'])


if __name__ == '__main__':
    main()
