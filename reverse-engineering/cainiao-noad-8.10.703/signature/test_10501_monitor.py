"""验证监控平台模型保留原生初始化、一次性发布和非空数组边界。"""
from collections import Counter
import struct
import unittest
from unittest.mock import patch

from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_SP
from probe_10501_monitor import AppStateProbe, MONITOR_CLASS, MonitorProbe, QueuePrefixProbe
from guest_empty_state import STATE_ROOT
from test_10501_main import MainMemory
from test_guest_empty_state import StateMemory


class MonitorMemory(MonitorProbe, MainMemory):
    """为固定监控导入提供公开内存和独立的 byref/once 状态。"""

    def __init__(self):
        """只初始化测试使用的对象集合，不读取真实二进制。"""
        self.once_predicate = bytes(8)
        MainMemory.__init__(self)
        self.imports = {0x400: '_objc_msgSend', 0x404: '_NSSelectorFromString',
                        0x408: '_dispatch_once', 0x40c: '_objc_getProperty',
                        0x410: '_objc_sync_enter', 0x414: '_objc_sync_exit',
                        0x418: '__Block_object_dispose'}
        self.crash_methods = {('class', b'sharedMonitor'): 0x102c62dc0,
                              ('instance', b'init'): 0x102c62e60}
        self.monitor_instances = set()
        self.sdk_monitor_callbacks = set()
        self.monitor_arrays = {}
        self.mutable_array_class = self.allocate(16)
        self.synthetic_string_receiver = self.allocate(16)
        self.monitor_strings = {}
        self.monitor_once_frame = None
        self.monitor_events = Counter()
        self.monitor_native_entries = Counter()
        self.monitor_lock_depth = 0

    def mem_read(self, address, length):
        """为固定 once 全局提供测试存储，其他读取沿用公开内存。"""
        if address == 0x106900d38 and length == 8:
            return self.once_predicate
        return StateMemory.mem_read(self, address, length)

    def mem_write(self, address, data):
        """记录固定 once 全局的写入，其他写入沿用公开内存。"""
        if address == 0x106900d38:
            self.once_predicate = bytes(data)
            return
        StateMemory.mem_write(self, address, data)


