"""用真实核心表执行 Unified 次级路由前缀并逐项查验原生注册结果。"""
import argparse
import json
from pathlib import Path
import re
import struct
import subprocess
from tempfile import TemporaryDirectory

from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_X0, UC_ARM64_REG_X30

from probe_core_registry import CoreRegistryProbe
from probe_native import EXPECTED_SHA256, read_binary


def inspect(sample):
    """停在首个未建模的类查询，并与已记录的 22 项注册逐项对照。"""
    data = read_binary(sample)
    with TemporaryDirectory(prefix='cainiao-real-router-') as directory:
        binary = Path(directory) / 'Cainiao4iPhone'
        binary.write_bytes(data)
        import_text = subprocess.check_output(['otool', '-Iv', str(binary)], text=True)
        symbol_text = subprocess.check_output(['nm', '-n', str(binary)], text=True)
    imports = {int(address, 16): name for address, name in
               re.findall(r'^(0x[0-9a-f]+)\s+\d+\s+(\S+)', import_text, re.M)}
    locals_by_name = {name: int(address, 16) for address, name in
                      re.findall(r'^([0-9a-f]{16}) [Tt] (\S+)', symbol_text, re.M)}
    probe = CoreRegistryProbe(data, imports, locals_by_name)
    probe.cpu.mem_write(0x1068f5e40, bytes(8))
    if probe.run(0x102aa9a30) != 1:
        raise RuntimeError('真实核心表安装失败')
    table = struct.unpack('<Q', probe.cpu.mem_read(0x1068f5e40, 8))[0]
    callbacks = struct.unpack('<4Q', probe.cpu.mem_read(table, 32))
    if callbacks != (0x102aa9658, 0x102aa98d4, 0x102aa973c, 0x102aa9940):
        raise RuntimeError('核心表回调地址与固定样本不符')
    try:
        probe.run(0x102b9803c, (table,))
    except RuntimeError as stopped:
        if str(stopped) != '不支持的原生导入：_NSClassFromString':
            raise
    else:
        raise RuntimeError('次级路由前缀的类查询边界变化')
    boundary_pc = probe.cpu.reg_read(UC_ARM64_REG_PC)
    boundary_return = probe.cpu.reg_read(UC_ARM64_REG_X30)
    class_argument = probe.cpu.reg_read(UC_ARM64_REG_X0)
    if class_argument != 0x105752078:
        raise RuntimeError('类查询参数对象与固定调用点不符')
    class_pointer, class_length = struct.unpack('<QQ', probe.cpu.mem_read(class_argument + 16, 16))
    if class_pointer != 0x1068fedb8 or class_length != 11:
        raise RuntimeError('类名常量槽与固定样本不符')
    class_name = bytes(probe.cpu.mem_read(class_pointer, class_length))
    if not class_name.isascii() or not class_name.isalnum():
        raise RuntimeError('类名常量不在允许的公开标识符范围')
    installed_table = struct.unpack('<Q', probe.cpu.mem_read(0x1068fe200, 8))[0]
    gate = bytes(probe.cpu.mem_read(0x1069c15b8, 1))[0]
    if (installed_table != table or boundary_pc != 0x10442e2f8
            or boundary_return != 0x102baaba4 or gate != 0):
        raise RuntimeError('真实路由表前缀状态与固定样本不符')
    reference = json.loads(Path(__file__).with_name('unified-router-init-evidence.json').read_text())
    if reference['binary_sha256'] != EXPECTED_SHA256 or len(reference['registrations']) != 22:
        raise RuntimeError('前置注册参考证据不匹配')
    roots = tuple(struct.unpack('<Q', probe.cpu.mem_read(address, 8))[0]
                  for address in (0x1068f7ea0, 0x1068f7ea8))
    output = probe.allocate(8)
    verified = []
    for record in reference['registrations']:
        first, second, third, flag = record['ids']
        probe.cpu.mem_write(output, bytes(8))
        status = probe.run(0x102aa937c, (roots[flag], first, second, third, 0, output))
        handler = struct.unpack('<Q', probe.cpu.mem_read(output, 8))[0]
        if status != 0 or handler != int(record['handler'], 16):
            raise RuntimeError('真实核心表登记结果与先前原生回调记录不符')
        verified.append(record['ids'])
    probe.cpu.mem_write(output, bytes(8))
    missing_llc = probe.run(0x102aa937c, (roots[0], 1, 34, 13, 0, output))
    if missing_llc != 134139904 or struct.unpack('<Q', probe.cpu.mem_read(output, 8))[0] != 0:
        raise RuntimeError('LLC 模块处理器缺项对照与固定样本不符')
    return {
        'binary_sha256': EXPECTED_SHA256,
        'scope': 'isolated real core table and native secondary router prefix; no complete SDK initialization',
        'core_table_installed_by_native_code': True,
        'secondary_router_installed_from_real_core_table': True,
        'native_registration_count': len(verified),
        'native_registration_ids': verified,
        'all_handlers_match_prior_native_callback_trace': True,
        'llc_module_handler_absent': True,
        'llc_lookup_status': missing_llc,
        'boundary': {'kind': 'unmodeled_class_query', 'import': '_NSClassFromString',
                     'native_pc': hex(boundary_pc), 'return_address': hex(boundary_return),
                     'class_name': class_name.decode('ascii')},
        'gate_flag_at_stop': gate,
        'synthetic_dependencies': ['zero time for srand48 seed', 'deterministic POSIX 48-bit random sequence'],
        'signature_generated': False,
        'private_values_exported': False,
        'network_requests_sent': 0,
    }


def main():
    """只输出路由编号、查表结果和边界地址，不输出业务参数。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    print(json.dumps(inspect(parser.parse_args().sample), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
