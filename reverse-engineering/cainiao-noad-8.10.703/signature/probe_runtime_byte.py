"""追查运行时字节 [0x1068f9ea5] 的写入与 (1,1,3,0) 首次读取；只报告真实执行与明确边界。

探针执行与 probe_llc_registration 相同的前置装配，并额外把 (1,32,12,0) 路由到真实状态机
0x102ad36bc、(1,30,1,0) 路由到 0x102ab717c，然后在固定站点记录到达情况与公开值。
前置流程显式预置合成 SDK 上下文、分配钩子与服务对象；_random 的确定性模型来自既有切片。
写入代码调用的是 _arc4random；本流程未到达该写入点。
"""
import argparse
from collections import Counter
import json
import plistlib
import struct
from unittest.mock import patch
from zipfile import ZipFile

from unicorn import UcError
from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_W9, UC_ARM64_REG_X30

import probe_sds_slice as slice_probe
from module_container import parse_container
from probe_native import ARGUMENT_REGISTERS, EXPECTED_SHA256, read_binary
from probe_llc_registration import (DEFAULT_ALLOC, DEFAULT_FREE, HANDLER_LLC, HANDLER_PATH_OBJECT,
                                    INSTALLER_CJSON, LLCInitProbe, SLOT_ALLOC, SLOT_FREE)
from probe_unified_boundary import load_module
from probe_vm import MissingCommand

STATE_MACHINE = 0x102ad36bc
HANDLER_113 = 0x102aed18c
HANDLER_1301 = 0x102ab717c

# 运行时字节写入与读取路径的固定站点
WRITE_BRANCH = 0x102ae97a0      # 分支入口：索引 0xe1
WRITE_OBJECTS = 0x102ae97f4     # 三个全局对象基址装载
WRITE_COUNT = 0x102ae982c       # 循环次数计算
WRITE_SITE = 0x102ae98a4        # strb 写入 [x23+0xea5]
READER_ENTER = 0x102ae8200      # 读取方函数（状态机内）
READ_DISPATCH = 0x102ae8228     # (1,1,3,0) 分发点
MACHINE_ENTER = STATE_MACHINE
VM_DISPATCH_BRIDGE = 0x102a9271c  # invokeFuncBridgeLVMBridge 的真实实现（VM 原生命令调用）

SITE_NAMES = {
    WRITE_BRANCH: 'write_branch_index_e1',
    WRITE_OBJECTS: 'write_objects_setup',
    WRITE_COUNT: 'write_loop_count',
    WRITE_SITE: 'write_site',
    READER_ENTER: 'reader_enter',
    READ_DISPATCH: 'read_dispatch_113',
    MACHINE_ENTER: 'state_machine_enter',
    VM_DISPATCH_BRIDGE: 'vm_dispatch_bridge',
}


class RuntimeByteProbe(LLCInitProbe):
    """记录运行时字节链的到达情况；只导出公开地址、布尔与字节状态。"""

    def __init__(self, *args, **kwargs):
        """初始化只读轨迹计数器，不修改运行时字节或状态。"""
        super().__init__(*args, **kwargs)
        self.byte_sites = []
        self.machine_entered = 0
        self.command_113_observed = 0
        self.command_113_bytes = []
        self.vm_bridge_commands = Counter()
        self.vm_bridge_callers = Counter()

    def on_instruction(self, cpu, address, size, context):
        """记录固定代码站点和分发时的全局字节，保留父类的执行与边界模型。"""
        if self.callback <= address < self.callback + 16:
            command = tuple(cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:4])
            if command == (1, 1, 3, 0):
                self.command_113_observed += 1
                self.command_113_bytes.append(struct.unpack('<B', cpu.mem_read(0x1068f9ea5, 1))[0])
        if address == VM_DISPATCH_BRIDGE:
            request = cpu.reg_read(ARGUMENT_REGISTERS[0])
            if request:
                ids = struct.unpack('<3QI', cpu.mem_read(request, 28))
                self.vm_bridge_commands[ids] += 1
            self.vm_bridge_callers[hex(cpu.reg_read(UC_ARM64_REG_X30))] += 1
        if address in SITE_NAMES:
            record = {'site': SITE_NAMES[address]}
            if address == MACHINE_ENTER:
                self.machine_entered += 1
                record['argument_nonzero'] = bool(cpu.reg_read(ARGUMENT_REGISTERS[0]))
            elif address == WRITE_SITE:
                record['byte_written'] = cpu.reg_read(UC_ARM64_REG_W9) & 0xff
            elif address == READER_ENTER:
                record['argument_nonzero'] = bool(cpu.reg_read(ARGUMENT_REGISTERS[0]))
            elif address == READ_DISPATCH:
                record['x30'] = hex(cpu.reg_read(UC_ARM64_REG_X30))
            self.byte_sites.append(record)
        return super().on_instruction(cpu, address, size, context)


