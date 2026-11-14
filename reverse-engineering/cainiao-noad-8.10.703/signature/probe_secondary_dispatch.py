"""隔离执行真实核心路由表和初始化前缀，核对次级载荷分发 ABI。"""
import argparse
import json
from pathlib import Path
import re
import struct
import subprocess
from tempfile import TemporaryDirectory

from unicorn.arm64_const import UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X19, UC_ARM64_REG_X20

from probe_core_registry import CoreRegistryProbe
from probe_native import EXPECTED_SHA256, read_binary


class SecondaryDispatchProbe(CoreRegistryProbe):
    """只在已定位的处理器入口核对公开合成指针，不记录载荷内容。"""

    def __init__(self, *args, **kwargs):
        """建立处理器入口与预期参数的隔离记录。"""
        self.handler_entries = []
        self.initialization_sites = []
        self.expected_payload = None
        self.expected_error = None
        super().__init__(*args, **kwargs)

    def on_instruction(self, cpu, address, size, context):
        """只核对已注册处理器的两个入参是否来自次级回调。"""
        if address in (0x102a88e08, 0x102a88e64, 0x102a88e94):
            self.initialization_sites.append(hex(address))
        if address == 0x102a88f9c:
            self.handler_entries.append({
                'payload_matches': cpu.reg_read(UC_ARM64_REG_X0) == self.expected_payload,
                'error_slot_matches': cpu.reg_read(UC_ARM64_REG_X1) == self.expected_error,
            })
        return super().on_instruction(cpu, address, size, context)


def inspect(sample):
    """先做缺项对照，再运行原生初始化前缀并执行第二回调。"""
    data = read_binary(sample)
    with TemporaryDirectory(prefix='cainiao-secondary-dispatch-') as directory:
        binary = Path(directory) / 'Cainiao4iPhone'
        binary.write_bytes(data)
        import_text = subprocess.check_output(['otool', '-Iv', str(binary)], text=True)
        symbol_text = subprocess.check_output(['nm', '-n', str(binary)], text=True)
    imports = {int(address, 16): name for address, name in
               re.findall(r'^(0x[0-9a-f]+)\s+\d+\s+(\S+)', import_text, re.M)}
    locals_by_name = {name: int(address, 16) for address, name in
                      re.findall(r'^([0-9a-f]{16}) [Tt] (\S+)', symbol_text, re.M)}
    probe = SecondaryDispatchProbe(data, imports, locals_by_name)
    probe.cpu.mem_write(0x1068f5e40, bytes(8))
    if probe.run(0x102aa9a30) != 1:
        raise RuntimeError('真实核心表安装失败')
    table = struct.unpack('<Q', probe.cpu.mem_read(0x1068f5e40, 8))[0]
    callbacks = struct.unpack('<4Q', probe.cpu.mem_read(table, 32))
    if callbacks != (0x102aa9658, 0x102aa98d4, 0x102aa973c, 0x102aa9940):
        raise RuntimeError('核心表回调地址与固定样本不符')
    payload, error = probe.allocate(24), probe.allocate(4)
    probe.expected_payload, probe.expected_error = payload, error
    missing_status = probe.run(callbacks[1], (1, 8, 2, payload, error))
    missing_error = struct.unpack('<I', probe.cpu.mem_read(error, 4))[0]
    if missing_status != 0 or missing_error != 108029904 or probe.handler_entries:
        raise RuntimeError('缺项对照未停在真实注册表边界')
    probe.run(0x102a88d88, (0, 0), stop=0x102a71f44)
    if probe.initialization_sites != ['0x102a88e08', '0x102a88e64', '0x102a88e94']:
        raise RuntimeError('原生初始化的注册与同步对象构造顺序不符')
    sync_candidate = probe.cpu.reg_read(UC_ARM64_REG_X19)
    thread_count = probe.cpu.reg_read(UC_ARM64_REG_X20)
    sync_allocations = struct.unpack('<QQ', probe.cpu.mem_read(sync_candidate + 0x70, 16))
    if (probe.cpu.reg_read(UC_ARM64_REG_X0) != sync_candidate + 0x40
            or probe.cpu.reg_read(UC_ARM64_REG_X1) != 0 or thread_count != 3
            or not all(sync_allocations)
            or probe.imports.get(0x104431bec) != '_pthread_cond_init'
            or probe.imports.get(0x104431c40) != '_pthread_create'):
        raise RuntimeError('同步对象构造边界与固定样本不符')
    root = struct.unpack('<Q', probe.cpu.mem_read(0x1068f7ea0, 8))[0]
    lookup_output = probe.allocate(8)
    lookup_status = probe.run(0x102aa937c, (root, 1, 8, 2, 0, lookup_output))
    registered_handler = struct.unpack('<Q', probe.cpu.mem_read(lookup_output, 8))[0]
    if lookup_status != 0 or registered_handler != 0x102a88f9c:
        raise RuntimeError('原生初始化没有登记预期次级处理器')
    probe.cpu.mem_write(error, bytes(4))
    dispatch_status = probe.run(callbacks[1], (1, 8, 2, payload, error))
    final_error = struct.unpack('<I', probe.cpu.mem_read(error, 4))[0]
    sync_object = struct.unpack('<Q', probe.cpu.mem_read(0x1068f66b8, 8))[0]
    if (dispatch_status != 0 or final_error != 0
            or probe.handler_entries != [{'payload_matches': True, 'error_slot_matches': True}]
            or sync_object != 0):
        raise RuntimeError('次级回调与真实处理器的隔离执行结果不符')
    return {
        'binary_sha256': EXPECTED_SHA256,
        'scope': 'isolated native initialization prefix and real core callback dispatch with public zero payload; not Unified initialization',
        'core_table_installed_by_native_code': True,
        'native_initialization_prefix': {'entry': '0x102a88d88', 'inputs': 'two synthetic zero values',
                                         'reached_sites': probe.initialization_sites,
                                         'stop_before': '_pthread_cond_init at 0x102a71f44',
                                         'condition_offset_in_allocated_object': '0x40',
                                         'condition_attribute_is_null': True,
                                         'internal_allocations_present': True,
                                         'requested_worker_count': thread_count,
                                         'pthread_create_callsite_after_stop': '0x102a71f94',
                                         'sync_object_written': False},
        'registration': {'ids': [1, 8, 2, 0], 'handler': hex(registered_handler),
                         'real_table_lookup_status': lookup_status, 'manually_registered': False},
        'missing_registration': {'callback_return': missing_status, 'error_code': missing_error,
                                 'handler_entered': False},
        'registered_dispatch': {'callback': hex(callbacks[1]), 'callback_return': dispatch_status,
                                'error_code': final_error, 'handler_entries': probe.handler_entries,
                                'handler_sync_object_present': False},
        'synthetic_dependencies': ['zero time for srand48 seed', 'deterministic POSIX 48-bit random sequence'],
        'signature_generated': False,
        'private_values_exported': False,
        'network_requests_sent': 0,
    }


def main():
    """输出注册状态、分发关系和同步对象状态，不输出载荷。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    print(json.dumps(inspect(parser.parse_args().sample), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
