"""以合成输入直接执行固定 IPA 的 10501 处理器至首个注册回调。"""
import argparse
import json
import struct

from unicorn.arm64_const import (UC_ARM64_REG_PC, UC_ARM64_REG_X0, UC_ARM64_REG_X1,
                                 UC_ARM64_REG_X2, UC_ARM64_REG_X3, UC_ARM64_REG_X4,
                                 UC_ARM64_REG_X8, UC_ARM64_REG_X24, UC_ARM64_REG_X30,
                                 UC_ARM64_REG_SP)

from probe_native import ARGUMENT_REGISTERS, EXPECTED_SHA256, NativeProbe, read_binary
from probe_vm import ModuleProbe, load_modules

SITES = {0x102ae9438: 'x17_from_input',
         0x102ae98a4: 'runtime_byte_write',
         0x102ae9bb4: 'config_table_lookup',
         0x102ae9c5c: 'constructor_stack_argument_write',
         0x102aeb30c: 'sdk_constructor_call'}
REGISTRATION_RETURNS = frozenset((
    0x102aebf1c, 0x102aebf78, 0x102aebfd0, 0x102aec028,
    0x102aec080, 0x102aec0d8, 0x102aec134, 0x102aec18c,
    0x102aec1e4, 0x102aec240, 0x102aec298, 0x102aec2f0,
    0x102abc740, 0x102aec2f4,
)) | frozenset(0x102aaa7b0 + index * 0x28 for index in range(22))


class Direct10501Probe(ModuleProbe):
    """只替换本实验的随机数输入，保持原生处理器及分发边界。"""

    def __init__(self, *args, **kwargs):
        """在安装 Unicorn 指令钩子之前初始化脱敏站点计数。"""
        self.direct_sites = []
        self.arc4random_calls = 0
        self.capture_registrations = False
        self.registration_records = []
        self.model_thread_attributes = False
        self.thread_attribute_pointer = None
        self.thread_attribute_calls = 0
        self.model_worker_sleep = False
        self.worker_entries = []
        super().__init__(*args, **kwargs)

    def on_instruction(self, cpu, address, size, context):
        """记录固定站点，并有界处理随机数导入与已核对的注册回调。"""
        if address in SITES:
            self.direct_sites.append(SITES[address])
        if self.model_worker_sleep and address in (0x102ad96e0, 0x102ada494, 0x102adba34):
            self.worker_entries.append(hex(address))
        if self.model_worker_sleep and self.imports.get(address) == '_sleep':
            if (cpu.reg_read(UC_ARM64_REG_X0) != 5
                    or cpu.reg_read(UC_ARM64_REG_X30) != 0x102adc778):
                raise RuntimeError('工作线程休眠调用超出固定模型')
            cpu.reg_write(UC_ARM64_REG_X0, 0)
            cpu.reg_write(UC_ARM64_REG_PC, cpu.reg_read(UC_ARM64_REG_X30))
            return
        if self.imports.get(address) == '_arc4random':
            self.arc4random_calls += 1
            cpu.reg_write(UC_ARM64_REG_X0, 0)
            cpu.reg_write(UC_ARM64_REG_PC, cpu.reg_read(UC_ARM64_REG_X30))
            return
        if self.model_thread_attributes and self.imports.get(address) in (
                '_pthread_attr_init', '_pthread_attr_setdetachstate'):
            name = self.imports[address]
            pointer = cpu.reg_read(UC_ARM64_REG_X0)
            return_address = cpu.reg_read(UC_ARM64_REG_X30)
            if name == '_pthread_attr_init':
                if (self.thread_attribute_calls != 0 or return_address != 0x102adc6b0
                        or pointer != cpu.reg_read(UC_ARM64_REG_SP) + 0x18):
                    raise RuntimeError('线程属性初始化超出固定调用模型')
                self.thread_attribute_pointer = pointer
            elif (self.thread_attribute_calls != 1 or return_address != 0x102adc6bc
                  or pointer != self.thread_attribute_pointer
                  or cpu.reg_read(UC_ARM64_REG_X1) != 2):
                raise RuntimeError('线程分离属性超出固定调用模型')
            self.thread_attribute_calls += 1
            cpu.reg_write(UC_ARM64_REG_X0, 0)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if address == self.callback and self.capture_registrations:
            return_address = cpu.reg_read(UC_ARM64_REG_X30)
            if return_address in REGISTRATION_RETURNS:
                command = tuple(cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:4])
                target = cpu.reg_read(UC_ARM64_REG_X4)
                if (not 0x102000000 <= target < 0x103000000
                        or command in self.native_routes):
                    raise RuntimeError('注册回调目标或重复命令与固定样本不符')
                self.native_routes[command] = target
                self.registration_records.append({'command': command,
                                                  'return_address': hex(return_address),
                                                  'target': hex(target)})
                cpu.reg_write(UC_ARM64_REG_X0, 0)
                cpu.reg_write(UC_ARM64_REG_PC, return_address)
                return
        return super().on_instruction(cpu, address, size, context)


