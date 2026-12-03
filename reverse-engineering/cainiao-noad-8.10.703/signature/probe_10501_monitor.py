"""执行 SDK 监控查询的原生类方法，记录主线程后续初始化边界。"""
import argparse
from collections import Counter
import json
import struct

from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X30
from parse_bind_targets import read_bind_targets
from probe_10501_main import MainThreadProbe, inspect as inspect_main
from guest_empty_state import STATE_ROOT
from probe_llc_registration import DEFAULT_ALLOC, DEFAULT_FREE, INSTALLER_CJSON, SLOT_ALLOC, SLOT_FREE
from probe_native import ARGUMENT_REGISTERS

MONITOR_CLASS = 0x106444198
SDK_MONITOR_CLASS = 0x10643da88
STRING_CALLS = {
    0x102a71a5c: (0x1068f5a4e, b'sharedMonitor'),
    0x102a71ae4: (0x1068f5a37, b'crashReporterMonitors'),
    0x102a71c10: (0x1068f5a0c, b'registerCrashLogMonitor:'),
}
SELECTOR_CALLS = {
    0x102a71a6c: b'sharedMonitor',
    0x102a71af4: b'crashReporterMonitors',
    0x102a71c20: b'registerCrashLogMonitor:',
}
INITIALIZATION_SITES = {
    0x102acd8e4: 'config_route_installer', 0x102acd7f8: 'config_setter',
    0x102a693f0: 'ut_initializer', 0x102ab40d8: 'llc_gate',
    0x102a64254: 'llc_helper_initializer', 0x102a6426c: 'llc_helper_global_write',
}


