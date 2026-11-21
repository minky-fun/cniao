"""定位统一安全因子的真实加载与执行依赖；不返回猜测的平台结果。"""
import argparse
from collections import Counter
import ctypes
import json
import plistlib
import struct
from unittest.mock import patch
from zipfile import ZipFile

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_X21, UC_ARM64_REG_X22, UC_ARM64_REG_X24, UC_ARM64_REG_X27, UC_ARM64_REG_X28, UC_ARM64_REG_X30
import probe_sds_slice as slice_probe
from module_container import parse_container
from parse_bind_targets import read_bind_targets
from probe_native import ARGUMENT_REGISTERS, EXPECTED_SHA256, NativeProbe, read_binary
from probe_signing_boundary import API, SigningBoundaryProbe
from probe_vm import MissingCommand

LIBRARY = (0x106672500, 65119)
UNIFIED = (0x10669a7c8, 34317)
LOADER_ENVIRONMENT = (b'UVM_LD_LIBRARY_PREFIX', b'UVM_LD_LIBRARY_SUFFIX', b'UVM_LD_LIBRARY_EXTENSION', b'UVM_LD_LIBRARY_PATH')
LINK_ONLY = ('fchmod', 'socketpair')


class MissingLinkedFunction(RuntimeError):
    """已提供链接符号地址，但没有提供该函数的执行语义。"""


