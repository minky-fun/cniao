"""在 VM 模块字节码中搜索命令编号；只读分析。用法: find_vm_command.py <binary> <hex32>"""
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
    """只搜索固定样本五个容器的解压字节，不推断 VM 命令构造方式。"""
    binary, value_hex = sys.argv[1], sys.argv[2]
    value = int(value_hex, 16)
    needle_le = struct.pack('<I', value)
    data = read_binary(binary)

    def read_mem(address, size):
        """读取本样本中与文件偏移相同的虚拟地址区段。"""
        return data[address - 0x100000000: address - 0x100000000 + size]

    for name, addr, size in MODULES:
        code, _, _ = parse_container(read_mem(addr, size), allow_empty_bindings=(name == 'lvm_minilibc'))
        hits = []
        start = 0
        while True:
            i = code.find(needle_le, start)
            if i < 0:
                break
            hits.append(i)
            start = i + 1
        print(name, 'code bytes:', len(code), 'hits at offsets:', hits)


if __name__ == '__main__':
    main()
