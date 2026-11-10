"""用固定 IPA 的两段原生指令核对 Unified 包装器向 (7,1,2,0) 转发的参数。"""
import argparse
import json
import struct

from unicorn.arm64_const import (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                                 UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5,
                                 UC_ARM64_REG_X8, UC_ARM64_REG_X19, UC_ARM64_REG_X21)

from probe_native import EXPECTED_SHA256, NativeProbe, read_binary


def inspect(sample):
    """先核对入口保存 x0/x1，再核对已知包装分支形成的命令和双指针 payload。"""
    probe = NativeProbe(read_binary(sample))
    pair = probe.heap + 0x300
    first, second, error = probe.heap + 0x500, probe.heap + 0x700, probe.heap + 0x900
    probe.cpu.mem_write(pair, struct.pack('<QQ', first, second))
    probe.run(0x102b3d39c, (pair, error), stop=0x102b3d4ac)
    if (probe.cpu.reg_read(UC_ARM64_REG_X21), probe.cpu.reg_read(UC_ARM64_REG_X19)) != (pair, error):
        raise RuntimeError('Unified 包装入口未按原生指令保存输入与错误指针')
    # 0x102b3d4ac 是另一导入调用；从其后一条指令独立进入已观察的非空分支。
    probe.run(0x102b3d4b0, stop=0x102b3d528)
    registers = [probe.cpu.reg_read(register) for register in
                 (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                  UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_X8)]
    payload = struct.unpack('<QQ', probe.cpu.mem_read(registers[4], 16))
    if registers[:4] != [7, 1, 2, 0] or registers[5] != error or payload != (first, second):
        raise RuntimeError('Unified 包装器的命令或双指针 payload 与原生指令不符')
    if registers[6] != probe.callback + 8:
        raise RuntimeError('Unified 分发目标与合成函数表不符')
    return {
        'binary_sha256': EXPECTED_SHA256,
        'entry_to_import_slice': ['0x102b3d39c', '0x102b3d4ac'],
        'post_import_to_dispatch_slice': ['0x102b3d4b0', '0x102b3d528'],
        'command': registers[:4],
        'payload_matches_input_pair': True,
        'error_pointer_forwarded': True,
        'synthetic_dispatch_table_target': True,
        'full_wrapper_or_real_unified_initialization_executed': False,
        'signer_available': False,
    }


def main():
    """读取摘要锁定的 IPA 并只打印公开的 ABI 验证结果。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    args = parser.parse_args()
    print(json.dumps(inspect(args.sample), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
