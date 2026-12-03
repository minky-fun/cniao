"""继续 10501 初始化主线程，核对包标识进入 SDK 的来源，后台任务保留为待执行。"""
import argparse
from functools import partial
import json
import plistlib
import struct
from zipfile import ZipFile

from unicorn import UcError
from unicorn.arm64_const import (
    UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X17,
    UC_ARM64_REG_X22, UC_ARM64_REG_X23, UC_ARM64_REG_X24, UC_ARM64_REG_X29, UC_ARM64_REG_X30,
)

from probe_10501_direct import Direct10501Probe
from probe_core_registry import CoreRegistryProbe
from guest_empty_state import STATE_ROOT, verify_root_component
from probe_llc_registration import LLCInitProbe
from probe_native import ARGUMENT_REGISTERS, EXPECTED_SHA256, NativeProbe, read_binary
from probe_vm import load_modules


class MainThreadProbe(Direct10501Probe, LLCInitProbe, CoreRegistryProbe):
    """复用已有原生表、文件和 ObjC 模型，仅增加固定调用点的任务延后调度。"""

    def __init__(self, *args, **kwargs):
        """建立任务生命周期及只读轨迹，不预置 SDK 上下文或辅助对象。"""
        super().__init__(*args, **kwargs)
        self.deferred_thread = None
        self.attributes_destroyed = False
        self.deferred_blocks = []
        self.gcd_deadline = None
        self.gcd_queue = None
        self.native_registrations = []
        self.native_dispatches = []
        self.native_lookup_results = []
        self.field_trace = []
        self.native_sdk_global_write_reached = False
        self.class_queries = []
        self.fixture_config = None
        self.fixture_bundle = None

    def on_instruction(self, cpu, address, size, context):
        """执行原生主线程，按已核对 ABI 延后后台任务并记录数值来源。"""
        name = self.imports.get(address)
        caller = cpu.reg_read(UC_ARM64_REG_X30)
        a, b, c, d = (cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:4])
        if address == 0x102aa9658:
            self.native_registrations.append([a, b, c, d])
        elif address == 0x102aa973c:
            self.native_dispatches.append([a, b, c, d])
        elif address == 0x102aa986c:
            self.native_lookup_results.append({
                'ids': [cpu.reg_read(UC_ARM64_REG_X24), cpu.reg_read(UC_ARM64_REG_X23),
                        cpu.reg_read(UC_ARM64_REG_X22)],
                'status': a,
            })
        elif address == 0x102ae9bb4:
            stack = cpu.reg_read(UC_ARM64_REG_SP)
            state = struct.unpack('<I', cpu.mem_read(stack + 0x1ec, 4))[0]
            self.field_trace.append({'site': 'config_lookup', 'state': state,
                                     'config_offset': (state ^ 0x90) + 0x40,
                                     'base_is_fixture_config': cpu.reg_read(UC_ARM64_REG_X17) == self.fixture_config})
        elif address == 0x102ae9c5c:
            stack = cpu.reg_read(UC_ARM64_REG_SP)
            state = struct.unpack('<I', cpu.mem_read(stack + 0x1ec, 4))[0]
            self.field_trace.append({'site': 'descriptor_lookup', 'state': state,
                                     'descriptor_offset': (state ^ 0x84) * 16})
        elif address == 0x102a71164:
            pointer = struct.unpack('<Q', cpu.mem_read(cpu.reg_read(UC_ARM64_REG_SP), 8))[0]
            self.field_trace.append({'site': 'sdk_constructor', 'stack_argument_present': pointer != 0,
                                     'stack_argument_is_bundle_cstring': pointer == self.fixture_bundle})
        elif address == 0x102ae9d14:
            self.native_sdk_global_write_reached = True
        if name == '_pthread_create':
            if (caller != 0x102adc6d4 or self.thread_attribute_calls != 2
                    or b != self.thread_attribute_pointer or c != 0x102adc70c or d != 0
                    or not a or self.deferred_thread is not None):
                raise RuntimeError('主线程延后模型遇到未知 pthread_create 调用')
            self.deferred_thread = {'entry': hex(c), 'argument_is_null': True, 'executed': False}
            cpu.mem_write(a, struct.pack('<Q', 1))
            result = 0
        elif name == '_pthread_attr_destroy':
            if (caller != 0x102adc6dc or a != self.thread_attribute_pointer
                    or self.deferred_thread is None or self.attributes_destroyed):
                raise RuntimeError('主线程延后模型遇到未知 pthread_attr_destroy 调用')
            self.attributes_destroyed = True
            result = 0
        elif name == '_dispatch_time':
            if caller != 0x102a99f28 or a != 0 or b != 3_000_000_000 or self.gcd_deadline is not None:
                raise RuntimeError('主线程延后模型遇到未知 GCD 时间参数')
            # 本模型单调时钟起点为 1 秒，不读取或声称等同于设备 uptime。
            self.gcd_deadline = 1_000_000_000 + b
            result = self.gcd_deadline
        elif name == '_dispatch_get_global_queue':
            if caller != 0x102a99f38 or (a, b) != (0, 0) or self.gcd_queue is not None:
                raise RuntimeError('主线程延后模型遇到未知 GCD 队列参数')
            self.gcd_queue = self.allocate(16)
            self.runtime_objects.add(self.gcd_queue)
            result = self.gcd_queue
        elif name == '_dispatch_after':
            if (caller != 0x102a99f58 or self.gcd_deadline is None or self.gcd_queue is None
                    or (a, b, c) != (self.gcd_deadline, self.gcd_queue, 0x105531678)
                    or self.deferred_blocks):
                raise RuntimeError('主线程延后模型遇到未知 GCD block')
            self.deferred_blocks.append({'block': hex(c), 'delay_nanoseconds': 3_000_000_000,
                                         'executed': False})
            # dispatch_after 返回 void，保留寄存器而不伪造业务结果。
            cpu.reg_write(UC_ARM64_REG_PC, caller)
            return
        elif name == '_NSClassFromString' and caller == 0x102a71a34:
            if a != 0x10574de18:
                raise RuntimeError('SDK 类查询对象与固定样本不符')
            pointer, length = struct.unpack('<QQ', cpu.mem_read(a + 16, 16))
            queried = bytes(cpu.mem_read(pointer, length))
            if queried != b'TBCrashReporterMonitor' or queried not in self.image_classes:
                raise RuntimeError('SDK 类查询未命中固定主程序元数据')
            self.class_queries.append({'class': queried.decode('ascii'), 'declared_in_main_image': True})
            result = self.image_classes[queried]
        else:
            return super().on_instruction(cpu, address, size, context)
        cpu.reg_write(ARGUMENT_REGISTERS[0], result)
        cpu.reg_write(UC_ARM64_REG_PC, caller)