class MonitorProbe(MainThreadProbe):
    """运行固定监控类原生方法，Foundation 对象使用公开的有限生命周期模型。"""

    def __init__(self, data, *args, **kwargs):
        """核对类、方法及导入绑定，建立独立对象集合和一次性调用状态。"""
        super().__init__(data, *args, **kwargs)
        if self.image_classes.get(b'TBCrashReporterMonitor') != MONITOR_CLASS:
            raise RuntimeError('监控类地址与固定样本不符')
        self.crash_methods = {}
        metaclass = struct.unpack('<Q', self.cpu.mem_read(MONITOR_CLASS, 8))[0]
        for kind, owner in (('class', metaclass), ('instance', MONITOR_CLASS),
                            ('sdk_instance', SDK_MONITOR_CLASS)):
            ro = struct.unpack('<Q', self.cpu.mem_read(owner + 32, 8))[0] & ~7
            table = struct.unpack('<Q', self.cpu.mem_read(ro + 32, 8))[0]
            width, count = struct.unpack('<II', self.cpu.mem_read(table, 8))
            if width != 24 or count > 32:
                raise RuntimeError('监控方法表格式与固定样本不符')
            for index in range(count):
                selector, _, target = struct.unpack('<QQQ', self.cpu.mem_read(table + 8 + 24 * index, 24))
                self.crash_methods[(kind, self.cstring(selector))] = target
        expected = {('class', b'sharedMonitor'): 0x102c62dc0,
                    ('instance', b'init'): 0x102c62e60,
                    ('instance', b'crashReporterMonitors'): 0x102c6356c,
                    ('instance', b'registerCrashLogMonitor:'): 0x102c634a4,
                    ('sdk_instance', b'crashReporterAdditionalInformation'): 0x102a716c4,
                    ('sdk_instance', b'crashReporterAdditionalInformationWithThread:ucontext:'): 0x102a7171c}
        if (any(self.crash_methods.get(key) != target for key, target in expected.items())
                or ('sdk_instance', b'init') in self.crash_methods):
            raise RuntimeError('监控方法实现与固定样本不符')
        if self.image_classes.get(b'SGSecurityGuardCrashCallback') != SDK_MONITOR_CLASS:
            raise RuntimeError('SDK 监控回调类地址与固定样本不符')
        bindings = read_bind_targets(data, {0x1062b3580, MONITOR_CLASS + 8,
                                            SDK_MONITOR_CLASS + 8, 0x1053bc098})
        if {row['address']: row['symbol'] for row in bindings} != {
                '0x1062b3580': '_OBJC_CLASS_$_NSMutableArray',
                hex(MONITOR_CLASS + 8): '_OBJC_CLASS_$_NSObject',
                hex(SDK_MONITOR_CLASS + 8): '_OBJC_CLASS_$_NSObject',
                '0x1053bc098': '_objc_msgSend'}:
            raise RuntimeError('监控类的 Foundation 绑定与固定样本不符')
        # 固定样本的优化 ObjC 消息跳板通过此 dyld 槽进入同一消息模型。
        self.cpu.mem_write(0x1053bc098, struct.pack('<Q', self.import_addresses['_objc_msgSend']))
        self.mutable_array_class = self.allocate(16)
        self.cpu.mem_write(0x1062b3580, struct.pack('<Q', self.mutable_array_class))
        self.monitor_instances = set()
        self.monitor_arrays = {}
        self.sdk_monitor_callbacks = set()
        self.monitor_lock_depth = 0
        self.monitor_strings = {}
        self.monitor_once_frame = None
        self.monitor_events = Counter()
        self.monitor_native_entries = Counter()
        self.monitor_bindings = bindings

    def on_instruction(self, cpu, address, size, context):
        """按固定接收对象和调用点分发消息，让类方法、初始化器与属性读取原生执行。"""
        name = self.imports.get(address)
        caller = cpu.reg_read(UC_ARM64_REG_X30)
        a, b, c, d = (cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:4])
        if address in self.crash_methods.values():
            self.monitor_native_entries[hex(address)] += 1
        if address == self.callback + 0x600:
            if self.monitor_once_frame is None:
                raise RuntimeError('监控一次性调用没有活动帧')
            predicate, continuation = self.monitor_once_frame
            cpu.mem_write(predicate, struct.pack('<Q', 0xffffffffffffffff))
            self.monitor_once_frame = None
            self.monitor_events['once_block_returned'] += 1
            cpu.reg_write(UC_ARM64_REG_X30, continuation)
            cpu.reg_write(UC_ARM64_REG_PC, continuation)
            return
        if name == '_objc_msgSend' and caller in STRING_CALLS:
            pointer, expected = STRING_CALLS[caller]
            if (a != self.synthetic_string_receiver or self.cstring(b) != b'stringWithUTF8String:'
                    or c != pointer or self.cstring(c) != expected):
                raise RuntimeError('监控字符串消息超出固定调用模型')
            result = self.allocate(32)
            cpu.mem_write(result + 16, struct.pack('<QQ', c, len(expected)))
            self.runtime_objects.add(result)
            self.monitor_strings[result] = expected
        elif name == '_NSSelectorFromString' and caller in SELECTOR_CALLS:
            if self.monitor_strings.get(a) != SELECTOR_CALLS[caller]:
                raise RuntimeError('监控选择子转换收到未知字符串')
            result = struct.unpack('<Q', cpu.mem_read(a + 16, 8))[0]
        elif name == '_objc_msgSend' and (a == MONITOR_CLASS or a in self.monitor_instances):
            selector = self.cstring(b)
            kind = 'class' if a == MONITOR_CLASS else 'instance'
            if selector in (b'respondsToSelector:', b'methodForSelector:'):
                target = self.crash_methods.get((kind, self.cstring(c)))
                if target is None:
                    raise RuntimeError('监控方法查询超出已核对类方法表')
                result = 1 if selector == b'respondsToSelector:' else target
            else:
                target = self.crash_methods.get((kind, selector))
                if target is None or selector not in (b'init', b'sharedMonitor', b'crashReporterMonitors'):
                    raise RuntimeError('监控消息超出已核对原生调用')
                cpu.reg_write(UC_ARM64_REG_PC, target)
                return
        elif name == '_objc_retainAutoreleaseReturnValue' and a in self.monitor_instances:
            if caller != 0x102a71ac0:
                raise RuntimeError('监控 ARC 返回调用点与固定样本不符')
            result = a
        elif name == '_objc_getProperty' and a in self.monitor_instances:
            if caller not in (0x102a71b50, 0x102c634dc, 0x102c63520) or c != 8 or d != 1:
                raise RuntimeError('监控属性读取超出固定调用模型')
            result = struct.unpack('<Q', cpu.mem_read(a + c, 8))[0]
            if result not in self.monitor_arrays:
                raise RuntimeError('监控属性未保存本次构造的数组')
            self.monitor_events['native_array_property_read'] += 1
        elif name == '_dispatch_once':
            if (caller != 0x102c62e30 or a != 0x106900d38 or self.monitor_once_frame is not None
                    or struct.unpack('<Q', cpu.mem_read(a, 8))[0] != 0
                    or struct.unpack('<Q', cpu.mem_read(b + 16, 8))[0] != 0x102c62e34
                    or struct.unpack('<Q', cpu.mem_read(b + 32, 8))[0] != MONITOR_CLASS):
                raise RuntimeError('监控 dispatch_once 超出固定调用模型')
            self.monitor_once_frame = (a, caller)
            self.monitor_events['once_block_entered'] += 1
            cpu.reg_write(ARGUMENT_REGISTERS[0], b)
            cpu.reg_write(UC_ARM64_REG_X30, self.callback + 0x600)
            cpu.reg_write(UC_ARM64_REG_PC, 0x102c62e34)
            return
        elif name == '_objc_alloc' and a in (MONITOR_CLASS, SDK_MONITOR_CLASS):
            if (a, caller) not in ((MONITOR_CLASS, 0x102c62e44), (SDK_MONITOR_CLASS, 0x102a71c6c)):
                raise RuntimeError('监控分配调用点与固定样本不符')
            ro = struct.unpack('<Q', cpu.mem_read(a + 32, 8))[0] & ~7
            instance_size = struct.unpack('<I', cpu.mem_read(ro + 8, 4))[0]
            expected_size = 16 if a == MONITOR_CLASS else 8
            if instance_size != expected_size:
                raise RuntimeError('监控实例大小与固定样本不符')
            result = self.allocate(instance_size)
            cpu.mem_write(result, struct.pack('<Q', a))
            if a == MONITOR_CLASS:
                self.monitor_instances.add(result)
            else:
                self.sdk_monitor_callbacks.add(result)
            self.runtime_objects.add(result)
            self.monitor_events['monitor_allocated'] += 1
        elif name == '_objc_msgSend' and a in self.sdk_monitor_callbacks:
            if caller != 0x102a71c78 or self.cstring(b) != b'init':
                raise RuntimeError('SDK 监控回调初始化消息超出固定模型')
            # 此类没有自定义 init，已核对的 NSObject 父类初始化保留接收对象。
            result = a
            self.monitor_events['sdk_callback_nsobject_init'] += 1
        elif name in ('_objc_sync_enter', '_objc_sync_exit') and a in self.monitor_instances:
            if name == '_objc_sync_enter':
                if caller != 0x102c634d0 or self.monitor_lock_depth != 0:
                    raise RuntimeError('监控同步锁进入超出固定调用模型')
                self.monitor_lock_depth = 1
            else:
                if caller != 0x102c63540 or self.monitor_lock_depth != 1:
                    raise RuntimeError('监控同步锁退出超出固定调用模型')
                self.monitor_lock_depth = 0
            result = 0
        elif name == '_objc_msgSendSuper2' and caller == 0x102c62e8c:
            receiver, owner = struct.unpack('<QQ', cpu.mem_read(a, 16))
            if receiver not in self.monitor_instances or owner != MONITOR_CLASS or self.cstring(b) != b'init':
                raise RuntimeError('监控 NSObject.init 调用与固定样本不符')
            result = receiver
            self.monitor_events['nsobject_init'] += 1
        elif name == '_objc_msgSend' and a == self.mutable_array_class:
            if caller != 0x102c62ea0 or self.cstring(b) != b'array':
                raise RuntimeError('监控数组构造消息超出固定调用模型')
            result = self.allocate(16)
            self.runtime_objects.add(result)
            self.monitor_arrays[result] = []
            self.monitor_events['empty_array_created'] += 1
        elif name == '_objc_msgSend' and a in self.monitor_arrays:
            selector = self.cstring(b)
            if caller == 0x102a71ba0 and selector == b'enumerateObjectsUsingBlock:':
                if self.monitor_arrays[a]:
                    raise RuntimeError('监控数组已含元素，需执行原生枚举 block')
                # 原生 init 刚创建的数组尚无元素，本次枚举没有执行用户 block。
                self.monitor_events['empty_array_enumerated'] += 1
            elif caller == 0x102c63534 and selector == b'addObject:':
                if c not in self.sdk_monitor_callbacks or self.monitor_lock_depth != 1:
                    raise RuntimeError('监控数组追加收到未知对象或未持有同步锁')
                self.monitor_arrays[a].append(c)
                self.monitor_events['sdk_callback_added'] += 1
            else:
                raise RuntimeError('监控数组消息超出已核对调用')
            cpu.reg_write(UC_ARM64_REG_PC, caller)
            return
        elif name == '__Block_object_dispose':
            if caller != 0x102a71bc4 or b != 8 or a != cpu.reg_read(UC_ARM64_REG_SP) + 0x30:
                raise RuntimeError('监控 byref 清理超出固定调用模型')
            isa, forwarding, flags, length = struct.unpack('<QQII', cpu.mem_read(a, 24))
            if (isa, forwarding, flags, length) != (0, a, 0x20000000, 32):
                raise RuntimeError('监控 byref 已被复制或布局发生变化')
            # Apple libclosure 对未带 NEEDS_FREE 的栈 byref 不释放内存。
            self.monitor_events['stack_byref_disposed'] += 1
            cpu.reg_write(UC_ARM64_REG_PC, caller)
            return
        else:
            return super().on_instruction(cpu, address, size, context)
        cpu.reg_write(ARGUMENT_REGISTERS[0], result)
        cpu.reg_write(UC_ARM64_REG_PC, caller)