class UnifiedBoundaryProbe(SigningBoundaryProbe):
    """补齐明确的链接依赖，实际平台调用仍严格中止。"""

    execution_timeout_us = 40000000

    def __init__(self, data, *args, synthetic_class_override=True, **kwargs):
        """核对原始 NSString 绑定，并按实验选项安装有界 Objective-C 对象模型。"""
        self.linked = {}
        self.linked_execution = None
        self.loader_environment_queries = []
        self.extra_imports = Counter()
        self.host_libc = ctypes.CDLL(None)
        super().__init__(data, *args, **kwargs)
        bindings = read_bind_targets(data, {0x1062b3550})
        if (len(bindings) != 1 or bindings[0]['symbol'] != '_OBJC_CLASS_$_NSString'
                or bindings[0]['type'] != 1 or bindings[0]['addend'] != 0):
            raise RuntimeError('字符串类引用的原始 dyld 绑定与固定样本不符')
        self.string_class_binding = bindings[0]
        # 地址由原始 bind 流核对；类对象及消息返回值仍由隔离模型提供。
        self.synthetic_class_override = synthetic_class_override
        self.synthetic_string_receiver = self.allocate(16) if synthetic_class_override else None
        if synthetic_class_override:
            self.cpu.mem_write(0x1062b3550, struct.pack('<Q', self.synthetic_string_receiver))
        self.runtime_objects = set()
        self.one_class = self.image_classes.get(b'One')
        if self.one_class != 0x10643ecf8:
            raise RuntimeError('One 类地址与主程序元数据不符')
        metaclass = struct.unpack('<Q', self.cpu.mem_read(self.one_class, 8))[0]
        ro = struct.unpack('<Q', self.cpu.mem_read(metaclass + 32, 8))[0] & ~7
        methods = struct.unpack('<Q', self.cpu.mem_read(ro + 32, 8))[0]
        entry_size, count = struct.unpack('<II', self.cpu.mem_read(methods, 8))
        if (entry_size, count) != (24, 3):
            raise RuntimeError('One 类方法表格式不符')
        self.one_play = None
        for index in range(count):
            name, _, implementation = struct.unpack('<QQQ', self.cpu.mem_read(methods + 8 + 24 * index, 24))
            if self.cstring(name) == b'play:':
                self.one_play = implementation
        if self.one_play != 0x102b8632c:
            raise RuntimeError('One +play: 实现与主程序元数据不符')
        self.one_selector = None
        self.runtime_calls = Counter()
        self.registration_mode = False
        self.registration_records = []
        self.native_stages = Counter()
        self.secondary_router_callbacks = []
        self.capture_secondary_dispatch = False
        self.secondary_dispatch_input = None
        self.native_handler_input = None
        self.native_handler_address = None
        self.synthetic_unified_request = None
        self.trace_vm_arena_writes = False
        self.tracked_vm_arenas = set()
        self.tracked_vm_register_frames = set()
        self.vm_last_writers = {}
        self.vm_write_counts = Counter()
        self.vm_load_sources = {}
        self.vm_image_copy_sizes = {}
        self.trace_unified_image_init = False
        self.unified_image_word_phases = {}
        self.unified_image_word_writers = Counter()
        if struct.unpack('<Q', self.cpu.mem_read(0x1066a3300, 8))[0] != 0x102b878e4:
            raise RuntimeError('One 原生分发指针与主程序数据不符')

    def on_instruction(self, cpu, address, size, context):
        """只建模已观察的链接环境和 C 函数；未知符号与平台消息不兜底。"""
        if (self.capture_secondary_dispatch and address == self.callback + 4
                and cpu.reg_read(UC_ARM64_REG_X30) == 0x102b9bb88):
            values = [cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:5]]
            if values[:3] != [1, 8, 2] or values[4] != 0 or not self.stack <= values[3] < self.stack + 0x100000:
                raise RuntimeError('次级分发调用约定与固定样本不符')
            self.secondary_dispatch_input = {
                'ids': values[:3],
                'payload_in_synthetic_stack': True,
                'fifth_argument': values[4],
                'return_address': '0x102b9bb88',
            }
            raise MissingCommand('次级分发处理尚未建模')
        # VM 加载器复制模块代码时只记录目标内存区和长度。
        if address == 0x102a5e34c:
            self.vm_image_copy_sizes[cpu.reg_read(UC_ARM64_REG_X28)] = cpu.reg_read(UC_ARM64_REG_X21)
        # 只比较两处已定位源字是否为零，不读取或导出其内容。
        if self.trace_unified_image_init and address in (0x102a5e330, 0x102a5e34c, 0x102a5e358):
            image = cpu.reg_read(ARGUMENT_REGISTERS[0]) if address == 0x102a5e330 else cpu.reg_read(UC_ARM64_REG_X28)
            phase = {0x102a5e330: 'after_alloc', 0x102a5e34c: 'before_copy', 0x102a5e358: 'after_copy'}[address]
            self.unified_image_word_phases[phase] = {
                offset: bytes(cpu.mem_read(image + offset, 8)) == bytes(8)
                for offset in (62712, 62720)
            }
            if address == 0x102a5e330:
                cpu.hook_add(UC_HOOK_MEM_WRITE, self.on_unified_image_write,
                             begin=image + 62712, end=image + 62727)
        # VM 新分配内存区时，只监测末尾固定窗口的写入地址。
        if self.trace_vm_arena_writes and address == 0x102a53414:
            self.track_vm_arena(cpu, cpu.reg_read(ARGUMENT_REGISTERS[0]))
        if self.trace_vm_arena_writes and address == 0x102a5346c:
            self.track_vm_register_frame(cpu, cpu.reg_read(ARGUMENT_REGISTERS[0]))
        # VM 八字节加载前保存有效地址与目标虚拟寄存器的对应关系，不读取内容。
        if self.trace_vm_arena_writes and address == 0x102a2ba18:
            vm_pc = cpu.reg_read(UC_ARM64_REG_X27)
            destination_index = bytes(cpu.mem_read(vm_pc + 7, 1))[0]
            destination_slot = cpu.reg_read(UC_ARM64_REG_X24) + destination_index * 8
            base = cpu.reg_read(ARGUMENT_REGISTERS[1])
            displacement = cpu.reg_read(ARGUMENT_REGISTERS[2])
            self.vm_load_sources[destination_slot] = (base, displacement, base + displacement)
        # 只记录原生处理器首两个数值字段，不导出输入指针或字符串。
        if address == 0x102ba9304:
            argument = cpu.reg_read(ARGUMENT_REGISTERS[0])
            self.native_handler_address = argument
            first, second, third = struct.unpack('<QI4xI', cpu.mem_read(argument, 20))
            allocation = next((start for start, length in self.allocations.items()
                               if start <= argument < start + length), None)
            self.native_handler_input = {
                'first_small_value': first if first <= 3 else None,
                'second_small_value': second,
                'third_small_value': third,
                'is_outer_request': argument == self.synthetic_unified_request,
                'in_synthetic_stack': self.stack <= argument < self.stack + 0x100000,
                'allocation_origin': hex(self.allocation_origins[allocation]) if allocation is not None else None,
                'allocation_offset': argument - allocation if allocation is not None else None,
                'allocation_bytes': self.allocations[allocation] if allocation is not None else None,
            }
        # 次级路由调用入口的 x0 是上下文指针；只报告是否为空和小整数参数。
        if address == 0x102b9ba44:
            first, second = (cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:2])
            self.secondary_router_callbacks.append({
                'context_is_null': first == 0,
                'second_small_value': second if second <= 0xffffffff else None,
                'caller': hex(cpu.reg_read(UC_ARM64_REG_X30)),
            })
        if self.registration_mode and address == self.callback:
            command = tuple(cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:4])
            target = cpu.reg_read(ARGUMENT_REGISTERS[4])
            if command[:2] != (2, 23) or command[3] != 0 or not 0x102000000 <= target < 0x104000000:
                raise RuntimeError('One 原生路由注册超出固定样本')
            self.registration_records.append((command, target))
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, cpu.reg_read(UC_ARM64_REG_X30))
            return
        if address in (self.one_play, 0x102b878e4, 0x102b879a0):
            self.native_stages[hex(address)] += 1
        if self.callback + 0x500 <= address < self.callback + 0x508:
            for symbol, pointer in self.linked.items():
                if address == pointer:
                    self.linked_execution = symbol
                    raise MissingLinkedFunction('链接占位符没有执行实现')
        if address == 0x102a598ec:
            symbol = self.cstring(cpu.reg_read(ARGUMENT_REGISTERS[1])).decode('ascii')
            if symbol in LINK_ONLY and '_' + symbol not in self.import_addresses:
                if getattr(self.host_libc, symbol, None) is None:
                    raise RuntimeError('Darwin 宿主没有对应的链接符号')
                pointer = self.linked.setdefault(symbol, self.callback + 0x500 + len(self.linked) * 4)
                cpu.reg_write(ARGUMENT_REGISTERS[0], pointer)
                cpu.reg_write(UC_ARM64_REG_PC, cpu.reg_read(UC_ARM64_REG_X30))
                return
        name = self.imports.get(address)
        if name in ('_objc_msgSend', '_NSClassFromString', '_NSSelectorFromString', '_objc_retain', '_objc_release', '_objc_retainAutorelease', '_objc_retainAutoreleasedReturnValue', '_objc_autoreleaseReturnValue'):
            a, b, c = (cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:3])
            return_address = cpu.reg_read(UC_ARM64_REG_X30)
            result = None
            if name == '_objc_msgSend' and a == self.synthetic_string_receiver and return_address in (0x102b9abe8, 0x102b9ac1c) and self.cstring(b) == b'stringWithUTF8String:':
                raw = self.cstring(c)
                if (return_address, raw) not in ((0x102b9abe8, b'One'), (0x102b9ac1c, b'play:')):
                    raise RuntimeError('合成字符串接收对象的输入超出原生常量')
                result = self.allocate(32)
                cpu.mem_write(result + 16, struct.pack('<QQ', c, len(raw)))
                self.runtime_objects.add(result)
            elif name == '_NSClassFromString' and return_address == 0x102b9abf8:
                if a not in self.runtime_objects:
                    raise RuntimeError('One 类查询收到未知字符串对象：' + hex(a))
                if struct.unpack('<QQ', cpu.mem_read(a + 16, 16)) != (0x1068fe6b7, 3):
                    raise RuntimeError('One 类查询参数与原生字符串不符')
                result = self.one_class
            elif name == '_NSSelectorFromString' and return_address == 0x102b9ac2c:
                if a not in self.runtime_objects or struct.unpack('<QQ', cpu.mem_read(a + 16, 16)) != (0x1068fe6b0, 5):
                    raise RuntimeError('play: 选择子查询参数与原生字符串不符')
                self.one_selector = 0x1068fe6b0
                result = self.one_selector
            elif name == '_objc_msgSend' and a == self.one_class and c == self.one_selector and self.one_selector is not None:
                selector = self.cstring(b)
                if return_address == 0x102b9ac4c and selector == b'respondsToSelector:':
                    result = 1
                elif return_address == 0x102b9ac64 and selector == b'methodForSelector:':
                    result = self.one_play
            elif name in ('_objc_retain', '_objc_release', '_objc_retainAutorelease', '_objc_retainAutoreleasedReturnValue', '_objc_autoreleaseReturnValue') and a in self.runtime_objects:
                result = a
            if result is not None:
                self.runtime_calls[name] += 1
                cpu.reg_write(ARGUMENT_REGISTERS[0], result)
                cpu.reg_write(UC_ARM64_REG_PC, return_address)
                return
        if name not in ('_getenv', '_strncpy'):
            super().on_instruction(cpu, address, size, context)
            return
        a, b, c = (cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:3])
        if name == '_getenv':
            variable = self.cstring(a)
            if variable not in LOADER_ENVIRONMENT:
                raise RuntimeError('库搜索环境变量不在明确模型内')
            # 显式空的 guest 搜索环境；不读取或复制用户的宿主环境变量。
            self.loader_environment_queries.append(variable.decode('ascii'))
            result = 0
        elif name == '_strncpy':
            if c > 16384:
                raise RuntimeError('诊断字符串复制超出有界模型')
            if c:
                raw = bytearray()
                for index in range(c):
                    value = bytes(cpu.mem_read(b + index, 1))
                    if len(value) != 1:
                        raise RuntimeError('诊断字符串读取不完整')
                    if value == b'\0':
                        break
                    raw.extend(value)
                cpu.mem_write(a, bytes(raw) + bytes(c - len(raw)))
            result = a
        self.extra_imports[name] += 1
        cpu.reg_write(ARGUMENT_REGISTERS[0], result)
        cpu.reg_write(UC_ARM64_REG_PC, cpu.reg_read(UC_ARM64_REG_X30))

    def track_vm_arena(self, cpu, arena):
        """只为已识别的 0x40000 字节 VM 内存区末尾安装定点写入钩子。"""
        if arena in self.tracked_vm_arenas or not arena:
            return
        if self.allocations.get(arena) != 0x40000 or self.allocation_origins.get(arena) != 0x102a53414:
            raise RuntimeError('VM 内存区来源与固定样本不符')
        self.tracked_vm_arenas.add(arena)
        cpu.hook_add(UC_HOOK_MEM_WRITE, self.on_vm_arena_write,
                     begin=arena + 0x3f000, end=arena + 0x3ffff)

    def track_vm_register_frame(self, cpu, frame):
        """监测已识别的 VM 寄存器帧，不记录寄存器值。"""
        if frame in self.tracked_vm_register_frames or not frame:
            return
        if self.allocations.get(frame) != 0x248 or self.allocation_origins.get(frame) != 0x102a5346c:
            raise RuntimeError('VM 寄存器帧来源与固定样本不符')
        self.tracked_vm_register_frames.add(frame)
        cpu.hook_add(UC_HOOK_MEM_WRITE, self.on_vm_arena_write,
                     begin=frame + 8, end=frame + 0x247)

    def on_vm_arena_write(self, cpu, access, address, size, value, context):
        """仅记最后原生指令、VM 指令指针、虚拟源槽和次数，不保留写入值。"""
        native_pc = cpu.reg_read(UC_ARM64_REG_PC)
        vm_pc = cpu.reg_read(UC_ARM64_REG_X27)
        source_slot = None
        if native_pc == 0x102a2bb64:
            source_index = bytes(cpu.mem_read(vm_pc + 5, 1))[0]
            source_slot = cpu.reg_read(UC_ARM64_REG_X24) + source_index * 8
        writer = (native_pc, vm_pc, source_slot)
        for position in range(address, address + size):
            self.vm_last_writers[position] = writer
            self.vm_write_counts[position] += 1

    def on_unified_image_write(self, cpu, access, address, size, value, context):
        """只统计加载阶段两处固定源字的原生写入指令。"""
        if self.trace_unified_image_init:
            self.unified_image_word_writers[hex(cpu.reg_read(UC_ARM64_REG_PC))] += 1


