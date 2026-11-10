"""把 (1,32,12,0) 路由到真实状态机 0x102ad36bc，记录实际路径上的关键值；只读实验。"""
import argparse
import json
import plistlib
import struct
from unittest.mock import patch
from zipfile import ZipFile

from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X30

import probe_sds_slice as slice_probe
from module_container import parse_container
from probe_native import ARGUMENT_REGISTERS, read_binary
from probe_llc_registration import (DEFAULT_ALLOC, DEFAULT_FREE, HANDLER_LLC, HANDLER_PATH_OBJECT,
                                    INSTALLER_CJSON, LLCInitProbe, SLOT_ALLOC, SLOT_FREE)
from probe_unified_boundary import load_module
from probe_vm import MissingCommand

STATE_MACHINE = 0x102ad36bc
SITES = {
    'ctor_entry': 0x102a71164,
    'initializer_enter': 0x102a64254,
    'reader_enter': 0x102a64520,
    'crash_fn_enter': 0x102a6463c,
    'gate_dispatch': 0x102ab417c,
    'initializer_call': 0x102ab418c,
    'handler_enter': 0x102ab4068,
    'registrar_enter': 0x102a66ca8,
    'state_machine_enter': STATE_MACHINE,
    'ut_dependency_enter': 0x102a93c90,
    'task_submit': 0x102a7232c,
    'config_route_registration': 0x102aea3a4,
    'config_setter_enter': 0x102acd7f8,
    'runtime_byte_write': 0x102ae98a4,
    'runtime_byte_read': 0x102aed1dc,
    'x17_from_x0': 0x102ae9438,
    'x17_from_x11': 0x102ae99f8,
    'index_cmp_0x7a': 0x102ae9c38,
    'table_write': 0x102ae9bd8,
    'arg8_write': 0x102ae9c5c,
    'ctor_call': 0x102aeb30c,
}
LOW, HIGH = min(SITES.values()), max(SITES.values())


