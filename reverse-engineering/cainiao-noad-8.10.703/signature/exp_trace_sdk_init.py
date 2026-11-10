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
        self.sdk_trace = []

    def on_instruction(self, cpu, address, size, context):
        """沿原生执行流记录固定站点；寄存器和栈参数只记录空值状态。"""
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
            elif address in (SITES['initializer_enter'], SITES['reader_enter'], SITES['crash_fn_enter'],
                             SITES['gate_dispatch'], SITES['initializer_call'], SITES['handler_enter'], SITES['registrar_enter']):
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


def inspect(sample):
    """在隔离 IPA 切片中执行固定路由实验并输出脱敏站点记录。"""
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
        boundary = 'returned_to_stop'
        try:
            probe.run(0x102b9803c, (probe.heap,))
        except MissingCommand as stopped:
            boundary = {'kind': 'uninitialized_command', 'ids': probe.missing_command,
                        'return_address': hex(probe.cpu.reg_read(UC_ARM64_REG_X30))}
        except RuntimeError as stopped:
            boundary = {'kind': 'runtime_stop', 'pc': hex(probe.cpu.reg_read(UC_ARM64_REG_PC))}
        except Exception as stopped:
            boundary = {'kind': type(stopped).__name__,
                        'pc': hex(probe.cpu.reg_read(UC_ARM64_REG_PC)), 'fault': probe.memory_fault}
        print(json.dumps({'boundary': boundary, 'trace': probe.sdk_trace}, ensure_ascii=False, indent=2))
    finally:
        probe.appkey = None
        if probe.candidate is not None:
            probe.candidate[:] = bytes(len(probe.candidate))
            probe.candidate.clear()
        created.clear()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('sample')
    inspect(parser.parse_args().sample)