class MonitorTests(unittest.TestCase):
    """拒绝以返回空值或跳过非空枚举替代原生监控行为。"""

    def test_native_method_is_entered(self):
        """已核对的方法消息必须跳到原生 IMP，未知方法明确停止。"""
        probe = MonitorMemory()
        selector = probe.write_string('sharedMonitor')
        probe.call_import(0x400, 0x900, (MONITOR_CLASS, selector))
        self.assertEqual(probe.reg_read(UC_ARM64_REG_PC), 0x102c62dc0)
        with self.assertRaisesRegex(RuntimeError, '监控消息'):
            probe.call_import(0x400, 0x900, (MONITOR_CLASS, probe.write_string('unknownMethod')))

    def test_once_is_published_only_after_native_block_returns(self):
        """once 必须执行原生 block，返回前保持未完成状态。"""
        probe = MonitorMemory()
        block = probe.allocate(48)
        probe.mem_write(block + 16, struct.pack('<QQQ', 0x102c62e34, 0, MONITOR_CLASS))
        probe.call_import(0x408, 0x102c62e30, (0x106900d38, block))
        self.assertEqual(probe.reg_read(UC_ARM64_REG_PC), 0x102c62e34)
        self.assertEqual(probe.once_predicate, bytes(8))
        self.assertIsNotNone(probe.monitor_once_frame)
        probe.on_instruction(probe.cpu, probe.callback + 0x600, 4, None)
        self.assertIsNone(probe.monitor_once_frame)
        self.assertEqual(probe.once_predicate, bytes([255]) * 8)
        self.assertEqual(probe.reg_read(UC_ARM64_REG_PC), 0x102c62e30)
        with self.assertRaisesRegex(RuntimeError, '活动帧'):
            probe.on_instruction(probe.cpu, probe.callback + 0x600, 4, None)

    def test_nonempty_array_cannot_be_treated_as_empty(self):
        """登记回调必须持有锁，之后的非空数组枚举必须明确停止。"""
        probe = MonitorMemory()
        owner, array, callback = (probe.allocate(16) for _ in range(3))
        probe.monitor_instances.add(owner)
        probe.monitor_arrays[array] = []
        probe.sdk_monitor_callbacks.add(callback)
        add = probe.write_string('addObject:')
        with self.assertRaisesRegex(RuntimeError, '同步锁'):
            probe.call_import(0x400, 0x102c63534, (array, add, callback))
        probe.call_import(0x410, 0x102c634d0, (owner,))
        probe.call_import(0x400, 0x102c63534, (array, add, callback))
        probe.call_import(0x414, 0x102c63540, (owner,))
        self.assertEqual(probe.monitor_arrays[array], [callback])
        enumerate_selector = probe.write_string('enumerateObjectsUsingBlock:')
        with self.assertRaisesRegex(RuntimeError, '已含元素'):
            probe.call_import(0x400, 0x102a71ba0, (array, enumerate_selector, 0))

    def test_property_returns_native_initializer_storage(self):
        """属性模型读取实际对象字段，并拒绝未知偏移。"""
        probe = MonitorMemory()
        owner, array = probe.allocate(16), probe.allocate(16)
        probe.monitor_instances.add(owner)
        probe.monitor_arrays[array] = []
        probe.mem_write(owner + 8, struct.pack('<Q', array))
        self.assertEqual(probe.call_import(0x40c, 0x102a71b50, (owner, 0, 8, 1)), array)
        with self.assertRaisesRegex(RuntimeError, '属性读取'):
            probe.call_import(0x40c, 0x102a71b50, (owner, 0, 16, 1))

    def test_unmoved_stack_byref_disposal_is_void(self):
        """未复制的非对象 byref 清理保留内存，堆复制形态必须停止。"""
        probe = MonitorMemory()
        byref = probe.allocate(32)
        raw = struct.pack('<QQIIQ', 0, byref, 0x20000000, 32, 0)
        probe.mem_write(byref, raw)
        probe.reg_write(UC_ARM64_REG_SP, byref - 0x30)
        self.assertEqual(probe.call_import(0x418, 0x102a71bc4, (byref, 8)), byref)
        self.assertEqual(probe.mem_read(byref, 32), raw)
        probe.mem_write(byref + 16, struct.pack('<I', 0x21000000))
        with self.assertRaisesRegex(RuntimeError, '被复制'):
            probe.call_import(0x418, 0x102a71bc4, (byref, 8))

    def test_selector_conversion_rejects_unregistered_object(self):
        """选择子转换只接受本次已建模的固定字符串对象。"""
        probe = MonitorMemory()
        with self.assertRaisesRegex(RuntimeError, '未知字符串'):
            probe.call_import(0x404, 0x102a71a6c, (probe.allocate(32),))
        string = probe.allocate(32)
        probe.monitor_strings[string] = b'sharedMonitor'
        probe.mem_write(string + 16, struct.pack('<Q', 0x1234))
        self.assertEqual(probe.call_import(0x404, 0x102a71a6c, (string,)), 0x1234)


class AppStateMemory(AppStateProbe, MonitorMemory):
    """为应用状态消息和格式化调用提供公开对象身份及通知集合。"""

    def __init__(self):
        """建立独立的状态实例与通知中心，不执行通知回调。"""
        MonitorMemory.__init__(self)
        self.app_state_class = 0x10643dce0
        self.app_state_methods = {('class', b'getInstance'): 0x102a922a0,
                                  ('instance', b'registerAppFGBGObserver'): 0x102a91c1c}
        self.app_state_instances = {self.allocate(8)}
        self.notification_class, self.notification_center = self.allocate(16), self.allocate(16)
        self.notification_names = {self.allocate(16): b'ECNotifyAppFGStatus'}
        self.notification_observers = []
        self.initialization_sites = Counter()
        self.imports[0x41c] = '_snprintf'


