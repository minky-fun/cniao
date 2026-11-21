"""用公开合成 Mach-O 检查绑定地址回绕、符号切换和畸形指令。"""
import struct
import unittest

from parse_bind_targets import read_bind_targets, uleb


def fixture(stream, weak=b'', lazy=b''):
    """构造只有一个 0x1000 字节段及三个 dyld 绑定流的公开样本。"""
    header = struct.pack('<8I', 0xfeedfacf, 0, 0, 0, 2, 120, 0, 0)
    segment = struct.pack('<II16sQQQQIIII', 25, 72, b'__DATA', 0x1000, 0x1000, 0, 0, 0, 0, 0, 0)
    start = len(header) + len(segment) + 48
    dyld = struct.pack('<12I', 0x80000022, 48, 0, 0,
                       start, len(stream), start + len(stream), len(weak),
                       start + len(stream) + len(weak), len(lazy), 0, 0)
    return header + segment + dyld + stream + weak + lazy


class BindTests(unittest.TestCase):
    """针对真实样本出现的无符号反向地址增量提供回归覆盖。"""

    def test_uint64_reverse_delta_keeps_current_symbol(self):
        """以 -0x20 的 ULEB 增量返回较早地址，后续符号不能追溯覆盖前项。"""
        reverse_delta = bytes.fromhex('e0 ff ff ff ff ff ff ff ff 01')
        stream = (b'\x70\x28\x41_NSString\0\x80' + reverse_delta
                  + b'\x90\x41_NSTextCheckingResult\0\x90\0')
        records = read_bind_targets(fixture(stream), {0x1008, 0x1010})
        self.assertEqual([(row['address'], row['symbol']) for row in records],
                         [('0x1008', '_NSString'), ('0x1010', '_NSTextCheckingResult')])

    def test_all_bind_operations_and_signed_addend(self):
        """四种 DO_BIND 操作按八字节指针推进，负 addend 保持有符号值。"""
        stream = b'\x70\0\x40_public\0\x60\x7f\x90\xa0\x08\xb1\xc0\x02\x08\0'
        records = read_bind_targets(fixture(stream), {0x1000, 0x1008, 0x1018, 0x1028, 0x1038})
        self.assertEqual([row['address'] for row in records],
                         ['0x1000', '0x1008', '0x1018', '0x1028', '0x1038'])
        self.assertTrue(all(row['addend'] == -1 for row in records))

    def test_weak_and_lazy_streams_are_checked(self):
        """检查其他流是否再次绑定目标槽，并正确恢复惰性绑定序列。"""
        ordinary = b'\x70\0\x40_public\0\x90\0'
        lazy = b'\x70\x08\x40_later\0\x90\0\x70\x10\x40_last\0\x90\0'
        records = read_bind_targets(fixture(ordinary, ordinary, lazy), {0x1000, 0x1008, 0x1010})
        self.assertEqual([(row['stream'], row['symbol']) for row in records],
                         [('bind', '_public'), ('weak', '_public'), ('lazy', '_later'), ('lazy', '_last')])

    def test_invalid_leb_and_destination_stop(self):
        """截断、超过 64 位的增量以及最终落在段外的绑定均明确失败。"""
        for raw in (b'\x80', b'\xff' * 9 + b'\x02'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                uleb(raw, 0, len(raw))
        with self.assertRaisesRegex(ValueError, 'destination'):
            read_bind_targets(fixture(b'\x70\x80\x20\x40_public\0\x90\0'), {0x2000})


if __name__ == '__main__':
    unittest.main()