class AppStateProbe(MonitorProbe):
    """继续执行应用状态单例和原生观察者登记，通知仅保存在 guest 模型中。"""

    def __init__(self, data, *args, **kwargs):
        """核对应用状态类及 UIKit 常量的原始绑定，不注册宿主系统观察者。"""
        super().__init__(data, *args, **kwargs)
        self.app_state_class = self.image_classes.get(b'ECAppStateObj')
        if self.app_state_class != 0x10643dce0:
            raise RuntimeError('应用状态类与固定样本不符')
        self.app_state_methods = {}
        metaclass = struct.unpack('<Q', self.cpu.mem_read(self.app_state_class, 8))[0]
        for kind, owner in (('class', metaclass), ('instance', self.app_state_class)):
            ro = struct.unpack('<Q', self.cpu.mem_read(owner + 32, 8))[0] & ~7
            table = struct.unpack('<Q', self.cpu.mem_read(ro + 32, 8))[0]
            width, count = struct.unpack('<II', self.cpu.mem_read(table, 8))
            if width != 24 or count > 8:
                raise RuntimeError('应用状态方法表格式与固定样本不符')
            for index in range(count):
                selector, _, target = struct.unpack('<QQQ', self.cpu.mem_read(table + 8 + 24 * index, 24))
                self.app_state_methods[(kind, self.cstring(selector))] = target
        if (self.app_state_methods.get(('class', b'getInstance')) != 0x102a922a0
                or self.app_state_methods.get(('instance', b'registerAppFGBGObserver')) != 0x102a91c1c
                or ('instance', b'init') in self.app_state_methods):
            raise RuntimeError('应用状态原生实现与固定样本不符')
        bindings = read_bind_targets(data, {self.app_state_class + 8, 0x1062b35a8,
                                            0x1053ba780, 0x1053ba6c8})
        if {row['address']: row['symbol'] for row in bindings} != {
                hex(self.app_state_class + 8): '_OBJC_CLASS_$_NSObject',
                '0x1062b35a8': '_OBJC_CLASS_$_NSNotificationCenter',
                '0x1053ba780': '_UIApplicationWillEnterForegroundNotification',
                '0x1053ba6c8': '_UIApplicationDidEnterBackgroundNotification'}:
            raise RuntimeError('应用状态 Foundation/UIKit 绑定与固定样本不符')
        self.app_state_instances = set()
        self.notification_class, self.notification_center = self.allocate(16), self.allocate(16)
        self.runtime_objects.add(self.notification_center)
        self.cpu.mem_write(0x1062b35a8, struct.pack('<Q', self.notification_class))
        self.notification_names = {}
        for slot, selector in ((0x1053ba780, b'ECNotifyAppFGStatus'), (0x1053ba6c8, b'ECNotifyAppBGStatus')):
            storage, name = self.allocate(8), self.allocate(16)
            self.cpu.mem_write(slot, struct.pack('<Q', storage))
            self.cpu.mem_write(storage, struct.pack('<Q', name))
            self.notification_names[name] = selector
        self.notification_observers = []
        self.initialization_sites = Counter()

    def on_instruction(self, cpu, address, size, context):
        """原生执行两个 once block，建模 NSObject 初始化及有限通知登记。"""
        name = self.imports.get(address)
        caller = cpu.reg_read(UC_ARM64_REG_X30)
        a, b, c, d, e, f = (cpu.reg_read(register) for register in ARGUMENT_REGISTERS)
        if address in INITIALIZATION_SITES:
            self.initialization_sites[INITIALIZATION_SITES[address]] += 1
        if address in self.app_state_methods.values():
            self.monitor_native_entries[hex(address)] += 1
        if name == '_objc_msgSend' and a == self.app_state_class:
            if caller != 0x102a92478 or self.cstring(b) != b'getInstance':
                raise RuntimeError('应用状态单例查询超出固定调用点')
            cpu.reg_write(UC_ARM64_REG_PC, self.app_state_methods[('class', b'getInstance')])
            return
        if name == '_objc_msgSend' and a in self.app_state_instances:
            selector = self.cstring(b)
            if selector == b'init' and caller == 0x102a923f0:
                result = a
            elif selector == b'registerAppFGBGObserver' and caller == 0x102a924b0:
                cpu.reg_write(UC_ARM64_REG_PC, self.app_state_methods[('instance', selector)])
                return
            else:
                raise RuntimeError('应用状态实例消息超出固定调用点')
        elif name == '_objc_retainAutoreleaseReturnValue' and a in self.app_state_instances:
            if caller != 0x102a92478:
                raise RuntimeError('应用状态 ARC 返回调用点发生变化')
            result = a
        elif name == '_objc_alloc' and a == self.app_state_class:
            ro = struct.unpack('<Q', cpu.mem_read(a + 32, 8))[0] & ~7
            if caller != 0x102a923e4 or struct.unpack('<I', cpu.mem_read(ro + 8, 4))[0] != 8:
                raise RuntimeError('应用状态分配大小或调用点发生变化')
            result = self.allocate(8)
            cpu.mem_write(result, struct.pack('<Q', a))
            self.app_state_instances.add(result)
            self.runtime_objects.add(result)
        elif name == '_dispatch_once' and caller in (0x102a92374, 0x102a91d20):
            predicate, invoke = ((0x1068f7500, 0x102a92378) if caller == 0x102a92374
                                 else (0x1068f74f8, 0x102a92188))
            if (a != predicate or self.monitor_once_frame is not None
                    or struct.unpack('<Q', cpu.mem_read(a, 8))[0] != 0
                    or struct.unpack('<Q', cpu.mem_read(b + 16, 8))[0] != invoke):
                raise RuntimeError('应用状态 once 参数与固定样本不符')
            if caller == 0x102a92374 and b != 0x1055312e0:
                raise RuntimeError('应用状态全局 once block 发生变化')
            if caller == 0x102a91d20 and struct.unpack('<Q', cpu.mem_read(b + 32, 8))[0] not in self.app_state_instances:
                raise RuntimeError('应用状态观察者 block 未捕获本次构造的单例')
            self.monitor_once_frame = (a, caller)
            self.monitor_events['once_block_entered'] += 1
            cpu.reg_write(ARGUMENT_REGISTERS[0], b)
            cpu.reg_write(UC_ARM64_REG_X30, self.callback + 0x600)
            cpu.reg_write(UC_ARM64_REG_PC, invoke)
            return
        elif name == '_objc_msgSend' and a == self.notification_class:
            if caller not in (0x102a921fc, 0x102a92254) or self.cstring(b) != b'defaultCenter':
                raise RuntimeError('通知中心查询超出固定调用点')
            result = self.notification_center
        elif name == '_objc_msgSend' and a == self.notification_center:
            expected_selector = self.notification_names.get(e)
            if (caller not in (0x102a92240, 0x102a92284) or self.cstring(b) != b'addObserver:selector:name:object:'
                    or c not in self.app_state_instances or expected_selector is None or f != 0
                    or self.cstring(d) != expected_selector):
                raise RuntimeError('应用状态通知登记超出固定参数')
            self.notification_observers.append(expected_selector.decode('ascii'))
            cpu.reg_write(UC_ARM64_REG_PC, caller)
            return
        elif name == '_snprintf' and caller == 0x102a97a6c:
            if b != 64 or c != 0x1068f763d or self.cstring(c) != b'/.sg%s':
                raise RuntimeError('SDK 路径格式化超出固定调用模型')
            source = struct.unpack('<Q', cpu.mem_read(cpu.reg_read(UC_ARM64_REG_SP), 8))[0]
            if not source:
                raise RuntimeError('SDK 路径格式化收到空字符串参数，需核对其调用方输入')
            raw = b'/.sg' + self.cstring(source)
            cpu.mem_write(a, raw[:b - 1] + b'\0')
            result = len(raw)
            self.monitor_events['sdk_path_formatted'] += 1
        else:
            return super().on_instruction(cpu, address, size, context)
        cpu.reg_write(ARGUMENT_REGISTERS[0], result)
        cpu.reg_write(UC_ARM64_REG_PC, caller)