class TraceProbe(LLCInitProbe):
    """只在固定站点记录公开寄存器与栈槽值，不改变任何控制流。"""

    def __init__(self, *args, **kwargs):
        """仅记录固定指令站点及指针是否为空，不导出上下文参数。"""
        super().__init__(*args, **kwargs)
        self.execution_timeout_us = 60_000_000
        self.sdk_trace = []
        self.ut_zero_clock = False
        self.zero_tm_ptr = None
        self.paused_workers = False
        self.paused_worker_count = 0
        self.pending_task = None

    def on_instruction(self, cpu, address, size, context):
        """沿原生执行流记录固定站点；寄存器和栈参数只记录空值状态。"""
        if self.imports.get(address) == '_localtime' and cpu.reg_read(UC_ARM64_REG_X30) == 0x102ad3b48:
            pointer = cpu.reg_read(ARGUMENT_REGISTERS[0])
            input_zero = pointer != 0 and struct.unpack('<q', cpu.mem_read(pointer, 8))[0] == 0
            self.sdk_trace.append({'site': 'localtime', 'input_zero': input_zero})
            if self.ut_zero_clock:
                if not input_zero:
                    raise RuntimeError('UTC 零秒负例遇到非零 localtime 输入')
                zone = self.write_string('UTC')
                result = self.allocate(56)
                cpu.mem_write(result, struct.pack('<9i4xqQ', 0, 0, 0, 1, 0, 70, 4, 0, 0, 0, zone))
                self.zero_tm_ptr = result
                cpu.reg_write(ARGUMENT_REGISTERS[0], result)
                cpu.reg_write(UC_ARM64_REG_PC, cpu.reg_read(UC_ARM64_REG_X30))
                return
        if self.imports.get(address) == '_strftime' and cpu.reg_read(UC_ARM64_REG_X30) == 0x102ad3b60 and self.ut_zero_clock:
            a, b, c, d = (cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:4])
            if b != 16 or self.cstring(c) != b'%Y%m%d%H%M%S' or d != self.zero_tm_ptr:
                raise RuntimeError('UTC 零秒负例的 strftime 参数超出固定模型')
            cpu.mem_write(a, b'19700101000000\0')
            self.sdk_trace.append({'site': 'strftime_utc_zero', 'formatted_length': 14})
            cpu.reg_write(ARGUMENT_REGISTERS[0], 14)
            cpu.reg_write(UC_ARM64_REG_PC, cpu.reg_read(UC_ARM64_REG_X30))
            return
        if self.imports.get(address) == '_pthread_cond_init' and cpu.reg_read(UC_ARM64_REG_X30) == 0x102a71f48 and self.ut_zero_clock:
            condition, attributes = (cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:2])
            if condition == 0 or attributes != 0 or bytes(cpu.mem_read(condition, 40)) != bytes(40):
                raise RuntimeError('UT 零标量负例的条件变量参数超出固定模型')
            self.sdk_trace.append({'site': 'pthread_cond_init', 'default_attributes': True})
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, cpu.reg_read(UC_ARM64_REG_X30))
            return
        if self.imports.get(address) == '_pthread_create' and self.paused_workers:
            thread, attributes, entry, argument = (cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:4])
            if (cpu.reg_read(UC_ARM64_REG_X30) not in (0x102a71f98, 0x102a71ff0)
                    or not thread or attributes != 0 or entry != 0x102a72008 or not argument
                    or self.paused_worker_count >= 4):
                raise RuntimeError('暂停线程负例遇到未知 pthread_create 参数')
            self.paused_worker_count += 1
            cpu.mem_write(thread, struct.pack('<Q', self.paused_worker_count))
            self.sdk_trace.append({'site': 'pthread_create_paused', 'worker_entry': hex(entry)})
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, cpu.reg_read(UC_ARM64_REG_X30))
            return
        if LOW <= address <= HIGH:
            record = None
            if address == SITES['ctor_entry']:
                sp = cpu.reg_read(UC_ARM64_REG_SP)
                record = {'site': 'ctor_entry', 'x30': hex(cpu.reg_read(UC_ARM64_REG_X30)),
                          'register_nonzero': [bool(cpu.reg_read(r)) for r in ARGUMENT_REGISTERS],
                          'stack_nonzero': [bool(struct.unpack('<Q', cpu.mem_read(sp + off, 8))[0]) for off in (0, 8, 0x10, 0x18)]}
            elif address == SITES['state_machine_enter']:
                record = {'site': 'state_machine_enter', 'argument_nonzero': bool(cpu.reg_read(ARGUMENT_REGISTERS[0])),
                          'x30': hex(cpu.reg_read(UC_ARM64_REG_X30))}
            elif address == SITES['task_submit']:
                callback = cpu.reg_read(ARGUMENT_REGISTERS[1])
                if self.paused_workers and callback == 0x102b6f508:
                    self.pending_task = (callback, cpu.reg_read(ARGUMENT_REGISTERS[2]))
                record = {'site': 'task_submit', 'callback': hex(callback) if 0x100000000 <= callback < 0x1053b8000 else 'outside_image',
                          'argument_nonzero': bool(cpu.reg_read(ARGUMENT_REGISTERS[2]))}
            elif address in (SITES['runtime_byte_write'], SITES['runtime_byte_read']):
                record = {'site': 'runtime_byte_write' if address == SITES['runtime_byte_write'] else 'runtime_byte_read'}
            elif address in (SITES['initializer_enter'], SITES['reader_enter'], SITES['crash_fn_enter'],
                             SITES['gate_dispatch'], SITES['initializer_call'], SITES['handler_enter'],
                             SITES['registrar_enter'], SITES['ut_dependency_enter'],
                             SITES['config_route_registration'], SITES['config_setter_enter']):
                record = {'site': hex(address), 'argument_nonzero': bool(cpu.reg_read(ARGUMENT_REGISTERS[0])),
                          'x30': hex(cpu.reg_read(UC_ARM64_REG_X30))}
            elif address == SITES['x17_from_x0']:
                record = {'site': 'x17_from_x0', 'source_nonzero': bool(cpu.reg_read(ARGUMENT_REGISTERS[0]))}
            elif address == SITES['x17_from_x11']:
                record = {'site': 'x17_from_x11'}
            elif address == SITES['index_cmp_0x7a']:
                record = {'site': 'index_cmp_0x7a'}
            elif address == SITES['table_write']:
                record = {'site': 'table_write'}
            elif address == SITES['arg8_write']:
                record = {'site': 'arg8_write'}
            elif address == SITES['ctor_call']:
                sp = cpu.reg_read(UC_ARM64_REG_SP)
                record = {'site': 'ctor_call',
                          'stack_nonzero': [bool(struct.unpack('<Q', cpu.mem_read(sp + off, 8))[0]) for off in (0, 8, 0x10)],
                          'register_nonzero': [bool(cpu.reg_read(r)) for r in ARGUMENT_REGISTERS]}
            if record is not None:
                if len(self.sdk_trace) >= 1024:
                    raise RuntimeError('固定站点记录超出上限')
                self.sdk_trace.append(record)
        return super().on_instruction(cpu, address, size, context)