def inspect(sample):
    """复现固定 IPA 的合成前置流程并仅返回运行时字节轨迹元数据。"""
    data = read_binary(sample)
    with ZipFile(sample) as archive:
        resource = archive.read('Payload/Cainiao4iPhone.app/yw_1222.jpg')
        bundle = plistlib.loads(archive.read('Payload/Cainiao4iPhone.app/Info.plist'))['CFBundleIdentifier']
    created = []

    def create_probe(*args, **kwargs):
        """保存本轮唯一探针以便读取前置流程结束后的执行状态。"""
        probe = RuntimeByteProbe(*args, scenario='baseline', **kwargs)
        created.append(probe)
        return probe

    with patch.object(slice_probe, 'SDSCoreProbe', create_probe):
        slice_probe.inspect(data, resource, bundle, with_zlib=True, with_sdk_directory=True, with_sample_appkey=True)
    if len(created) != 1:
        raise RuntimeError('隔离探针数量不符')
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
        # 实验：按切片对 SDS 的同一包装 ABI，用 SDK 上下文运行 unifiedsec 的业务导出 66070102，
        # 观察 VM 是否发出 (1,26,12,1)。这是真实原生 VM 执行，参数沿用切片既有模式。
        unified_source, unified_length = 0x10669a7c8, 34317
        unified_engine, unified_load = load_module(probe, unified_source, unified_length, 'lvm_unifiedsec')
        if unified_load['load_status'] != 0:
            raise RuntimeError('lvm_unifiedsec 独立加载失败')
        unified_args, unified_error, unified_output = (probe.allocate(size) for size in (16, 8, 8))
        probe.cpu.mem_write(unified_args, struct.pack('<QQ', sdk_context, unified_error))
        unified_status = None
        try:
            unified_status = probe.run(0x102a518ec, (unified_engine, 1, unified_args, 2, unified_output))
        except MissingCommand:
            unified_status = 'missing_command:' + str(probe.missing_command)
        except UcError:
            unified_status = {'kind': 'unmapped_memory', 'fault': probe.memory_fault,
                              'pc': hex(probe.cpu.reg_read(UC_ARM64_REG_PC))}
        except RuntimeError as stopped:
            unified_status = 'runtime_stop:' + str(stopped)
        probe.native_routes[(1, 34, 13, 0)] = HANDLER_LLC
        probe.native_routes[(1, 1, 8, 0)] = HANDLER_PATH_OBJECT
        probe.native_routes[(1, 36, 1, 0)] = 0x102a73328
        # 本轮实验路由：状态机与其内部 (1,30,1,0) 门控处理函数。
        probe.native_routes[(1, 0x20, 0xc, 0)] = STATE_MACHINE
        probe.native_routes[(1, 0x1e, 1, 0)] = HANDLER_1301
        boundary = {'kind': 'returned_to_stop'}
        try:
            probe.run(0x102b9803c, (probe.heap,))
        except MissingCommand:
            boundary = {'kind': 'uninitialized_command', 'ids': probe.missing_command,
                        'return_address': hex(probe.cpu.reg_read(UC_ARM64_REG_X30))}
        except UcError as stopped:
            boundary = {'kind': 'unmapped_memory', 'pc': hex(probe.cpu.reg_read(UC_ARM64_REG_PC)),
                        'fault': probe.memory_fault}
        except RuntimeError as stopped:
            boundary = {'kind': 'runtime_stop', 'error': str(stopped),
                        'pc': hex(probe.cpu.reg_read(UC_ARM64_REG_PC))}
        runtime_byte = struct.unpack('<B', probe.cpu.mem_read(0x1068f9ea5, 1))[0]
        return {
            'binary_sha256': EXPECTED_SHA256,
            'scope': 'bounded native trace with synthetic host dependencies and explicit preloaded globals',
            'routes': {'state_machine': hex(STATE_MACHINE), 'handler_113': hex(HANDLER_113),
                       'handler_1301': hex(HANDLER_1301)},
            'state_machine_entered': probe.machine_entered,
            'command_113_observed': probe.command_113_observed,
            'command_113_bytes': probe.command_113_bytes,
            'vm_bridge_command_counts': [{'ids': list(ids), 'count': count}
                                         for ids, count in sorted(probe.vm_bridge_commands.items())],
            'vm_bridge_caller_counts': dict(sorted(probe.vm_bridge_callers.items())),
            'callback_target_126121_count': probe.observed_commands.count([1, 26, 12, 1]),
            'callback_state_machine_command_count': probe.observed_commands.count([1, 32, 12, 0]),
            'unifiedsec_export1_status': unified_status,
            'byte_sites': probe.byte_sites,
            'runtime_byte_at_stop': runtime_byte,
            'execution_boundary': boundary,
            'synthetic_dependencies': [
                'deterministic guest _random via GuestBSDRandom (slice model; distinct from writer _arc4random)',
                'SDK context from slice constructed with 6 register args (slice model)',
                'state machine routed manually if its command occurs; original (1,32,12,0) dispatch site 0x102a6952c not reached',
            ],
            'preloaded_global_slots': ['0x1068f9e78 SDK context from slice',
                                       'default allocator and free hooks',
                                       '0x1068f5e18 service object'],
            'runtime_byte_or_state_manually_written': False,
            'widget_or_package_modified': False,
            'credentials_recorded': False,
        }
    finally:
        probe.appkey = None
        if probe.candidate is not None:
            probe.candidate[:] = bytes(len(probe.candidate))
            probe.candidate.clear()
        created.clear()


def main():
    """读取固定样本路径并输出不含凭据的探针摘要。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    args = parser.parse_args()
    print(json.dumps(inspect(args.sample), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