class QueuePrefixProbe(AppStateProbe):
    """继续原生任务队列构造，工作线程登记后保留为待执行状态。"""

    def __init__(self, data, *args, with_cjson_hooks=False, **kwargs):
        """记录待执行线程，可选按已核对导入执行 cJSON 原生钩子安装。"""
        super().__init__(data, *args, **kwargs)
        self.queue_conditions = set()
        self.deferred_pool_workers = []
        self.pool_worker_owners = []
        self.native_cjson_hooks_installed = False
        self.root_access_checks = []
        self.main_stat_checks = []
        self.missing_directory_open_count = 0
        if with_cjson_hooks:
            bindings = read_bind_targets(data, {DEFAULT_ALLOC, DEFAULT_FREE})
            if {row['address']: row['symbol'] for row in bindings} != {
                    hex(DEFAULT_ALLOC): '_malloc', hex(DEFAULT_FREE): '_free'}:
                raise RuntimeError('cJSON 默认钩子的原始导入绑定与固定样本不符')
            self.cpu.mem_write(DEFAULT_ALLOC, struct.pack('<Q', self.import_addresses['_malloc']))
            self.cpu.mem_write(DEFAULT_FREE, struct.pack('<Q', self.import_addresses['_free']))
            if self.run(INSTALLER_CJSON, (0,)) != 0:
                raise RuntimeError('主线程 cJSON 原生钩子安装未正常返回')
            actual = tuple(struct.unpack('<Q', self.cpu.mem_read(slot, 8))[0] for slot in (SLOT_ALLOC, SLOT_FREE))
            if actual != (self.import_addresses['_malloc'], self.import_addresses['_free']):
                raise RuntimeError('主线程 cJSON 钩子未由安装器写入')
            self.native_cjson_hooks_installed = True

    def on_instruction(self, cpu, address, size, context):
        """仅建模已核对构造器的条件变量初始化与线程创建，不伪造任务完成。"""
        name = self.imports.get(address)
        caller = cpu.reg_read(UC_ARM64_REG_X30)
        a, b, c, d = (cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:4])
        if name == '_pthread_cond_init':
            owner = a - 0x40
            if (caller != 0x102a71f48 or b != 0 or self.allocations.get(owner) != 0x90
                    or a in self.queue_conditions or bytes(cpu.mem_read(a, 40)) != bytes(40)):
                raise RuntimeError('任务队列条件变量初始化超出固定构造器模型')
            self.queue_conditions.add(a)
            self.monitor_events['queue_condition_initialized'] += 1
            result = 0
        elif name == '_pthread_create' and c == 0x102a72008:
            if (caller not in (0x102a71f98, 0x102a71ff0) or b != 0
                    or d + 0x40 not in self.queue_conditions):
                raise RuntimeError('任务队列工作线程参数超出固定构造器模型')
            handles = struct.unpack('<Q', cpu.mem_read(d + 0x70, 8))[0]
            allocated = self.allocations.get(handles)
            if (allocated is None or allocated < 8 or allocated % 8 != 0
                    or not handles <= a <= handles + allocated - 8 or (a - handles) % 8):
                raise RuntimeError('任务队列线程句柄不在原生分配的数组内')
            self.deferred_pool_workers.append({'entry': hex(c), 'executed': False})
            self.pool_worker_owners.append(d)
            cpu.mem_write(a, struct.pack('<Q', len(self.deferred_pool_workers) + 1))
            result = 0
        elif name == '_access':
            path = self.cstring(a)
            child = path.startswith(STATE_ROOT + b'/') and all(
                part not in (b'', b'.', b'..') for part in path[len(STATE_ROOT) + 1:].split(b'/'))
            modes = {0x102a98308: 6, 0x102a980cc: 0, 0x102a980e4: 0}
            if caller not in modes or b != modes[caller] or not (path == STATE_ROOT or child):
                raise RuntimeError('SG 根目录 access 超出本次可读写目录模型')
            exists = path in self.state_dirs or path in self.closed_state_files
            if b != 0 and path in self.closed_state_files:
                raise RuntimeError('SG access 命中状态文件，尚未核对该文件的权限')
            self.root_access_checks.append({'mode': b, 'is_root': path == STATE_ROOT,
                                            'is_root_child': child, 'exists_in_model': exists})
            if exists:
                result = 0
            else:
                if self.errno_slot is None:
                    self.errno_slot = self.allocate(4)
                cpu.mem_write(self.errno_slot, struct.pack('<I', 2))
                result = 0xffffffffffffffff
            self.monitor_events['synthetic_root_access_checked'] += 1
        elif name == '_stat' and a != 0:
            path = self.cstring(a)
            self.main_stat_checks.append({
                'return_address': hex(caller),
                'bytes': len(path), 'is_empty': path == b'',
                'starts_with_root_bytes': path.startswith(STATE_ROOT),
                'within_state_root': path == STATE_ROOT or path.startswith(STATE_ROOT + b'/'),
                'starts_with_slash': path.startswith(b'/'),
            })
            if caller == 0x102a67a44 and b != cpu.reg_read(UC_ARM64_REG_SP) + 0x18:
                raise RuntimeError('主线程状态文件 stat 缓冲区与固定调用点不符')
            child = path.startswith(STATE_ROOT + b'/') and all(
                part not in (b'', b'.', b'..') for part in path[len(STATE_ROOT) + 1:].split(b'/'))
            if path and (not child or path in self.state_dirs or path in self.closed_state_files):
                return super().on_instruction(cpu, address, size, context)
            if not b:
                raise RuntimeError('空路径 stat 缺少结果缓冲区')
            if self.errno_slot is None:
                self.errno_slot = self.allocate(4)
            cpu.mem_write(self.errno_slot, struct.pack('<I', 2))
            result = 0xffffffffffffffff
            self.synthetic_state_path = path if child else None
            self.synthetic_state_stat_calls += 1
            # 缺失路径的 stat 不写输出结构，故可依据已声明文件系统直接处理，不猜未知元数据。
            self.monitor_events['state_stat_enoent'] += 1
        elif name == '_opendir' and caller == 0x102ab02dc:
            path = self.cstring(a)
            child = path.startswith(STATE_ROOT + b'/') and all(
                part not in (b'', b'.', b'..') for part in path[len(STATE_ROOT) + 1:].split(b'/'))
            if not child or path in self.closed_state_files:
                raise RuntimeError('主线程 opendir 超出合成根目录内的缺失目录模型')
            if path in self.state_dirs:
                return super().on_instruction(cpu, address, size, context)
            if self.errno_slot is None:
                self.errno_slot = self.allocate(4)
            cpu.mem_write(self.errno_slot, struct.pack('<I', 2))
            self.missing_directory_open_count += 1
            result = 0
        else:
            return super().on_instruction(cpu, address, size, context)
        cpu.reg_write(ARGUMENT_REGISTERS[0], result)
        cpu.reg_write(UC_ARM64_REG_PC, caller)