def verify_bundle_source(data):
    """核对原生 mainBundle.bundleIdentifier 选择子和 UTF-8 描述符进入配置 +0x40。"""
    probe = NativeProbe(data)
    for slot, selector in ((0x10624fea0, b'mainBundle'), (0x10620fd10, b'bundleIdentifier'),
                           (0x106210420, b'cStringUsingEncoding:')):
        pointer = struct.unpack('<Q', probe.cpu.mem_read(slot, 8))[0]
        if bytes(probe.cpu.mem_read(pointer, len(selector) + 1)) != selector + b'\0':
            raise RuntimeError('包标识来源选择子与固定样本不符')
    # 直接执行两次消息参数准备，消息结果在下方以公开合成对象与 C 字符串作切片入参。
    probe.run(0x102abb870, stop=0x102abb888)
    probe.run(0x102abb8f4, stop=0x102abb8fc)
    probe.run(0x102abba3c, stop=0x102abba48)
    selector = struct.unpack('<Q', probe.cpu.mem_read(0x10624fea0, 8))[0]
    if probe.cpu.reg_read(ARGUMENT_REGISTERS[1]) != selector:
        raise RuntimeError('包对象来源不是 mainBundle')
    probe.run(0x102abba58, stop=0x102abba60)
    selector = struct.unpack('<Q', probe.cpu.mem_read(0x10620fd10, 8))[0]
    if probe.cpu.reg_read(ARGUMENT_REGISTERS[1]) != selector:
        raise RuntimeError('包标识来源不是 bundleIdentifier')
    public_object, public_text = probe.heap + 0x1000, probe.heap + 0x1100
    probe.run(0x102abba6c, (public_object,), stop=0x102abba70)
    probe.run(0x102abbb8c, stop=0x102abbb9c)
    probe.run(0x102abbcb4, stop=0x102abbcbc)
    if probe.cpu.reg_read(ARGUMENT_REGISTERS[0]) != public_object:
        raise RuntimeError('包标识对象未传入 UTF-8 转换前的 ARC 调用')
    probe.run(0x102abbcc0, (public_object,), stop=0x102abbcc8)
    if (probe.cpu.reg_read(ARGUMENT_REGISTERS[0]) != public_object
            or probe.cpu.reg_read(ARGUMENT_REGISTERS[1]) !=
            struct.unpack('<Q', probe.cpu.mem_read(0x106210420, 8))[0]
            or probe.cpu.reg_read(ARGUMENT_REGISTERS[2]) != 4):
        raise RuntimeError('包标识未使用 UTF-8 转换')
    probe.run(0x102abbccc, (public_text,), stop=0x102abbcd8)
    stack = probe.stack + 0xff000
    probe.cpu.reg_write(UC_ARM64_REG_X29, stack + 0x1c0)
    probe.run(0x102abbdf8, stop=0x102abbe00)
    probe.run(0x102abbe08, (4,), stop=0x102abbe18)
    probe.run(0x102abbe58, stop=0x102abbe9c)
    descriptor = struct.unpack('<Q', probe.cpu.mem_read(stack + 0xa8, 8))[0]
    if (descriptor != stack + 0xf0
            or struct.unpack('<QI', probe.cpu.mem_read(descriptor, 12)) != (public_text, 5)
            or struct.unpack('<I', probe.cpu.mem_read(stack + 0x68, 4))[0] != 3):
        raise RuntimeError('包标识描述符与 10501 配置 +0x40 不符')
    return {'source': 'mainBundle.bundleIdentifier', 'encoding': 'UTF-8',
            'length_includes_nul': True, 'config_offset': '0x40',
            'descriptor_offset': 0, 'objc_messages_executed': False,
            'native_data_flow_slices_executed': True}