def verify_native_route(data):
    """执行注册片段，核对 (2,23,1,0) 的真实处理地址，不调用处理器。"""
    probe = NativeProbe(data)
    probe.cpu.mem_write(probe.heap + 0x200, struct.pack('<Q', probe.heap))
    probe.cpu.reg_write(UC_ARM64_REG_X22, probe.heap)
    probe.run(0x102ba9958, stop=0x102ba9984)
    if len(probe.records) != 1:
        raise RuntimeError('统一安全原生路由注册次数不符')
    record = probe.records[0]
    if record['ids'] != [2, 23, 1, 0] or record['argument4'] != '0x102ba9304' or record['return_address'] != '0x102ba9984':
        raise RuntimeError('统一安全原生路由与指令证据不符')
    return {'ids': record['ids'], 'target': record['argument4'], 'registration_callsite': '0x102ba9980', 'synthetic_registration_table_only': True}


def load_module(probe, source, size, bizid):
    """在已校验主程序中读取完整容器，按实际模块名称加载原生引擎。"""
    raw = bytes(probe.cpu.mem_read(source, size))
    code, metadata, bindings = parse_container(raw, allow_empty_bindings=bizid == 'lvm_minilibc')
    if metadata['basic']['bizid'] != bizid:
        raise RuntimeError('模块名称与固定来源不符')
    if bizid == 'lvm_minilibc' and bindings:
        raise RuntimeError('库模块不应包含业务命令')
    if bizid == 'lvm_unifiedsec' and [item for item in bindings if item['destIndex'] == 66070102] != [{'index': 1, 'destIndex': 66070102}]:
        raise RuntimeError('统一安全导出映射不符')
    engine = probe.run(0x102a52988, (0,))
    if not engine:
        raise RuntimeError('模块引擎构造失败')
    blob = probe.allocate(len(code))
    probe.cpu.mem_write(blob, code)
    status = probe.run(0x102a516ac, (engine, blob, len(code)))
    return engine, {'bizid': bizid, 'source': hex(source), 'container_bytes': size, 'bytecode_bytes': len(code), 'business_bindings': len(bindings), 'load_status': status}