class AppStateTests(unittest.TestCase):
    """核对应用状态原生分发和 guest 通知登记的输入边界。"""

    def test_app_state_messages_enter_native_methods(self):
        """单例和观察者入口必须跳转原生实现。"""
        probe = AppStateMemory()
        probe.call_import(0x400, 0x102a92478, (probe.app_state_class, probe.write_string('getInstance')))
        self.assertEqual(probe.reg_read(UC_ARM64_REG_PC), 0x102a922a0)
        instance = next(iter(probe.app_state_instances))
        probe.call_import(0x400, 0x102a924b0, (instance, probe.write_string('registerAppFGBGObserver')))
        self.assertEqual(probe.reg_read(UC_ARM64_REG_PC), 0x102a91c1c)

    def test_notification_registration_keeps_callback_pending(self):
        """只登记匹配的对象、选择子和通知身份，未知过滤条件必须拒绝。"""
        probe = AppStateMemory()
        instance = next(iter(probe.app_state_instances))
        event = next(iter(probe.notification_names))
        arguments = (probe.notification_center, probe.write_string('addObserver:selector:name:object:'),
                     instance, probe.write_string('ECNotifyAppFGStatus'), event, 0)
        probe.call_import(0x400, 0x102a92240, arguments)
        self.assertEqual(probe.notification_observers, ['ECNotifyAppFGStatus'])
        self.assertEqual(probe.monitor_native_entries, {})
        with self.assertRaisesRegex(RuntimeError, '通知登记'):
            probe.call_import(0x400, 0x102a92240, arguments[:-1] + (1,))
        self.assertEqual(len(probe.notification_observers), 1)

    def test_sdk_path_format_and_null_source(self):
        """固定路径格式按 C 字符串写入，空指针不能替换为猜测文字。"""
        probe = AppStateMemory()
        destination, stack, source = probe.allocate(64), probe.allocate(8), probe.write_string('public-bundle')
        probe.reg_write(UC_ARM64_REG_SP, stack)
        probe.mem_write(stack, struct.pack('<Q', source))
        with patch.object(probe, 'cstring', side_effect=[b'/.sg%s', b'public-bundle']):
            result = probe.call_import(0x41c, 0x102a97a6c, (destination, 64, 0x1068f763d))
        self.assertEqual(result, len(b'/.sgpublic-bundle'))
        self.assertEqual(probe.mem_read(destination, result + 1), b'/.sgpublic-bundle\0')
        probe.mem_write(stack, bytes(8))
        with patch.object(probe, 'cstring', return_value=b'/.sg%s'), self.assertRaisesRegex(RuntimeError, '空字符串参数'):
            probe.call_import(0x41c, 0x102a97a6c, (destination, 64, 0x1068f763d))


class QueueMemory(QueuePrefixProbe, AppStateMemory):
    """为原生队列构造器的固定内存布局提供独立测试状态。"""

    def __init__(self):
        """建立尚未初始化条件变量和工作线程的空集合。"""
        AppStateMemory.__init__(self)
        self.queue_conditions = set()
        self.deferred_pool_workers = []
        self.pool_worker_owners = []
        self.imports[0x420] = '_pthread_cond_init'
        self.imports[0x424] = '_pthread_create'
        self.imports[0x428] = '_access'
        self.imports[0x42c] = '_stat'
        self.state_dirs = {STATE_ROOT}
        self.closed_state_files = {}
        self.root_access_checks = []
        self.main_stat_checks = []
        self.missing_directory_open_count = 0
        self.synthetic_state_path = None
        self.synthetic_state_stat_calls = 0
        self.synthetic_state_mkdir_calls = 0
        self.model_worker_sleep = False
        self.model_thread_attributes = False
        self.llc_handler_entered = False
        self.unmodeled_stat_shape = None
        self.state_files = {}