def verify_state_root_source(data):
    """核对 getSgRootPath 的 UTF-8 结果经描述符进入 10501 配置 +0x28。"""
    verify_root_component(data)
    probe = NativeProbe(data)
    selector = struct.unpack('<Q', probe.cpu.mem_read(0x106235220, 8))[0]
    if bytes(probe.cpu.mem_read(selector, 14)) != b'getSgRootPath\0':
        raise RuntimeError('SG 根目录来源选择子与固定样本不符')
    probe.run(0x102abb9e0, stop=0x102abb9ec)
    if probe.cpu.reg_read(ARGUMENT_REGISTERS[1]) != selector:
        raise RuntimeError('SG 根目录消息参数与固定样本不符')
    public_object, public_text = probe.heap + 0x1000, probe.heap + 0x1100
    probe.run(0x102abb9f8, (public_object,), stop=0x102abb9fc)
    probe.run(0x102abbbec, stop=0x102abbbf0)
    if probe.cpu.reg_read(ARGUMENT_REGISTERS[0]) != public_object:
        raise RuntimeError('SG 根目录对象未传入 UTF-8 转换前的 ARC 调用')
    probe.run(0x102abbc00, (public_text,), stop=0x102abbc04)
    stack = probe.stack + 0xff000
    probe.cpu.reg_write(UC_ARM64_REG_X29, stack + 0x1c0)
    probe.run(0x102abbdc4, stop=0x102abbdcc)
    probe.run(0x102abbdd0, (4,), stop=0x102abbdd8)
    probe.run(0x102abbe58, stop=0x102abbe9c)
    descriptor = struct.unpack('<Q', probe.cpu.mem_read(stack + 0x90, 8))[0]
    if (descriptor != stack + 0x110
            or struct.unpack('<QI', probe.cpu.mem_read(descriptor, 12)) != (public_text, 5)):
        raise RuntimeError('SG 根目录描述符与 10501 配置 +0x28 不符')