def inspect(sample, with_cjson_hooks=False, with_state_root=False, with_embedded_auth=False,
            probe_class=QueuePrefixProbe):
    """对照监控和队列初始化，可显式采用 SG 根目录和样本缺省配置。"""
    created = []

    def create_probe(*args, **kwargs):
        """保留本次唯一探针以便从初始化停止时读取脱敏计数。"""
        probe = probe_class(*args, with_cjson_hooks=with_cjson_hooks, **kwargs)
        created.append(probe)
        return probe

    evidence = inspect_main(sample, True, probe_class=create_probe,
                            with_state_root=with_state_root, with_embedded_auth=with_embedded_auth)
    if len(created) != 1:
        raise RuntimeError('监控初始化对照创建了多个隔离实例')
    probe = created[0]
    evidence['monitor_runtime'] = {
        'native_method_entries': dict(probe.monitor_native_entries),
        'modeled_platform_calls': dict(probe.monitor_events),
        'dispatch_once_incomplete': probe.monitor_once_frame is not None,
        'native_singleton_present': struct.unpack('<Q', probe.cpu.mem_read(0x106900d30, 8))[0] in probe.monitor_instances,
        'initial_array_modeled_empty': True,
        'monitor_array_lengths': [len(items) for items in probe.monitor_arrays.values()],
        'device_monitor_registration_order_observed': False,
    }
    evidence['app_state_runtime'] = {
        'native_singleton_installed': struct.unpack('<Q', probe.cpu.mem_read(0x1069c1288, 8))[0] in probe.app_state_instances,
        'modeled_observer_selectors': probe.notification_observers,
        'notifications_delivered': 0,
    }
    evidence['initialization_sites'] = dict(probe.initialization_sites)
    evidence['queue_prefix_runtime'] = {
        'initialized_conditions': len(probe.queue_conditions),
        'deferred_pool_workers': probe.deferred_pool_workers,
        'tasks_executed': 0,
        'root_access_checks': probe.root_access_checks,
        'main_stat_checks': probe.main_stat_checks,
        'unmodeled_stat_shape': probe.unmodeled_stat_shape,
        'missing_directory_open_count': probe.missing_directory_open_count,
    }
    evidence['cjson_native_hooks_installed'] = probe.native_cjson_hooks_installed
    if with_state_root:
        sdk = struct.unpack('<Q', probe.cpu.mem_read(0x1068f9e78, 8))[0]
        returned = probe.run(0x102a71568, (sdk,))
        pointer = struct.unpack('<Q', probe.cpu.mem_read(returned, 8))[0]
        if probe.cstring(pointer) != STATE_ROOT:
            raise RuntimeError('SDK SG 根目录回调未返回显式配置的合成目录')
        evidence['state_root_callback_matches_fixture'] = True
    return evidence


def main():
    """输出无凭据的主线程监控调用证据，不发送签名请求。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    parser.add_argument('--with-cjson-hooks', action='store_true', help='在隔离前缀执行已验证的 cJSON_InitHooks(NULL)')
    parser.add_argument('--with-state-root', action='store_true', help='提供与既有空目录模型一致的合成 SG 根目录描述符')
    parser.add_argument('--with-embedded-auth', action='store_true', help='采用私有初始化的样本缺省 authCode，内容不输出')
    args = parser.parse_args()
    print(json.dumps(inspect(args.sample, args.with_cjson_hooks, args.with_state_root, args.with_embedded_auth),
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
