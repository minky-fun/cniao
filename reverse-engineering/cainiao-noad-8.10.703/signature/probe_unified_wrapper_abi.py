"""用固定 IPA 的两段原生指令核对 Unified 包装器向 (7,1,2,0) 转发的参数。"""
import argparse
import json
import struct

from unicorn.arm64_const import (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                                 UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5,
                                 UC_ARM64_REG_X8, UC_ARM64_REG_X19, UC_ARM64_REG_X21,
                                 UC_ARM64_REG_X29, UC_ARM64_REG_SP)

from probe_native import ARGUMENT_REGISTERS, EXPECTED_SHA256, NativeProbe, read_binary


def inspect(sample):
    """核对内层 payload、外层栈对象及公共十进制分发器的原生 ABI。"""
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
    outer = NativeProbe(read_binary(sample))
    stack = outer.stack + 0xff000
    # 外层函数序言执行后的 x29 与 sp 关系由 0x102b593cc..0x102b593e8 确定。
    outer.cpu.reg_write(UC_ARM64_REG_X29, stack + 0x260)
    outer.run(0x102b5a02c, stop=0x102b5a08c)
    outer_command = outer.cpu.reg_read(UC_ARM64_REG_X0)
    outer_input = outer.cpu.reg_read(UC_ARM64_REG_X1)
    outer_output = outer.cpu.reg_read(UC_ARM64_REG_X2)
    outer_pair = struct.unpack('<QQ', outer.cpu.mem_read(outer_input, 16))
    if (outer.cpu.reg_read(UC_ARM64_REG_SP), outer_command, outer_input, outer_output, outer_pair) != (
            stack, 0x11eba, stack + 0x1e8, stack + 0x1e0, (stack + 0xd0, stack + 0x1b0)):
        raise RuntimeError('Unified 外层命令或栈内双指针对象与原生指令不符')
    # 单独执行已确认的公共十进制分发器；不把它冒充为该全局槽的实测值。
    outer.run(0x102ae03ac, (outer_command, outer_input, outer_output), stop=0x102aa973c)
    forwarded = [outer.cpu.reg_read(register) for register in ARGUMENT_REGISTERS]
    if forwarded != [7, 34, 2, 1, outer_input, outer_output]:
        raise RuntimeError('Unified 外层命令经公共分发器拆分后的 ABI 不符')
    return {
        'binary_sha256': EXPECTED_SHA256,
        'entry_to_import_slice': ['0x102b3d39c', '0x102b3d4ac'],
        'post_import_to_dispatch_slice': ['0x102b3d4b0', '0x102b3d528'],
        'command': registers[:4],
        'payload_matches_input_pair': True,
        'error_pointer_forwarded': True,
        'synthetic_dispatch_table_target': True,
        'outer_slice': ['0x102b5a02c', '0x102b5a08c'],
        'outer_command': hex(outer_command),
        'outer_input_pair_stack_offsets': ['sp+0xd0', 'sp+0x1b0'],
        'outer_output_stack_offset': 'sp+0x1e0',
        'common_dispatcher_slice': ['0x102ae03ac', '0x102aa973c'],
        'common_dispatcher_forwarded_command': forwarded[:4],
        'common_dispatcher_preserved_payload_and_output': True,
        'global_slot_0x1068fbe50_target_observed': False,
        'outer_to_inner_dispatch_identity_proven': False,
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
