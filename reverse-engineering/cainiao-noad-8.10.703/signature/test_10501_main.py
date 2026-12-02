"""验证主线程延后模型的调用边界及生命周期，不装载 IPA。"""
import struct
import unittest
from unittest.mock import patch

from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_X30
from probe_10501_main import MainThreadProbe
from probe_native import ARGUMENT_REGISTERS
from test_guest_empty_state import StateMemory


class MainMemory(MainThreadProbe, StateMemory):
    """为固定导入模型提供公开测试内存，后台任务始终不执行。"""

    def __init__(self):
        """仅建立本组测试使用的内存、导入表和任务状态。"""
        StateMemory.__init__(self)
        self.imports = {0x400: '_pthread_create', 0x404: '_pthread_attr_destroy',
                        0x408: '_dispatch_time', 0x40c: '_dispatch_get_global_queue',
                        0x410: '_dispatch_after', 0x414: '_NSClassFromString'}
        self.deferred_thread = None
        self.allocations = {}
        self.allocation_origins = {}
        self.thread_attribute_pointer = self.allocate(64)
        self.thread_attribute_calls = 2
        self.attributes_destroyed = False
        self.deferred_blocks = []
        self.gcd_deadline = None
        self.gcd_queue = None
        self.runtime_objects = set()
        self.image_classes = {b'TBCrashReporterMonitor': 0x6000}
        self.class_queries = []

    def call_import(self, address, caller, arguments):
        """按 AArch64 寄存器 ABI 调用一次被测导入，不运行原生指令。"""
        for register, value in zip(ARGUMENT_REGISTERS, arguments):
            self.reg_write(register, value)
        self.reg_write(UC_ARM64_REG_X30, caller)
        self.on_instruction(self.cpu, address, 4, None)
        return self.reg_read(ARGUMENT_REGISTERS[0])


class MainThreadTests(unittest.TestCase):
    """只验证新增的任务延后边界，不以这些结果推断真机初始化。"""

    def test_one_thread_is_deferred_and_attributes_destroyed(self):
        """只允许已核对的一次创建，写入句柄并在随后销毁同一属性对象。"""
        probe = MainMemory()
        handle = probe.allocate(8)
        arguments = (handle, probe.thread_attribute_pointer, 0x102adc70c, 0)
        self.assertEqual(probe.call_import(0x400, 0x102adc6d4, arguments), 0)
        self.assertEqual(struct.unpack('<Q', probe.mem_read(handle, 8))[0], 1)
        self.assertFalse(probe.deferred_thread['executed'])
        self.assertEqual(probe.reg_read(UC_ARM64_REG_PC), 0x102adc6d4)
        self.assertEqual(probe.call_import(0x404, 0x102adc6dc, (probe.thread_attribute_pointer,)), 0)
        self.assertTrue(probe.attributes_destroyed)
        with self.assertRaisesRegex(RuntimeError, 'pthread_create'):
            probe.call_import(0x400, 0x102adc6d4, arguments)
        with self.assertRaisesRegex(RuntimeError, 'pthread_attr_destroy'):
            probe.call_import(0x404, 0x102adc6dc, (probe.thread_attribute_pointer,))

    def test_unknown_thread_call_cannot_create_a_handle(self):
        """未核对线程入口必须停止，且不写入成功句柄。"""
        probe = MainMemory()
        handle = probe.allocate(8)
        with self.assertRaisesRegex(RuntimeError, 'pthread_create'):
            probe.call_import(0x400, 0x102adc6d4, (handle, probe.thread_attribute_pointer, 0x1234, 0))
        self.assertIsNone(probe.deferred_thread)
        self.assertEqual(probe.mem_read(handle, 8), bytes(8))

    def test_delayed_block_is_queued_without_execution(self):
        """固定全局 block 只入队，dispatch_after 的 void 返回不改写结果寄存器。"""
        probe = MainMemory()
        deadline = probe.call_import(0x408, 0x102a99f28, (0, 3_000_000_000))
        queue = probe.call_import(0x40c, 0x102a99f38, (0, 0))
        self.assertEqual(deadline, 4_000_000_000)
        self.assertIn(queue, probe.runtime_objects)
        self.assertEqual(probe.call_import(0x410, 0x102a99f58, (deadline, queue, 0x105531678)), deadline)
        self.assertEqual(len(probe.deferred_blocks), 1)
        self.assertFalse(probe.deferred_blocks[0]['executed'])
        with self.assertRaisesRegex(RuntimeError, 'GCD block'):
            probe.call_import(0x410, 0x102a99f58, (deadline, queue, 0x105531678))

    def test_unknown_gcd_parameters_stop(self):
        """不同延迟、未建立的队列及其他 block 地址都不能得到合成成功。"""
        probe = MainMemory()
        with self.assertRaisesRegex(RuntimeError, 'GCD 时间'):
            probe.call_import(0x408, 0x102a99f28, (0, 1))
        self.assertIsNone(probe.gcd_deadline)
        with self.assertRaisesRegex(RuntimeError, 'GCD block'):
            probe.call_import(0x410, 0x102a99f58, (0, 0, 0x105531678))

    def test_monitor_class_requires_matching_image_metadata(self):
        """固定类查询必须同时匹配常量对象、公开类名和主程序类表。"""
        probe = MainMemory()
        raw = probe.write_string('TBCrashReporterMonitor')
        reads = [struct.pack('<QQ', raw, len('TBCrashReporterMonitor')), b'TBCrashReporterMonitor']
        with patch.object(probe, 'mem_read', side_effect=reads):
            self.assertEqual(probe.call_import(0x414, 0x102a71a34, (0x10574de18,)), 0x6000)
        probe.image_classes.clear()
        with patch.object(probe, 'mem_read', side_effect=reads), self.assertRaisesRegex(RuntimeError, '主程序元数据'):
            probe.call_import(0x414, 0x102a71a34, (0x10574de18,))


if __name__ == '__main__':
    unittest.main()