def verify_initializer_route(data):
    """以原始登记片段确认完整初始化入口首先需要的处理器地址。"""
    probe = NativeProbe(data)
    probe.run(0x102ab6f24, stop=0x102ab6f50)
    if len(probe.records) != 1:
        raise RuntimeError('初始化路由登记次数不符')
    record = probe.records[0]
    if record['ids'] != [1, 30, 1, 0] or record['argument4'] != '0x102ab717c':
        raise RuntimeError('初始化路由登记内容与固定样本不符')
    return {'ids': record['ids'], 'handler': record['argument4'],
            'registration_callsite': '0x102ab6f4c', 'synthetic_registration_table': True}


def inspect(sample, with_native_route=True, use_wua=0, env=0, with_secondary_router_prefix=False,
            synthetic_class_override=True, with_full_initializer_prefix=False):
    """对照依赖加载、次级路由、完整初始化入口前缀及有界类对象模型。"""
    if use_wua not in (0, 1):
        raise ValueError('useWua 试验值只能是 0 或 1')
    if env not in (0, 1, 2):
        raise ValueError('env 试验值只能是 0、1 或 2')
    if with_full_initializer_prefix and (not with_secondary_router_prefix or not with_native_route):
        raise ValueError('完整初始化入口前缀需要次级路由及原生登记对照')
    data = read_binary(sample)
    route = verify_native_route(data)
    with ZipFile(sample) as archive:
        resource = archive.read('Payload/Cainiao4iPhone.app/yw_1222.jpg')
        bundle = plistlib.loads(archive.read('Payload/Cainiao4iPhone.app/Info.plist'))['CFBundleIdentifier']
    created = []
    if with_secondary_router_prefix:
        from probe_unified_router_init import RouterInitProbe
        probe_class = RouterInitProbe
    else:
        probe_class = UnifiedBoundaryProbe

    def create_probe(*args, **kwargs):
        """保留本轮探针以继续加载依赖，不保存 guest 内存到磁盘。"""
        probe = probe_class(*args, scenario='baseline', synthetic_class_override=synthetic_class_override, **kwargs)
        created.append(probe)
        return probe

    try:
        with patch.object(slice_probe, 'SDSCoreProbe', create_probe):
            slice_probe.inspect(data, resource, bundle, with_zlib=True, with_sdk_directory=True, with_sample_appkey=True)
        if len(created) != 1:
            raise RuntimeError('统一安全实验探针数不符')
        probe = created[0]
        secondary_router_prefix = None
        if with_secondary_router_prefix:
            try:
                probe.run(0x102b9803c, (probe.heap,))
            except MissingCommand:
                pass
            else:
                raise RuntimeError('次级路由前缀边界变化')
            prefix_records = list(probe.registration_records)
            if (len(prefix_records) != 22 or probe.missing_command != [1, 34, 13, 0]
                    or struct.unpack('<Q', probe.cpu.mem_read(0x1068fe200, 8))[0] != probe.heap):
                raise RuntimeError('次级路由前缀与固定样本证据不符')
            secondary_router_prefix = {
                'native_entry': '0x102b9803c',
                'registrations_before_module_boundary': len(prefix_records),
                'next_uninitialized_command': probe.missing_command,
                'installed_by_native_code': True,
                'synthetic_registration_callbacks': True,
            }
            probe.registration_records.clear()
            probe.missing_command = None
            probe.capture_secondary_dispatch = True
        failed_engine, missing = load_module(probe, *UNIFIED, 'lvm_unifiedsec')
        context = struct.unpack('<Q', probe.cpu.mem_read(failed_engine, 8))[0]
        diagnostic = struct.unpack('<II', probe.cpu.mem_read(context + 0x58, 8))
        if missing['load_status'] != 42 or diagnostic != (42, 2) or probe.cstring(context + 0x60) != b'lvm_minilibc':
            raise RuntimeError('缺库负例没有到达预期依赖边界')
        missing.update(diagnostic_fields=list(diagnostic), missing_library='lvm_minilibc')
        _, library = load_module(probe, *LIBRARY, 'lvm_minilibc')
        before_unified_load = set(probe.allocations)
        probe.trace_unified_image_init = True
        engine, loaded = load_module(probe, *UNIFIED, 'lvm_unifiedsec')
        probe.trace_unified_image_init = False
        unified_load_allocations = set(probe.allocations) - before_unified_load
        unified_image = [arena for arena in unified_load_allocations
                         if probe.allocations[arena] == 299848 and probe.allocation_origins[arena] == 0x102a5e330]
        if len(unified_image) != 1:
            raise RuntimeError('Unified VM 内存区与固定样本不符')
        unified_image = unified_image[0]
        unified_words_before_run = {
            offset: bytes(probe.cpu.mem_read(unified_image + offset, 8)) == bytes(8)
            for offset in (62712, 62720)
        }
        if library['load_status'] or loaded['load_status']:
            raise RuntimeError('补齐库后仍未完成原生模块加载')
        initializer_prefix = None
        if with_full_initializer_prefix:
            # 从函数入口建立自己的栈帧；缺失命令立即停止，不模拟其成功。
            try:
                probe.run(0x102ba97b0)
            except MissingCommand:
                caller = probe.cpu.reg_read(UC_ARM64_REG_X30)
                payload = probe.cpu.reg_read(ARGUMENT_REGISTERS[4])
                if probe.missing_command != [1, 30, 1, 0] or caller != 0x102ba9920:
                    raise RuntimeError('完整初始化入口的首个依赖与固定样本不符')
                initializer_prefix = {
                    'native_entry': '0x102ba97b0',
                    'first_missing_command': list(probe.missing_command),
                    'return_address': hex(caller),
                    'payload_in_synthetic_stack': probe.stack <= payload < probe.stack + 0x100000,
                    'registration_stage_reached': False,
                    'gate_flag_at_stop': bytes(probe.cpu.mem_read(0x1069c15b8, 1))[0],
                    'resumed_after_missing_command': False,
                }
                probe.missing_command = None
            else:
                raise RuntimeError('完整初始化入口意外完成，需重新核对依赖')
            initializer_route = verify_initializer_route(data)
            probe.native_routes[tuple(initializer_route['ids'])] = int(initializer_route['handler'], 16)
            # 隔离对照显式接入已核对路由；真实 App 的登记时机尚未观测。
            probe.registration_mode = True
            try:
                probe.run(0x102ba97b0)
            except MissingCommand:
                initializer_prefix['with_verified_route'] = {
                    'route': initializer_route,
                    'next_missing_command': list(probe.missing_command),
                    'return_address': hex(probe.cpu.reg_read(UC_ARM64_REG_X30)),
                    'one_registrations': len(probe.registration_records),
                    'gate_flag_at_stop': bytes(probe.cpu.mem_read(0x1069c15b8, 1))[0],
                    'complete_initialization': False,
                }
                probe.missing_command = None
            else:
                raise RuntimeError('接入首项路由后初始化意外完成，需重新核对依赖')
            finally:
                probe.registration_mode = False
        if with_native_route:
            if not with_full_initializer_prefix:
                probe.cpu.mem_write(probe.heap + 0x200, struct.pack('<Q', probe.heap))
                probe.cpu.reg_write(UC_ARM64_REG_X22, probe.heap)
                probe.registration_mode = True
                try:
                    probe.run(0x102ba9958, stop=0x102ba9bc4)
                finally:
                    probe.registration_mode = False
            routes = dict(probe.registration_records)
            if len(routes) != 15 or routes.get((2, 23, 1, 0)) != 0x102ba9304 or routes.get((2, 23, 18, 0)) != 0x102ba96b0 or struct.unpack('<Q', probe.cpu.mem_read(0x1068fdff0, 8))[0] != probe.heap:
                raise RuntimeError('One 注册或分发表安装与原生代码不符')
            probe.native_routes.update(routes)
        if not probe.signing_engine:
            raise RuntimeError('尚无已验证的普通签名引擎')
        probe.module_routes[(1, 4, 1, 0)] = (probe.signing_engine, 3, 'lvm_sig')
        request, outputs, public_arguments, error, arguments, result = (probe.allocate(size) for size in (216, 48, 16, 8, 16, 8))
        probe.synthetic_unified_request = request
        probe.cpu.mem_write(request, bytes(216))
        probe.cpu.mem_write(outputs, bytes(48))
        probe.cpu.mem_write(request + 0x30, struct.pack('<Q', use_wua))
        probe.cpu.mem_write(request + 0x38, struct.pack('<I', env))
        # 公开样本不含 x-page-url；原生单键字典及编码规则推得 pageId=。
        fields = ((0, probe.appkey), (0x18, probe.fixture_input('security-factors')), (0x40, API), (0x58, 'pageId='))
        for offset, text in fields:
            probe.cpu.mem_write(request + offset, struct.pack('<QI', probe.write_string(text), len(text.encode('utf8'))))
        probe.cpu.mem_write(public_arguments, struct.pack('<QQ', request, outputs))
        probe.cpu.mem_write(arguments, struct.pack('<QQ', public_arguments, error))
        probe.trace_vm_arena_writes = True
        # 两处已定位的 Unified 加载源字只做定点写入观测，不改变其内容。
        probe.cpu.hook_add(UC_HOOK_MEM_WRITE, probe.on_vm_arena_write,
                           begin=unified_image + 62712, end=unified_image + 62727)
        for arena, origin in probe.allocation_origins.items():
            if origin == 0x102a53414:
                probe.track_vm_arena(probe.cpu, arena)
            elif origin == 0x102a5346c:
                probe.track_vm_register_frame(probe.cpu, arena)
        before = len(probe.observed_commands)
        status = None
        boundary = None
        try:
            status = probe.run(0x102a518ec, (engine, 1, arguments, 2, result))
            boundary = {'kind': 'vm_returned', 'result_is_one': struct.unpack('<Q', probe.cpu.mem_read(result, 8))[0] == 1}
        except MissingCommand:
            if probe.secondary_dispatch_input is not None:
                boundary = {'kind': 'secondary_dispatch_unmodeled', **probe.secondary_dispatch_input}
            else:
                boundary = {'kind': 'uninitialized_command', 'ids': probe.missing_command}
        except MissingLinkedFunction:
            boundary = {'kind': 'unimplemented_linked_function', 'symbol': probe.linked_execution}
        except slice_probe.UcError as stopped:
            if probe.memory_fault is None:
                raise
            boundary = {'kind': 'unmapped_memory', 'error': str(stopped), 'fault': probe.memory_fault, 'return_address': hex(probe.cpu.reg_read(UC_ARM64_REG_X30))}
        except RuntimeError as stopped:
            pc = probe.cpu.reg_read(UC_ARM64_REG_PC)
            if str(stopped) == '类查询超出已验证的主程序类' and probe.imports.get(pc) == '_NSClassFromString':
                queried = probe.cpu.reg_read(ARGUMENT_REGISTERS[0])
                string_pointer, length = struct.unpack('<QQ', probe.cpu.mem_read(queried + 16, 16))
                boundary = {'kind': 'unmodeled_class_query', 'native_pc': hex(pc), 'return_address': hex(probe.cpu.reg_read(UC_ARM64_REG_X30)), 'string_length': length, 'is_one': probe.cstring(string_pointer) == b'One'}
            else:
                if str(stopped) != '消息超出主程序包标识的明确模型' or probe.imports.get(pc) != '_objc_msgSend':
                    raise
                selector = probe.cstring(probe.cpu.reg_read(ARGUMENT_REGISTERS[1]))
                if not selector or any(value not in b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_:' for value in selector) or len(selector) > 100:
                    raise RuntimeError('不能安全导出平台选择子名称') from None
                boundary = {'kind': 'unsupported_objc_message', 'native_pc': hex(pc), 'return_address': hex(probe.cpu.reg_read(UC_ARM64_REG_X30)), 'selector': selector.decode('ascii')}
        slots = [index for index in range(6) if struct.unpack('<Q', probe.cpu.mem_read(outputs + 8 * index, 8))[0]]
        vm_field_writers = None
        if probe.native_handler_address is not None:
            # 把 VM 指令指针压成其所在内存区的相对偏移，避免导出堆地址。
            vm_field_writers = []
            for offset in (0, 8, 16):
                position = probe.native_handler_address + offset
                writer = probe.vm_last_writers.get(position)
                arena = next((start for start, length in probe.allocations.items()
                              if writer is not None and start <= writer[1] < start + length), None)
                source_arena = next((start for start, length in probe.allocations.items()
                                     if writer is not None and writer[2] is not None
                                     and start <= writer[2] < start + length), None)
                source_writer = probe.vm_last_writers.get(writer[2]) if writer is not None and writer[2] is not None else None
                source_writer_arena = next((start for start, length in probe.allocations.items()
                                            if source_writer is not None and start <= source_writer[1] < start + length), None)
                load = probe.vm_load_sources.get(writer[2]) if source_writer is not None and source_writer[0] == 0x102a2ba1c else None
                load_target_arena = next((start for start, length in probe.allocations.items()
                                          if load is not None and start <= load[2] < start + length), None)
                sdk_context = struct.unpack('<Q', probe.cpu.mem_read(0x1068f9e78, 8))[0]
                vm_field_writers.append({
                    'field_offset': offset,
                    'last_writer': hex(writer[0]) if writer is not None else None,
                    'vm_instruction_allocation_origin': hex(probe.allocation_origins[arena]) if arena is not None else None,
                    'vm_instruction_allocation_offset': writer[1] - arena if arena is not None else None,
                    'vm_instruction_allocation_bytes': probe.allocations[arena] if arena is not None else None,
                    'allocated_during_unified_load': arena in unified_load_allocations if arena is not None else None,
                    'source_register_allocation_origin': hex(probe.allocation_origins[source_arena]) if source_arena is not None else None,
                    'source_register_allocation_offset': writer[2] - source_arena if source_arena is not None else None,
                    'source_register_last_writer': hex(source_writer[0]) if source_writer is not None else None,
                    'source_register_vm_instruction_allocation_offset': source_writer[1] - source_writer_arena
                    if source_writer_arena is not None else None,
                    'source_register_write_count': probe.vm_write_counts[writer[2]]
                    if writer is not None and writer[2] is not None else None,
                    'source_load_target_allocation_origin': hex(probe.allocation_origins[load_target_arena])
                    if load_target_arena is not None else None,
                    'source_load_target_allocation_offset': load[2] - load_target_arena
                    if load_target_arena is not None else None,
                    'source_load_target_sdk_context_offset': load[2] - sdk_context
                    if load is not None and sdk_context <= load[2] < sdk_context + 0x200 else None,
                    'source_load_target_image_address': hex(load[2])
                    if load is not None and 0x100000000 <= load[2] < 0x107000000 else None,
                    'source_load_target_zero_before_run': unified_words_before_run.get(load[2] - unified_image)
                    if load is not None else None,
                    'source_load_target_write_count_during_run': probe.vm_write_counts[load[2]]
                    if load is not None else None,
                    'write_count': probe.vm_write_counts[position],
                })
        return {
            'binary_sha256': EXPECTED_SHA256,
            'scope': 'native Unified dependency and raw-ABI synthetic execution boundary; not the Objective-C wrapper, portable signer, or server validation',
            'synthetic_class_reference_override': synthetic_class_override,
            'class_reference_binding': probe.string_class_binding,
            'without_library': missing, 'library': library, 'with_library': loaded,
            'native_route': {**route, 'enabled': with_native_route},
            'secondary_router_prefix': secondary_router_prefix,
            'full_initializer_prefix': initializer_prefix,
            'one_runtime_registration': {
                'handler_count': len(probe.registration_records),
                'selected_handler': hex(dict(probe.registration_records)[(2, 23, 18, 0)]) if with_native_route else None,
                'registration_path_executed': with_native_route,
                'synthetic_callback_table': with_native_route,
                'router_installed': struct.unpack('<Q', probe.cpu.mem_read(0x1068fdff0, 8))[0] == probe.heap,
                'gate_flag_at_stop': bytes(probe.cpu.mem_read(0x1069c15b8, 1))[0],
                'secondary_error_router_at_stop': hex(struct.unpack('<Q', probe.cpu.mem_read(0x1068fe200, 8))[0]),
            },
            'raw_abi': {'request_bytes': 216, 'output_slots': 6, 'input_mode': 'security-factors', 'input_fields': 22, 'use_wua': use_wua, 'env': env, 'env_is_experimental': True, 'api_offset': '0x40', 'assembled_extend_offset': '0x58', 'assembled_extend_modeled': True, 'assembled_extend_fixture': 'pageId= from absent x-page-url', 'auth_code_offset': '0x70', 'optional_fields': 'zero pointer slots; no device values guessed', 'objc_wrapper_conformance_verified': False},
            'execution': {'vm_status': status, 'boundary': boundary, 'nonzero_output_slots': slots, 'error_slot_at_stop': struct.unpack('<I', probe.cpu.mem_read(error, 4))[0], 'error_slot_is_final': False, 'observed_commands': probe.observed_commands[before:]},
            'link_only_symbols': sorted(probe.linked), 'link_only_execution': probe.linked_execution,
            'loader_environment_queries': probe.loader_environment_queries,
            'extra_import_calls': dict(probe.extra_imports),
            'bounded_objc_calls': dict(probe.runtime_calls),
            'native_stages': dict(probe.native_stages),
            'native_handler_input': probe.native_handler_input,
            'unified_image_copy_bytes': probe.vm_image_copy_sizes.get(unified_image),
            'unified_image_word_zero_phases': {
                **probe.unified_image_word_phases,
                'after_load': unified_words_before_run,
            },
            'unified_image_load_writers': dict(probe.unified_image_word_writers),
            'vm_field_writers': vm_field_writers,
            'secondary_router_callbacks': probe.secondary_router_callbacks,
            'execution_limits': {'timeout_per_run_us': probe.execution_timeout_us, 'instruction_limit_per_run': probe.instruction_limit},
            'synthetic_dependencies': ['explicit nonzero clock and UTC timezone', 'empty synthetic SDK state directory', 'single-thread locks/TLS and deferred frees', 'limited Objective-C bundle model', 'four loader environment variables explicitly unset without reading host environment', 'fchmod/socketpair link-only slots trap if executed'],
            'monitor_calls_with_omitted_side_effects': probe.omitted_monitor_calls,
            'private_values_exported': False, 'network_requests_sent': 0,
            'sdk_initialization_complete': False, 'complete_portable_signer': False,
            'server_verified': False, 'iphone_verified': False,
        }
    finally:
        for probe in created:
            probe.appkey = None
            if probe.candidate is not None:
                probe.candidate[:] = bytes(len(probe.candidate))
                probe.candidate.clear()
        created.clear()


def main():
    """仅输出依赖名称、地址、状态码和调用编号，不输出安全因子或原始参数。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    parser.add_argument('--without-native-route', action='store_true', help='保留 (2,23,1,0) 缺失路由作为对照')
    parser.add_argument('--use-wua', type=int, choices=(0, 1), default=0, help='仅比较合成 useWua=0/1 的离线边界')
    parser.add_argument('--env', type=int, choices=(0, 1, 2), default=0, help='仅比较合成 env=0/1/2 的离线边界')
    parser.add_argument('--with-secondary-router-prefix', action='store_true', help='先执行原生次级路由安装前缀，停在 LLC 模块登记边界')
    parser.add_argument('--without-synthetic-class-override', action='store_true', help='保留类引用槽未绑定状态，观察首个 Objective-C 消息边界')
    parser.add_argument('--with-full-initializer-prefix', action='store_true', help='从完整 One 初始化入口核对首项路由及后续依赖，需要次级路由前缀')
    args = parser.parse_args()
    print(json.dumps(inspect(args.sample, not args.without_native_route, args.use_wua, args.env,
                             args.with_secondary_router_prefix, not args.without_synthetic_class_override,
                             args.with_full_initializer_prefix),
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
