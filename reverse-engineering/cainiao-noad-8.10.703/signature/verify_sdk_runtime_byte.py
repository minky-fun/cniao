"""以公开数值核对固定 IPA 的 SDK 解码字节生成片段；不输出生成值。"""
import argparse
import json
import struct

from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_X0, UC_ARM64_REG_X21, UC_ARM64_REG_X23, UC_ARM64_REG_X30

from probe_native import NativeProbe, read_binary


class FixedRandomProbe(NativeProbe):
    """仅在固定片段的 arc4random 导入处提供公开测试向量。"""

    def on_instruction(self, cpu, address, size, context):
        """保留原生状态计算，并用当前公开向量替换随机数导入返回值。"""
        if address == 0x1044301a0:
            cpu.reg_write(UC_ARM64_REG_X0, self.random_value)
            cpu.reg_write(UC_ARM64_REG_PC, cpu.reg_read(UC_ARM64_REG_X30))
            return
        super().on_instruction(cpu, address, size, context)


def verify(sample):
    """比较 20 组公开状态与随机输入的原生输出及位宽公式。"""
    probe = FixedRandomProbe(read_binary(sample))
    count = 0
    for old in (0, 1, 2, 0x7fffffff, 0xffffffff):
        for random_value in (0, 1, 0x12345678, 0xffffffff):
            probe.random_value = random_value
            probe.cpu.mem_write(0x1068f7c28, struct.pack('<I', old))
            probe.cpu.mem_write(0x1068f9ea5, b'\0')
            probe.cpu.reg_write(UC_ARM64_REG_X21, 0x1068f7000)
            probe.cpu.reg_write(UC_ARM64_REG_X23, 0x1068f9000)
            probe.run(0x102ae9860, stop=0x102ae98a8)
            expected_state = (5 * old + 7 if (old & 1) == 0 else 3 * old + 0x13) & 0xffffffff
            if expected_state == 0xffffffff:
                expected_state = 0
            expected_byte = ((expected_state + random_value) & 0x7f) + 0x3c
            native_state = struct.unpack('<I', probe.cpu.mem_read(0x1068f7c28, 4))[0]
            native_byte = probe.cpu.mem_read(0x1068f9ea5, 1)[0]
            if (native_state, native_byte) != (expected_state, expected_byte):
                raise RuntimeError('SDK 解码字节公开向量与原生片段不一致')
            count += 1
    return {'scope': 'fixed native instruction slice with public synthetic inputs',
            'native_vector_cases': count, 'state_and_byte_match': True,
            'runtime_initialization_completed': False, 'signer_available': False,
            'random_values_exported': False, 'decode_bytes_exported': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    print(json.dumps(verify(parser.parse_args().sample), ensure_ascii=False, indent=2))
