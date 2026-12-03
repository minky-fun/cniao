"""验证队列协作调度隔离线程状态，并严格核对原生等待截止时间。"""
import struct
import unittest
from unittest.mock import patch

from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X8, UC_ARM64_REG_X9
from probe_10501_monitor import QueuePrefixProbe
from probe_10501_queue_worker import QueueWorkerProbe
from guest_empty_state import STATE_ROOT
from test_10501_monitor import QueueMemory


class WorkerMemory(QueueWorkerProbe, QueueMemory):
    """只用公开内存和寄存器验证调度，不加载样本或执行签名。"""

    def __init__(self):
        """准备单个有工作线程的空队列和线程私有存储。"""
        QueueMemory.__init__(self)
        self.memory.extend(bytes(0x200000))
        self.imports.update({0x430: '_pthread_cond_signal', 0x434: '_pthread_mutex_unlock',
                             0x438: '_pthread_cond_wait', 0x43c: '_pthread_cond_timedwait',
                             0x440: '_gettimeofday', 0x444: '_time'})
        self.active_worker = self.pending_worker = self.main_frame = None
        self.worker_frames = {}
        self.worker_switches = self.worker_waits = self.tasks_completed = self.timed_waits = 0
        self.tasks_started = []
        self.synthetic_time_ns = 0
        self.expire_delays = False
        self.timed_waits_parked = 0
        self.worker_stat_checks = []
        self.worker_file_operations = []
        self.worker_created_handles = set()
        self.state_files = {}
        self.open_mode = b'wb'
        self.crc_headers = []
        self.tls, self.route_frames = {1: 42}, [{'public': 1}]
        self.owner, self.queue, self.entries, self.task = (self.allocate(n) for n in (0x90, 48, 8, 40))
        self.mem_write(self.owner + 0x78, struct.pack('<Q', self.queue))
        self.mem_write(self.queue, struct.pack('<QI', self.entries, 0))
        self.mem_write(self.entries, struct.pack('<Q', self.task))
        self.queue_conditions.add(self.owner + 0x40)
        self.pool_worker_owners.append(self.owner)
        self.deferred_pool_workers.append({'entry': '0x102a72008', 'executed': False})

    def context_save(self):
        """复制寄存器，模拟 Unicorn 上下文快照的独立性。"""
        return dict(self.registers)

    def cstring(self, pointer):
        """为固定解码模式槽提供公开文字，其他字符串仍从测试内存读取。"""
        if pointer == 0x1068f765f:
            return self.open_mode
        return QueueMemory.cstring(self, pointer)

    def context_restore(self, registers):
        """恢复寄存器副本，避免后续写入污染已暂停线程。"""
        self.registers = dict(registers)