def inspect(sample, ut_init=False, paused_workers=False, direct_task=False):
    """在隔离 IPA 切片中执行固定路由或零标量 UT 负例，输出脱敏站点记录。"""
    data = read_binary(sample)
    with ZipFile(sample) as archive:
        resource = archive.read('Payload/Cainiao4iPhone.app/yw_1222.jpg')
        bundle = plistlib.loads(archive.read('Payload/Cainiao4iPhone.app/Info.plist'))['CFBundleIdentifier']
    created = []

    def create_probe(*args, **kwargs):
        """保存本次隔离探针供后续原生路由实验使用。"""
        probe = TraceProbe(*args, scenario='baseline', **kwargs)
        created.append(probe)
        return probe

    with patch.object(slice_probe, 'SDSCoreProbe', create_probe):
        slice_probe.inspect(data, resource, bundle, with_zlib=True, with_sdk_directory=True, with_sample_appkey=True)
    probe = created[0]
    try:
        sdk_context = probe.sdk_context_from_slice
        if sdk_context is None:
            raise RuntimeError('前置切片未构造 SDK 上下文')
        probe.cpu.mem_write(0x1068f9e78, struct.pack('<Q', sdk_context))
        probe.cpu.mem_write(DEFAULT_ALLOC, struct.pack('<Q', probe.import_addresses['_malloc']))
        probe.cpu.mem_write(DEFAULT_FREE, struct.pack('<Q', probe.import_addresses['_free']))
        if probe.run(INSTALLER_CJSON, (0,)) != 0:
            raise RuntimeError('cJSON_InitHooks 执行状态不符')
        service = probe.run(0x102acd9f0, (0x400, 0x102a73260))
        if not service:
            raise RuntimeError('服务对象构造失败')
        probe.cpu.mem_write(0x1068f5e18, struct.pack('<Q', service))
        _, library_load = load_module(probe, 0x106672500, 65119, 'lvm_minilibc')
        if library_load['load_status'] != 0:
            raise RuntimeError('lvm_minilibc 独立加载失败')
        source_object = probe.run(0x102bac1d8)
        source, length = struct.unpack('<QQ', probe.cpu.mem_read(source_object, 16))
        if (source, length) != (0x1066cb560, 77635):
            raise RuntimeError('核心模块来源回调与固定样本不符')
        _, core_bindings = parse_container(bytes(probe.cpu.mem_read(source, length)), allow_empty_bindings=False)[1:]
        binding = [entry for entry in core_bindings if entry['destIndex'] == 66020622]
        if len(binding) != 1:
            raise RuntimeError('llc_core 命令 66020622 绑定缺失')
        llc_engine, llc_load = load_module(probe, source, length, 'lvm_llc_core')
        if llc_load['load_status'] != 0:
            raise RuntimeError('lvm_llc_core 独立加载失败')
        probe.module_routes[(2, 6, 22, 0)] = (llc_engine, binding[0]['index'], 'lvm_llc_core')
        probe.native_routes[(1, 34, 13, 0)] = HANDLER_LLC
        probe.native_routes[(1, 1, 8, 0)] = HANDLER_PATH_OBJECT
        probe.native_routes[(1, 36, 1, 0)] = 0x102a73328
        # 本轮实验：把 (1,32,12,0) 路由到真实状态机，沿实际路径记录关键值。
        probe.native_routes[(1, 0x20, 0xc, 0)] = STATE_MACHINE
        # (1,30,1,0) 的真实处理函数（注册点 0x102ab6f30）——门控初始化器的前置命令。
        probe.native_routes[(1, 0x1e, 1, 0)] = 0x102ab717c
        if ut_init:
            probe.ut_zero_clock = True
            probe.paused_workers = paused_workers
            # 0x102ade740..0x102adeb34 的同组注册逐项核对；编号 18 的双目标暂不接入。
            probe.native_routes.update({(1, 31, number, 0): handler for number, handler in {
                2: 0x102a81290, 3: 0x102a93c90, 4: 0x102a94154,
                5: 0x102a8143c, 6: 0x102a80df0, 9: 0x102a8133c,
                10: 0x102a815ac, 11: 0x102adcc60, 12: 0x102add2f4,
                13: 0x102adeebc, 14: 0x102add844, 15: 0x102a81524,
            }.items()})
            # 0x102a88e64 将 (1,8,2,0) 注册到真实处理函数 0x102a88f9c。
            probe.native_routes[(1, 8, 2, 0)] = 0x102a88f9c
            # 同一注册函数在 0x102abd610 注册 (1,32,9,0) → 0x102a6ea6c。
            probe.native_routes[(1, 32, 9, 0)] = 0x102a6ea6c
            # 0x102b6f868 将 (7,14,1,0) 注册到真实处理函数 0x102b6f384。
            probe.native_routes[(7, 14, 1, 0)] = 0x102b6f384
            # 0x102a74470 将 (1,8,4,0) 注册到真实处理函数 0x102a74328。
            probe.native_routes[(1, 8, 4, 0)] = 0x102a74328
            # 0x102a744cc 将 (1,8,5,0) 注册到真实任务提交处理函数 0x102a745a4。
            probe.native_routes[(1, 8, 5, 0)] = 0x102a745a4
        boundary = 'returned_to_stop'
        try:
            if ut_init:
                probe.run(0x102a693f0, (0,))
            else:
                probe.run(0x102b9803c, (probe.heap,))
        except MissingCommand as stopped:
            boundary = {'kind': 'uninitialized_command', 'ids': probe.missing_command,
                        'return_address': hex(probe.cpu.reg_read(UC_ARM64_REG_X30))}
        except RuntimeError as stopped:
            pc = probe.cpu.reg_read(UC_ARM64_REG_PC)
            boundary = {'kind': 'runtime_stop', 'pc': hex(pc), 'import': probe.imports.get(pc),
                        'return_address': hex(probe.cpu.reg_read(UC_ARM64_REG_X30))}
        except Exception as stopped:
            boundary = {'kind': type(stopped).__name__,
                        'pc': hex(probe.cpu.reg_read(UC_ARM64_REG_PC)), 'fault': probe.memory_fault}
        task_boundary = None
        if direct_task and isinstance(boundary, dict) and boundary.get('import') == '_pthread_cond_signal' and probe.pending_task is not None:
            callback, argument = probe.pending_task
            try:
                probe.run(callback, (argument,))
                task_boundary = {'kind': 'returned_to_stop'}
            except MissingCommand:
                task_boundary = {'kind': 'uninitialized_command', 'ids': probe.missing_command,
                                 'return_address': hex(probe.cpu.reg_read(UC_ARM64_REG_X30))}
            except RuntimeError:
                pc = probe.cpu.reg_read(UC_ARM64_REG_PC)
                task_boundary = {'kind': 'runtime_stop', 'pc': hex(pc), 'import': probe.imports.get(pc),
                                 'return_address': hex(probe.cpu.reg_read(UC_ARM64_REG_X30))}
            except Exception as stopped:
                task_boundary = {'kind': type(stopped).__name__, 'pc': hex(probe.cpu.reg_read(UC_ARM64_REG_PC)),
                                 'fault': probe.memory_fault}
        context = struct.unpack('<Q', probe.cpu.mem_read(0x1068f9e78, 8))[0]
        state = {'sdk_global_nonzero': bool(context),
                 'sdk_global_is_slice_object': context == probe.sdk_context_from_slice,
                 'sdk_field_a8_nonzero': bool(struct.unpack('<Q', probe.cpu.mem_read(context + 0xa8, 8))[0]) if context else False,
                 'llc_helper_global_nonzero': bool(struct.unpack('<Q', probe.cpu.mem_read(0x1068f1bc0, 8))[0]),
                 'paused_worker_count': probe.paused_worker_count,
                 'runtime_byte_nonzero': bool(probe.cpu.mem_read(0x1068f9ea5, 1)[0])}
        print(json.dumps({'experiment': 'ut_init_zero_scalar_paused_workers' if paused_workers else 'ut_init_zero_scalar' if ut_init else 'llc_router',
                          'boundary': boundary, 'direct_task_boundary': task_boundary,
                          'state': state, 'trace': probe.sdk_trace}, ensure_ascii=False, indent=2))
    finally:
        probe.appkey = None
        probe.pending_task = None
        if probe.candidate is not None:
            probe.candidate[:] = bytes(len(probe.candidate))
            probe.candidate.clear()
        created.clear()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('sample')
    parser.add_argument('--ut-init', action='store_true')
    parser.add_argument('--paused-workers', action='store_true')
    parser.add_argument('--direct-task', action='store_true')
    arguments = parser.parse_args()
    if arguments.paused_workers and not arguments.ut_init:
        parser.error('--paused-workers 仅用于 --ut-init')
    if arguments.direct_task and not arguments.paused_workers:
        parser.error('--direct-task 仅用于 --paused-workers')
    inspect(arguments.sample, arguments.ut_init, arguments.paused_workers, arguments.direct_task)