def inspect(sample, with_bundle, probe_class=MainThreadProbe, with_state_root=False, with_embedded_auth=False):
    """对照 SDK 输入，可显式采用 SG 合成目录和样本缺省 authCode 分支。"""
    data = read_binary(sample)
    source = verify_bundle_source(data)
    with ZipFile(sample) as archive:
        resource = archive.read('Payload/Cainiao4iPhone.app/yw_1222.jpg')
        info = plistlib.loads(archive.read('Payload/Cainiao4iPhone.app/Info.plist'))
    bundle_id = info['CFBundleIdentifier']
    probe, _, _ = load_modules(data, probe_class=partial(
        probe_class, scenario='baseline', resource=resource, bundle_id=bundle_id,
        with_zlib=True, with_sdk_directory=True, with_sample_appkey=True))
    try:
        if any(struct.unpack('<Q', probe.cpu.mem_read(slot, 8))[0]
               for slot in (0x1068f9e78, 0x1068f1bc0)):
            raise RuntimeError('主线程对照开始前已有 SDK 或辅助对象，需重新核对')
        probe.cpu.mem_write(0x1068f5e40, bytes(8))
        if probe.run(0x102aa9a30) != 1:
            raise RuntimeError('主线程对照未安装真实核心表')
        probe.model_thread_attributes = True
        config = probe.allocate(104)
        if with_embedded_auth:
            choice = NativeProbe(data)
            choice.run(0x102abbbbc, stop=0x102abbbd4)
            auth = struct.unpack('<Q', choice.cpu.mem_read(choice.stack + 0xff038, 8))[0]
            if auth != 0x104926de0:
                raise RuntimeError('私有初始化的缺省 authCode 来源与固定样本不符')
            auth_length = len(probe.cstring(auth)) + 1
        else:
            auth = probe.write_string('public-fixture-auth')
            auth_length = len('public-fixture-auth') + 1
        auth_descriptor = probe.allocate(16)
        probe.cpu.mem_write(auth_descriptor, struct.pack('<QI', auth, auth_length))
        probe.cpu.mem_write(config, struct.pack('<I', 3))
        probe.cpu.mem_write(config + 0x38, struct.pack('<Q', auth_descriptor))
        probe.fixture_config = config
        probe.fixture_bundle = probe.write_string(bundle_id)
        if with_bundle:
            descriptor = probe.allocate(16)
            probe.cpu.mem_write(descriptor, struct.pack('<QI', probe.fixture_bundle, len(bundle_id.encode('ascii')) + 1))
            probe.cpu.mem_write(config + 0x40, struct.pack('<Q', descriptor))
        if with_state_root:
            verify_state_root_source(data)
            root = probe.write_string(STATE_ROOT.decode('ascii'))
            descriptor = probe.allocate(16)
            probe.cpu.mem_write(descriptor, struct.pack('<QI', root, len(STATE_ROOT) + 1))
            # 包装器 getSgRootPath 的 UTF-8 描述符在 0x102abbe78..7c 写入配置 +0x28。
            probe.cpu.mem_write(config + 0x28, struct.pack('<Q', descriptor))
        try:
            status = probe.run(0x102ae93a8, (config, 0))
            boundary = {'kind': 'returned', 'status': status}
        except UcError as stopped:
            boundary = {'kind': 'memory_fault', 'error': str(stopped), 'fault': probe.memory_fault}
        except RuntimeError as stopped:
            boundary = {'kind': 'runtime_boundary', 'reason': str(stopped)}
        pc = probe.cpu.reg_read(UC_ARM64_REG_PC)
        boundary.update(native_pc=hex(pc), return_address=hex(probe.cpu.reg_read(UC_ARM64_REG_X30)),
                        imported_function=probe.imports.get(pc))
        if probe.imports.get(pc) == '_objc_msgSend':
            selector = probe.cstring(probe.cpu.reg_read(ARGUMENT_REGISTERS[1]))
            if len(selector) > 100 or any(byte not in b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_:' for byte in selector):
                raise RuntimeError('不能安全导出未知消息的选择子')
            boundary['selector'] = selector.decode('ascii')
        sdk = struct.unpack('<Q', probe.cpu.mem_read(0x1068f9e78, 8))[0]
        present = bool(sdk) and struct.unpack('<Q', probe.cpu.mem_read(sdk + 0xa8, 8))[0] != 0
        callback_matches_bundle = False
        if present:
            callback = struct.unpack('<Q', probe.cpu.mem_read(sdk + 0xb0, 8))[0]
            if callback != 0x102a715f4:
                raise RuntimeError('SDK 包标识回调地址与固定样本不符')
            wrapped = probe.run(callback, (sdk,))
            pointer = struct.unpack('<Q', probe.cpu.mem_read(wrapped, 8))[0]
            callback_matches_bundle = probe.cstring(pointer) == bundle_id.encode('ascii')
            if not callback_matches_bundle:
                raise RuntimeError('SDK 包标识回调未返回输入包标识')
        return {
            'binary_sha256': EXPECTED_SHA256,
            'scope': 'synthetic 10501 main-thread continuation with deferred background work',
            'bundle_source': source, 'bundle_descriptor_provided': with_bundle,
            'fixture': {'config_bytes': 104, 'config_first_value': 3,
                        'auth_code': 'sample absent-input default; value omitted' if with_embedded_auth else 'public synthetic fixture',
                        'other_descriptors': 'synthetic SG root provided' if with_state_root else 'absent',
                        'bundle_id_source': 'IPA Info.plist'},
            'boundary': boundary, 'reached_sites': probe.direct_sites,
            'native_registration_count': len(probe.native_registrations),
            'native_dispatches': probe.native_dispatches,
            'native_lookup_results': probe.native_lookup_results,
            'field_trace': probe.field_trace,
            'native_sdk_global_write_reached': probe.native_sdk_global_write_reached,
            'sdk_context_present': bool(sdk), 'sdk_bundle_field_present': present,
            'sdk_bundle_callback_matches_ipa_bundle': callback_matches_bundle,
            'deferred_thread': probe.deferred_thread, 'thread_attributes_destroyed': probe.attributes_destroyed,
            'deferred_gcd_blocks': probe.deferred_blocks, 'class_queries': probe.class_queries,
            'synthetic_dependencies': ['single main-thread schedule', 'one worker created but not executed',
                                       'one delayed GCD block queued but not executed',
                                       'thread attribute success model from existing probe',
                                       'fixed zero arc4random and explicit synthetic clock',
                                       'existing bounded file and Objective-C models'],
            'helper_object_present': struct.unpack('<Q', probe.cpu.mem_read(0x1068f1bc0, 8))[0] != 0,
            'sdk_initialization_complete': False, 'signature_generated': False,
            'network_requests_sent': 0, 'private_values_exported': False, 'iphone_verified': False,
        }
    finally:
        probe.appkey = None
        if probe.candidate is not None:
            probe.candidate[:] = bytes(len(probe.candidate))
            probe.candidate.clear()


def main():
    """输出两项脱敏对照，并验证包标识描述符确实决定 SDK 字段是否存在。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    sample = parser.parse_args().sample
    absent = inspect(sample, False)
    present = inspect(sample, True)
    if (absent['sdk_bundle_field_present'] or not present['sdk_bundle_callback_matches_ipa_bundle']
            or not all(row['native_sdk_global_write_reached'] for row in (absent, present))):
        raise RuntimeError('SDK 包标识的缺失与提供对照未满足预期')
    for row in (absent, present):
        boundary = row['boundary']
        if (boundary['kind'] != 'runtime_boundary' or boundary['imported_function'] != '_objc_msgSend'
                or boundary['return_address'] != '0x102a71a5c'
                or boundary.get('selector') != 'stringWithUTF8String:'
                or row['native_registration_count'] != 66):
            raise RuntimeError('主线程对照的已核对停止点或原生登记次数发生变化')
    print(json.dumps({'without_bundle_descriptor': absent, 'with_bundle_descriptor': present},
                     ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