class QueueWorkerTests(unittest.TestCase):
    """验证执行顺序、恢复位置及超时模型，不以模型冒充设备调度。"""

    def test_switch_only_after_unlock_and_resume_thread_private_state(self):
        """通知本身不切换；解锁后使用独立栈，空队列等待再恢复主线程。"""
        probe = WorkerMemory()
        probe.reg_write(UC_ARM64_REG_SP, 0x8000)
        main_tls, main_frames = probe.tls, probe.route_frames
        probe.errno_slot = 0x7000
        probe.call_import(0x430, 0x102a7245c, (probe.owner + 0x40,))
        self.assertIsNone(probe.active_worker)
        self.assertFalse(probe.deferred_pool_workers[0]['executed'])
        probe.call_import(0x434, 0x102a72478, (probe.owner,))
        self.assertEqual(probe.reg_read(UC_ARM64_REG_PC), 0x102a72008)
        worker_stack = probe.reg_read(UC_ARM64_REG_SP)
        self.assertNotEqual(worker_stack, 0x8000)
        self.assertEqual(probe.tls, {})
        self.assertEqual(probe.route_frames, [])
        self.assertIsNone(probe.errno_slot)
        probe.tls[1], probe.errno_slot = 99, 0x7100
        worker_tls = probe.tls
        probe.call_import(0x438, 0x102a72054, (probe.owner + 0x40, probe.owner))
        self.assertEqual(probe.reg_read(UC_ARM64_REG_PC), 0x102a72478)
        self.assertEqual(probe.reg_read(UC_ARM64_REG_SP), 0x8000)
        self.assertIs(probe.tls, main_tls)
        self.assertIs(probe.route_frames, main_frames)
        self.assertEqual(probe.errno_slot, 0x7000)
        self.assertIsNone(probe.active_worker)
        probe.call_import(0x430, 0x102a7245c, (probe.owner + 0x40,))
        probe.call_import(0x434, 0x102a72478, (probe.owner,))
        self.assertEqual(probe.reg_read(UC_ARM64_REG_PC), 0x102a72054)
        self.assertEqual(probe.reg_read(UC_ARM64_REG_SP), worker_stack)
        self.assertIs(probe.tls, worker_tls)
        self.assertEqual(probe.errno_slot, 0x7100)
        self.assertEqual((probe.worker_switches, probe.worker_waits), (2, 1))

    def test_unknown_unlock_and_nonempty_wait_do_not_resume_main(self):
        """未核对解锁点和仍有任务的等待都必须停止，保留活动线程证据。"""
        probe = WorkerMemory()
        probe.call_import(0x430, 0x102a7245c, (probe.owner + 0x40,))
        with self.assertRaisesRegex(RuntimeError, '解锁'):
            probe.call_import(0x434, 0x999, (probe.owner,))
        probe.call_import(0x434, 0x102a72478, (probe.owner,))
        probe.mem_write(probe.queue + 8, struct.pack('<I', 1))
        with self.assertRaisesRegex(RuntimeError, '空队列'):
            probe.call_import(0x438, 0x102a72054, (probe.owner + 0x40, probe.owner))
        self.assertIsNotNone(probe.main_frame)
        self.assertEqual(probe.worker_waits, 0)

    def test_timeout_matches_task_and_clock_abi(self):
        """只有队首任务的真实截止时间可推进时钟，time/timeval 返回相同时间。"""
        probe = WorkerMemory()
        probe.expire_delays = True
        probe.active_worker, probe.main_frame = probe.owner, {'public': True}
        timespec, timeval = probe.allocate(16), probe.allocate(16)
        probe.reg_write(UC_ARM64_REG_SP, timespec)
        probe.mem_write(probe.queue + 8, struct.pack('<I', 1))
        probe.mem_write(probe.task + 0x10, struct.pack('<qi', 3, 123456))
        probe.mem_write(timespec, struct.pack('<qq', 3, 123456000))
        self.assertEqual(probe.call_import(0x43c, 0x102a720ec,
                                         (probe.owner + 0x40, probe.owner, timespec)), 60)
        self.assertEqual(probe.synthetic_time_ns, 3_123_456_000)
        self.assertEqual(probe.call_import(0x440, 0x900, (timeval, 0)), 0)
        self.assertEqual(probe.mem_read(timeval, 16), struct.pack('<qi4x', 3, 123456))
        self.assertEqual(probe.call_import(0x444, 0x900, (timeval,)), 3)
        self.assertEqual(probe.mem_read(timeval, 8), struct.pack('<q', 3))
        probe.mem_write(timespec, struct.pack('<qq', 4, 0))
        with self.assertRaisesRegex(RuntimeError, '截止时间'):
            probe.call_import(0x43c, 0x102a720ec, (probe.owner + 0x40, probe.owner, timespec))
        self.assertEqual(probe.synthetic_time_ns, 3_123_456_000)
        self.assertEqual(probe.timed_waits, 1)

    def test_timed_wait_parks_until_next_native_signal(self):
        """未选择超时对照时定时等待归还主线程，下一次入队通知才恢复等待返回。"""
        probe = WorkerMemory()
        probe.reg_write(UC_ARM64_REG_SP, 0x8000)
        probe.call_import(0x430, 0x102a7245c, (probe.owner + 0x40,))
        probe.call_import(0x434, 0x102a72478, (probe.owner,))
        timespec = probe.reg_read(UC_ARM64_REG_SP)
        probe.mem_write(probe.queue + 8, struct.pack('<I', 1))
        probe.mem_write(probe.task + 0x10, struct.pack('<qi', 15, 0))
        probe.mem_write(timespec, struct.pack('<qq', 15, 0))
        probe.call_import(0x43c, 0x102a720ec, (probe.owner + 0x40, probe.owner, timespec))
        self.assertIsNone(probe.active_worker)
        self.assertEqual(probe.reg_read(UC_ARM64_REG_SP), 0x8000)
        self.assertEqual(probe.reg_read(UC_ARM64_REG_PC), 0x102a72478)
        self.assertEqual(probe.synthetic_time_ns, 0)
        self.assertEqual((probe.timed_waits_parked, probe.timed_waits), (1, 0))
        probe.call_import(0x430, 0x102a7245c, (probe.owner + 0x40,))
        probe.call_import(0x434, 0x102a72478, (probe.owner,))
        self.assertEqual(probe.reg_read(UC_ARM64_REG_PC), 0x102a720ec)
        self.assertEqual(probe.reg_read(UC_ARM64_REG_SP), timespec)

    def test_callback_entry_and_return_are_separate(self):
        """记录实际 BLR 入口不代表返回，计数只在原生返回指令地址增加。"""
        probe = WorkerMemory()
        probe.active_worker = probe.owner
        probe.reg_write(UC_ARM64_REG_X8, 0x102a64254)
        with patch.object(QueuePrefixProbe, 'on_instruction'):
            probe.on_instruction(probe.cpu, 0x102a72138, 4, None)
            self.assertEqual(probe.tasks_started, ['0x102a64254'])
            self.assertEqual(probe.tasks_completed, 0)
            probe.on_instruction(probe.cpu, 0x102a7213c, 4, None)
        self.assertEqual(probe.tasks_completed, 1)

    def test_worker_stat_rejects_existing_or_foreign_paths(self):
        """只对合成根内缺失文件返回 ENOENT，且失败时不写 stat 缓冲区。"""
        probe = WorkerMemory()
        probe.active_worker = probe.owner
        buffer = probe.allocate(144)
        probe.mem_write(buffer, bytes([0xa5]) * 144)
        probe.reg_write(UC_ARM64_REG_SP, buffer - 0x10)
        path = STATE_ROOT + b'/public-fixture'
        source = probe.write_string(path.decode('ascii'))
        self.assertEqual(probe.call_import(0x42c, 0x102a72e50, (source, buffer)), 0xffffffffffffffff)
        self.assertEqual(probe.mem_read(buffer, 144), bytes([0xa5]) * 144)
        self.assertEqual(struct.unpack('<I', probe.mem_read(probe.errno_slot, 4))[0], 2)
        probe.closed_state_files[path] = b'public'
        with self.assertRaisesRegex(RuntimeError, '缺失文件'):
            probe.call_import(0x42c, 0x102a72e50, (source, buffer))
        for path in ('/foreign/file', STATE_ROOT.decode('ascii') + '/../file'):
            with self.assertRaisesRegex(RuntimeError, '缺失文件'):
                probe.call_import(0x42c, 0x102a72e50, (probe.write_string(path), buffer))

    def test_file_creation_respects_parent_directory_and_close(self):
        """缺少父目录时 fopen 失败；父目录存在才创建截断文件，随后关闭句柄。"""
        probe = WorkerMemory()
        probe.imports.update({0x448: '_fopen', 0x44c: '_fclose'})
        probe.active_worker = probe.owner
        path = STATE_ROOT + b'/public-dir/public-file'
        source = probe.write_string(path.decode('ascii'))
        self.assertEqual(probe.call_import(0x448, 0x102a97e24, (source, 0x1068f765f)), 0)
        self.assertNotIn(path, probe.closed_state_files)
        self.assertEqual(struct.unpack('<I', probe.mem_read(probe.errno_slot, 4))[0], 2)
        probe.state_dirs.add(STATE_ROOT + b'/public-dir')
        probe.closed_state_files[path] = b'old public data'
        handle = probe.call_import(0x448, 0x102a97e24, (source, 0x1068f765f))
        self.assertIn(handle, probe.worker_created_handles)
        self.assertEqual(probe.closed_state_files[path], b'')
        self.assertEqual(probe.call_import(0x44c, 0x102a97e2c, (handle,)), 0)
        self.assertNotIn(handle, probe.state_files)
        with self.assertRaisesRegex(RuntimeError, '句柄'):
            probe.call_import(0x44c, 0x102a97e2c, (handle,))
        probe.open_mode = b'a'
        with self.assertRaisesRegex(RuntimeError, '写入模式'):
            probe.call_import(0x448, 0x102a97e24, (source, 0x1068f765f))

    def test_crc_short_length_stops_before_native_underflow(self):
        """CRC 分支的长度小于头部时保留异常证据，不放大循环预算掩盖下溢。"""
        probe = WorkerMemory()
        probe.reg_write(UC_ARM64_REG_X9, 19)
        with self.assertRaisesRegex(RuntimeError, '减法下溢'):
            probe.on_instruction(probe.cpu, 0x102a63640, 4, None)
        self.assertTrue(probe.crc_headers[0]['payload_length_underflows'])
        probe.reg_write(UC_ARM64_REG_X9, 20)
        with patch.object(QueuePrefixProbe, 'on_instruction'):
            probe.on_instruction(probe.cpu, 0x102a63640, 4, None)
        self.assertFalse(probe.crc_headers[1]['payload_length_underflows'])


if __name__ == '__main__':
    unittest.main()