class QueueTests(unittest.TestCase):
    """核对队列初始化只建立待执行线程，且句柄写入受原生数组范围限制。"""

    def test_workers_remain_pending_and_handles_stay_in_array(self):
        """条件变量属于原生对象，工作线程创建后保留为待执行。"""
        probe = QueueMemory()
        owner, handles = probe.allocate(0x90), probe.allocate(16)
        probe.mem_write(owner + 0x70, struct.pack('<Q', handles))
        self.assertEqual(probe.call_import(0x420, 0x102a71f48, (owner + 0x40, 0)), 0)
        self.assertEqual(probe.call_import(0x424, 0x102a71f98, (handles, 0, 0x102a72008, owner)), 0)
        self.assertFalse(probe.deferred_pool_workers[0]['executed'])
        self.assertEqual(struct.unpack('<Q', probe.mem_read(handles, 8))[0], 2)
        with self.assertRaisesRegex(RuntimeError, '数组内'):
            probe.call_import(0x424, 0x102a71ff0, (handles + 16, 0, 0x102a72008, owner))
        self.assertEqual(len(probe.deferred_pool_workers), 1)

    def test_unknown_or_reinitialized_condition_is_rejected(self):
        """条件变量必须位于已知构造器的对象中，重复初始化明确停止。"""
        probe = QueueMemory()
        with self.assertRaisesRegex(RuntimeError, '条件变量初始化'):
            probe.call_import(0x420, 0x102a71f48, (probe.allocate(40), 0))
        owner = probe.allocate(0x90)
        probe.call_import(0x420, 0x102a71f48, (owner + 0x40, 0))
        with self.assertRaisesRegex(RuntimeError, '条件变量初始化'):
            probe.call_import(0x420, 0x102a71f48, (owner + 0x40, 0))

    def test_access_uses_declared_guest_directory_state(self):
        """已声明目录可读写，文件权限未核对时明确停止。"""
        probe = QueueMemory()
        root = probe.write_string(STATE_ROOT.decode('ascii'))
        self.assertEqual(probe.call_import(0x428, 0x102a98308, (root, 6)), 0)
        probe.closed_state_files[STATE_ROOT + b'/public-fixture'] = b'public'
        path = probe.write_string(STATE_ROOT.decode('ascii') + '/public-fixture')
        with self.assertRaisesRegex(RuntimeError, '权限'):
            probe.call_import(0x428, 0x102a98308, (path, 6))
        self.assertIn(STATE_ROOT, probe.state_dirs)

    def test_missing_root_child_returns_enoent(self):
        """根下不存在的条目必须返回 ENOENT，不能假定可读写。"""
        probe = QueueMemory()
        path = probe.write_string(STATE_ROOT.decode('ascii') + '/public-missing')
        self.assertEqual(probe.call_import(0x428, 0x102a98308, (path, 6)), 0xffffffffffffffff)
        self.assertEqual(struct.unpack('<I', probe.mem_read(probe.errno_slot, 4))[0], 2)
        self.assertFalse(probe.root_access_checks[0]['exists_in_model'])

    def test_missing_sdk_state_stat_keeps_buffer_unchanged(self):
        """缺失状态文件的 stat 返回 ENOENT，并保留未填充的结果缓冲区。"""
        probe = QueueMemory()
        path = probe.write_string(STATE_ROOT.decode('ascii') + '/public-module')
        buffer = probe.allocate(144)
        probe.mem_write(buffer, bytes([0x5a]) * 144)
        self.assertEqual(probe.call_import(0x42c, 0x102ae9354, (path, buffer)), 0xffffffffffffffff)
        self.assertEqual(struct.unpack('<I', probe.mem_read(probe.errno_slot, 4))[0], 2)
        self.assertEqual(probe.mem_read(buffer, 144), bytes([0x5a]) * 144)
        self.assertTrue(probe.main_stat_checks[0]['within_state_root'])

    def test_main_state_stat_checks_native_buffer_offset(self):
        """新增主线程调用点只能使用 sp+0x18 缓冲区，缺失文件失败不改其内容。"""
        probe = QueueMemory()
        path = probe.write_string(STATE_ROOT.decode('ascii') + '/public-main-state')
        buffer = probe.allocate(144)
        probe.reg_write(UC_ARM64_REG_SP, buffer - 0x18)
        probe.mem_write(buffer, bytes([0xa5]) * 144)
        self.assertEqual(probe.call_import(0x42c, 0x102a67a44, (path, buffer)), 0xffffffffffffffff)
        self.assertEqual(probe.mem_read(buffer, 144), bytes([0xa5]) * 144)
        with self.assertRaisesRegex(RuntimeError, '缓冲区'):
            probe.call_import(0x42c, 0x102a67a44, (path, buffer + 8))
        self.assertEqual(probe.call_import(0x42c, 0x102a67684, (path, buffer)), 0xffffffffffffffff)
        self.assertEqual(probe.mem_read(buffer, 144), bytes([0xa5]) * 144)

    def test_access_existence_does_not_assume_file_permissions(self):
        """F_OK 只核对存在性，权限检查仍拒绝未知文件权限。"""
        probe = QueueMemory()
        path = STATE_ROOT + b'/public-file'
        source = probe.write_string(path.decode('ascii'))
        self.assertEqual(probe.call_import(0x428, 0x102a980cc, (source, 0)), 0xffffffffffffffff)
        probe.closed_state_files[path] = b'public'
        self.assertEqual(probe.call_import(0x428, 0x102a980e4, (source, 0)), 0)
        with self.assertRaisesRegex(RuntimeError, '权限'):
            probe.call_import(0x428, 0x102a98308, (source, 6))

    def test_missing_directory_open_returns_null_and_enoent(self):
        """未创建目录应返回 NULL/ENOENT，文件与根外路径不伪装成缺失目录。"""
        probe = QueueMemory()
        probe.imports[0x430] = '_opendir'
        path = STATE_ROOT + b'/public-missing-dir'
        source = probe.write_string(path.decode('ascii'))
        self.assertEqual(probe.call_import(0x430, 0x102ab02dc, (source,)), 0)
        self.assertEqual(probe.missing_directory_open_count, 1)
        self.assertEqual(struct.unpack('<I', probe.mem_read(probe.errno_slot, 4))[0], 2)
        probe.closed_state_files[path] = b'public'
        with self.assertRaisesRegex(RuntimeError, '缺失目录'):
            probe.call_import(0x430, 0x102ab02dc, (source,))
        with self.assertRaisesRegex(RuntimeError, '缺失目录'):
            probe.call_import(0x430, 0x102ab02dc, (probe.write_string('/foreign/dir'),))

    def test_stat_result_preserves_existing_mkdir_state_machine(self):
        """缺失路径检查必须更新既有目录模型的前置状态，后续 mkdir 使用相同路径。"""
        probe = QueueMemory()
        probe.imports[0x434] = '_mkdir'
        path = STATE_ROOT + b'/public-created-dir'
        source, buffer = probe.write_string(path.decode('ascii')), probe.allocate(144)
        probe.call_import(0x42c, 0x102ab2180, (source, buffer))
        self.assertEqual(probe.synthetic_state_path, path)
        self.assertEqual(probe.call_import(0x434, 0x102ab2190, (source, 0o755)), 0)
        self.assertIn(path, probe.state_dirs)

    def test_main_state_writer_uses_existing_bounded_file_storage(self):
        """已核对的主线程 fopen/fwrite/fflush/fclose 连续保存公开测试内容。"""
        probe = QueueMemory()
        probe.imports.update({0x440: '_fopen', 0x444: '_fwrite', 0x448: '_fflush', 0x44c: '_fclose'})
        path = STATE_ROOT + b'/public-main-file'
        source, mode = probe.write_string(path.decode('ascii')), probe.write_string('w+')
        handle = probe.call_import(0x440, 0x102a676b8, (source, mode))
        text = probe.write_string('public-fixture')
        self.assertEqual(probe.call_import(0x444, 0x102a676d4, (text, 1, 14, handle)), 14)
        self.assertEqual(probe.call_import(0x448, 0x102a676e0, (handle,)), 0)
        self.assertEqual(probe.call_import(0x44c, 0x102a676e8, (handle,)), 0)
        self.assertEqual(probe.closed_state_files[path], b'public-fixture')
        missing_parent = probe.write_string(STATE_ROOT.decode('ascii') + '/missing-dir/file')
        self.assertEqual(probe.call_import(0x440, 0x102a676b8, (missing_parent, mode)), 0)


if __name__ == '__main__':
    unittest.main()