def inspect(sample):
    """复现首个注册调用前的真实执行片段，不模拟该回调的注册副作用。"""
    data = read_binary(sample)
    # 固定注册片段使用公开合成函数表，确认下一条命令和处理器地址。
    route_probe = NativeProbe(data)
    route_table, route_slot = route_probe.heap + 0x7000, route_probe.heap + 0x8800
    route_probe.cpu.mem_write(route_table + 0xe40, struct.pack('<Q', route_slot))
    route_probe.cpu.mem_write(route_slot, struct.pack('<Q', route_probe.callback))
    route_probe.cpu.reg_write(UC_ARM64_REG_X24, route_table)
    route_probe.run(0x102aebef4, stop=0x102aebf18)
    if [route_probe.cpu.reg_read(register) for register in
            (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
             UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X8)] != [
            1, 1, 1, 0, 0x102aecee0, route_probe.callback]:
        raise RuntimeError('处理器内注册的下一条原生命令与固定样本不符')
    probe, _, _ = load_modules(data, probe_class=Direct10501Probe)
    config, field, value = probe.heap + 0x3000, probe.heap + 0x4000, probe.heap + 0x5000
    probe.cpu.mem_write(config + 0x38, struct.pack('<Q', field))
    probe.cpu.mem_write(field, struct.pack('<QQ', value, 5))
    probe.run(0x102ae93a8, (config, 0), stop=0x102aebf18)
    registration_args = [probe.cpu.reg_read(register) for register in
                         (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                          UC_ARM64_REG_X3, UC_ARM64_REG_X4)]
    if (registration_args != [1, 1, 1, 0, 0x102aecee0]
            or probe.direct_sites != ['x17_from_input', 'runtime_byte_write']
            or probe.arc4random_calls != 1):
        raise RuntimeError('10501 合成切片的首个注册调用或到达站点发生变化')
    # 第二个独立实例只模拟已核对的 36 个注册返回点，停在第一个线程属性导入前。
    continued, _, _ = load_modules(data, probe_class=Direct10501Probe)
    continued_config, continued_field, continued_value = (
        continued.heap + 0x3000, continued.heap + 0x4000, continued.heap + 0x5000)
    continued.cpu.mem_write(continued_config + 0x38, struct.pack('<Q', continued_field))
    continued.cpu.mem_write(continued_field, struct.pack('<QQ', continued_value, 5))
    continued.capture_registrations = True
    continued.run(0x102ae93a8, (continued_config, 0),
                  stop=0x104431b8c)
    attr_pointer = continued.cpu.reg_read(UC_ARM64_REG_X0)
    attr_return = continued.cpu.reg_read(UC_ARM64_REG_X30)
    attr_stack = continued.cpu.reg_read(UC_ARM64_REG_SP)
    if (len(continued.registration_records) != 36
            or continued.imports.get(0x104431b8c) != '_pthread_attr_init'
            or attr_return != 0x102adc6b0
            or attr_pointer != attr_stack + 0x18
            or set(record['return_address'] for record in continued.registration_records) !=
            set(hex(address) for address in REGISTRATION_RETURNS)
            or continued.registration_records[0]['command'] != (1, 1, 1, 0)
            or continued.registration_records[-1]['command'] != (1, 11, 23, 0)
            or continued.direct_sites != ['x17_from_input', 'runtime_byte_write']
            or continued.arc4random_calls != 1):
        raise RuntimeError('10501 注册模型的执行站点或注册清单发生变化')
    # 第三个实例只为两个已核对的属性接口返回合成成功，在线程创建前停下。
    thread_probe, _, _ = load_modules(data, probe_class=Direct10501Probe)
    thread_config, thread_field, thread_value = (
        thread_probe.heap + 0x3000, thread_probe.heap + 0x4000, thread_probe.heap + 0x5000)
    thread_probe.cpu.mem_write(thread_config + 0x38, struct.pack('<Q', thread_field))
    thread_probe.cpu.mem_write(thread_field, struct.pack('<QQ', thread_value, 5))
    thread_probe.capture_registrations = True
    thread_probe.model_thread_attributes = True
    thread_probe.run(0x102ae93a8, (thread_config, 0), stop=0x104431c40)
    thread_cpu = thread_probe.cpu
    thread_stack = thread_cpu.reg_read(UC_ARM64_REG_SP)
    thread_argument = thread_cpu.reg_read(UC_ARM64_REG_X3)
    if (thread_probe.thread_attribute_calls != 2
            or len(thread_probe.registration_records) != 36
            or thread_cpu.reg_read(UC_ARM64_REG_X30) != 0x102adc6d4
            or thread_cpu.reg_read(UC_ARM64_REG_X0) != thread_stack + 0x10
            or thread_cpu.reg_read(UC_ARM64_REG_X1) != thread_probe.thread_attribute_pointer
            or thread_cpu.reg_read(UC_ARM64_REG_X2) != 0x102adc70c
            or thread_argument != 0
            or thread_probe.direct_sites != ['x17_from_input', 'runtime_byte_write']):
        raise RuntimeError('10501 线程创建调用形状或到达站点发生变化')
    # 不创建线程；仅隔离调用已核对的入口，休眠返回后停在首个 Objective-C 消息前。
    thread_probe.model_worker_sleep = True
    thread_probe.run(0x102adc70c, (0,), stop=0x104431844)
    worker_cpu = thread_probe.cpu
    selector = thread_probe.cstring(worker_cpu.reg_read(UC_ARM64_REG_X1))
    class_reference = struct.unpack('<Q', worker_cpu.mem_read(0x1062b3550, 8))[0]
    if (worker_cpu.reg_read(UC_ARM64_REG_X30) != 0x102ad9658
            or worker_cpu.reg_read(UC_ARM64_REG_X0) != 0
            or selector != b'stringWithFormat:'
            or class_reference != 0
            or thread_probe.worker_entries != ['0x102ad96e0']):
        raise RuntimeError('10501 工作入口的首个消息边界发生变化')
    return {
        'binary_sha256': EXPECTED_SHA256,
        'scope': 'direct synthetic 10501 handler call; not full Objective-C initialization',
        'handler': '0x102ae93a8',
        'synthetic_config_field_offset': '+0x38',
        'arc4random_model': 'returns zero at observed import calls',
        'native_route_registration': {'command': [1, 1, 1, 0], 'handler': '0x102aecee0',
                                      'registration_site': '0x102aebf18'},
        'boundary': {'kind': 'before_registration_callback', 'site': '0x102aebf18',
                     'arguments': registration_args[:4],
                     'reached_sites': probe.direct_sites,
                     'arc4random_calls': probe.arc4random_calls},
        'registration_callback_executed': False,
        'bounded_registration_model': {
            'count': len(continued.registration_records),
            'first_command': continued.registration_records[0]['command'],
            'last_command': continued.registration_records[-1]['command'],
            'next_boundary': '_pthread_attr_init',
            'pthread_attr_argument': 'sp+0x18',
            'pthread_attr_call_return': hex(attr_return),
            'reached_sites': continued.direct_sites,
            'registration_callbacks_modeled': True,
            'pthread_attr_init_executed': False,
        },
        'bounded_thread_attribute_model': {
            'synthetic_success_returns': 2,
            'detach_state': 2,
            'pthread_create_site': '0x104431c40',
            'pthread_create_return': '0x102adc6d4',
            'thread_handle_argument': 'sp+0x10',
            'attribute_argument': 'sp+0x18',
            'thread_entry': '0x102adc70c',
            'thread_argument_nonzero': bool(thread_argument),
            'pthread_create_executed': False,
            'reached_sites': thread_probe.direct_sites,
        },
        'isolated_worker_entry': {
            'entry': '0x102adc70c',
            'sleep_seconds': 5,
            'sleep_return_modeled': True,
            'first_function': '0x102ad96e0',
            'boundary': '_objc_msgSend',
            'call_return': '0x102ad9658',
            'selector': 'stringWithFormat:',
            'receiver_present_in_unbound_image': False,
            'class_reference_bound_in_isolated_image': False,
            'objc_message_executed': False,
        },
        'config_table_lookup_reached': False,
        'sdk_constructor_reached': False,
        'real_initialization_observed': False,
        'signer_available': False,
    }


def main():
    """输出不含配置内容或凭据的固定样本执行边界。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    args = parser.parse_args()
    print(json.dumps(inspect(args.sample), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
