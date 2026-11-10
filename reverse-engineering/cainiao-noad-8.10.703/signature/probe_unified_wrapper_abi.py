"""用固定 IPA 的两段原生指令核对 Unified 包装器向 (7,1,2,0) 转发的参数。"""
import argparse
import json
import struct

from unicorn.arm64_const import (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                                 UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5,
                                 UC_ARM64_REG_X6, UC_ARM64_REG_X7, UC_ARM64_REG_X8,
                                 UC_ARM64_REG_X9, UC_ARM64_REG_X11, UC_ARM64_REG_X17,
                                 UC_ARM64_REG_X19, UC_ARM64_REG_X20,
                                 UC_ARM64_REG_X21, UC_ARM64_REG_X27, UC_ARM64_REG_X28,
                                 UC_ARM64_REG_X29, UC_ARM64_REG_SP)

from probe_native import ARGUMENT_REGISTERS, EXPECTED_SHA256, NativeProbe, read_binary


def inspect(sample):
    """核对内外层 payload、十进制分发器及插件安装器的有界原生 ABI。"""
    probe = NativeProbe(read_binary(sample))
    pair = probe.heap + 0x300
    first, second, error = probe.heap + 0x500, probe.heap + 0x700, probe.heap + 0x900
    probe.cpu.mem_write(pair, struct.pack('<QQ', first, second))
    probe.run(0x102b3d39c, (pair, error), stop=0x102b3d4ac)
    if (probe.cpu.reg_read(UC_ARM64_REG_X21), probe.cpu.reg_read(UC_ARM64_REG_X19)) != (pair, error):
        raise RuntimeError('Unified 包装入口未按原生指令保存输入与错误指针')
    # 0x102b3d4ac 是另一导入调用；从其后一条指令独立进入已观察的非空分支。
    probe.run(0x102b3d4b0, stop=0x102b3d528)
    registers = [probe.cpu.reg_read(register) for register in
                 (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2,
                  UC_ARM64_REG_X3, UC_ARM64_REG_X4, UC_ARM64_REG_X5, UC_ARM64_REG_X8)]
    payload = struct.unpack('<QQ', probe.cpu.mem_read(registers[4], 16))
    if registers[:4] != [7, 1, 2, 0] or registers[5] != error or payload != (first, second):
        raise RuntimeError('Unified 包装器的命令或双指针 payload 与原生指令不符')
    if registers[6] != probe.callback + 8:
        raise RuntimeError('Unified 分发目标与合成函数表不符')
    outer = NativeProbe(read_binary(sample))
    stack = outer.stack + 0xff000
    # 外层函数序言执行后的 x29 与 sp 关系由 0x102b593cc..0x102b593e8 确定。
    outer.cpu.reg_write(UC_ARM64_REG_X29, stack + 0x260)
    outer.run(0x102b5a02c, stop=0x102b5a08c)
    outer_command = outer.cpu.reg_read(UC_ARM64_REG_X0)
    outer_input = outer.cpu.reg_read(UC_ARM64_REG_X1)
    outer_output = outer.cpu.reg_read(UC_ARM64_REG_X2)
    outer_pair = struct.unpack('<QQ', outer.cpu.mem_read(outer_input, 16))
    if (outer.cpu.reg_read(UC_ARM64_REG_SP), outer_command, outer_input, outer_output, outer_pair) != (
            stack, 0x11eba, stack + 0x1e8, stack + 0x1e0, (stack + 0xd0, stack + 0x1b0)):
        raise RuntimeError('Unified 外层命令或栈内双指针对象与原生指令不符')
    # 单独执行已确认的公共十进制分发器；不把它冒充为该全局槽的实测值。
    outer.run(0x102ae03ac, (outer_command, outer_input, outer_output), stop=0x102aa973c)
    forwarded = [outer.cpu.reg_read(register) for register in ARGUMENT_REGISTERS]
    if forwarded != [7, 34, 2, 1, outer_input, outer_output]:
        raise RuntimeError('Unified 外层命令经公共分发器拆分后的 ABI 不符')
    # 管理对象字段使用公开合成指针，只验证直接分支的传参机制。
    manager, plugin = probe.heap + 0xa00, probe.heap + 0xb00
    probe.cpu.mem_write(manager + 0x28, struct.pack('<Q', 0x102ae03ac))
    probe.cpu.reg_write(UC_ARM64_REG_X21, manager)
    probe.cpu.reg_write(UC_ARM64_REG_X20, plugin)
    probe.cpu.reg_write(UC_ARM64_REG_X28, 0)
    probe.run(0x102bf0fac, stop=0x102bf0ffc)
    message_args = [probe.cpu.reg_read(register) for register in
                    (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3)]
    if (struct.unpack('<Q', probe.cpu.mem_read(0x106241d98, 8))[0] != 0x104e937ba
            or bytes(probe.cpu.mem_read(0x104e937ba, 18)) != b'initializePlugin:\0'
            or struct.unpack('<Q', probe.cpu.mem_read(0x10625e6e0, 8))[0] != 0x104eea78c
            or bytes(probe.cpu.mem_read(0x104eea78c, 28)) != b'performSelector:withObject:\0'):
        raise RuntimeError('插件调用点的 selector 内容与固定样本不符')
    if message_args != [plugin, 0x104eea78c, 0x104e937ba, 0x102ae03ac]:
        raise RuntimeError('插件管理器的直接分支未传递已核对的 selector 与函数指针')
    # 另一条分支经两次 Objective-C retain；只以公开合成返回值逐段核对记录布局。
    record_probe = NativeProbe(read_binary(sample))
    record_manager, record_plugin = record_probe.heap + 0x1200, record_probe.heap + 0x1400
    first_field, second_field = record_probe.heap + 0x1600, record_probe.heap + 0x1800
    record_probe.cpu.mem_write(record_manager + 0x18,
                               struct.pack('<QQQ', first_field, second_field, 0x102ae03ac))
    record_probe.cpu.reg_write(UC_ARM64_REG_X21, record_manager)
    record_probe.cpu.reg_write(UC_ARM64_REG_X20, record_plugin)
    record_probe.cpu.reg_write(UC_ARM64_REG_X28, 1)
    record_probe.run(0x102bf0fac, stop=0x102bf0fc8)
    if (record_probe.cpu.reg_read(UC_ARM64_REG_X0) != first_field
            or struct.unpack('<Q', record_probe.cpu.mem_read(record_probe.stack + 0xff000 + 0x50, 8))[0] != 0x102ae03ac):
        raise RuntimeError('管理器三指针分支首个字段与原生指令不符')
    record_probe.run(0x102bf0fcc, (first_field,), stop=0x102bf0fd8)
    if record_probe.cpu.reg_read(UC_ARM64_REG_X0) != second_field:
        raise RuntimeError('管理器三指针分支第二字段与原生指令不符')
    record_probe.run(0x102bf0fdc, (second_field,), stop=0x102bf0ffc)
    record_pointer = record_probe.cpu.reg_read(UC_ARM64_REG_X3)
    if (record_pointer != record_probe.stack + 0xff000 + 0x50
            or struct.unpack('<QQQ', record_probe.cpu.mem_read(record_pointer, 24)) !=
            (0x102ae03ac, first_field, second_field)):
        raise RuntimeError('管理器三指针记录布局与原生指令不符')
    # 类方法表与两个 getter 的原生短片段共同核对记录字段的公开名称和偏移。
    method_list = 0x105e1ed38
    for index, name, target in ((14, b'authCode\0', 0x102bf30f4),
                                (16, b'customBundlePath\0', 0x102bf31fc)):
        name_pointer, _, implementation = struct.unpack(
            '<QQQ', record_probe.cpu.mem_read(method_list + 8 + 24 * index, 24))
        if implementation != target or bytes(record_probe.cpu.mem_read(name_pointer, len(name))) != name:
            raise RuntimeError('管理器字段 getter 的 Objective-C 元数据与固定样本不符')
    record_probe.cpu.reg_write(UC_ARM64_REG_X8, record_manager)
    record_probe.cpu.reg_write(UC_ARM64_REG_X9, 0xa0)
    record_probe.run(0x102bf3140, stop=0x102bf3150)
    if record_probe.cpu.reg_read(UC_ARM64_REG_X0) != first_field:
        raise RuntimeError('authCode getter 未读取管理器 +0x18')
    record_probe.cpu.mem_write(record_probe.stack + 0xff000 + 0xc, struct.pack('<I', 0xd6))
    record_probe.run(0x102bf3248, (record_manager,), stop=0x102bf325c)
    if record_probe.cpu.reg_read(UC_ARM64_REG_X0) != second_field:
        raise RuntimeError('customBundlePath getter 未读取管理器 +0x20')
    # 只执行固定字符串解码和消息调用前片段，不模拟 getMetaInfo 或字符串比较。
    condition_probe = NativeProbe(read_binary(sample))
    condition_probe.run(0x102bf0bbc, stop=0x102bf0bf8)
    condition_probe.run(0x102bf0bf8, stop=0x102bf0c34)
    if (bytes(condition_probe.cpu.mem_read(0x1068ff671, 5)) != b'Main\0'
            or bytes(condition_probe.cpu.mem_read(0x1068ff66b, 5)) != b'name\0'):
        raise RuntimeError('插件管理器分支使用的解码字符串与固定样本不符')
    for slot, expected in ((0x1062338b8, b'getMetaInfo\0'),
                           (0x106257480, b'objectForKeyedSubscript:\0'),
                           (0x106245080, b'isEqualToString:\0')):
        pointer = struct.unpack('<Q', condition_probe.cpu.mem_read(slot, 8))[0]
        if bytes(condition_probe.cpu.mem_read(pointer, len(expected))) != expected:
            raise RuntimeError('插件管理器分支的 Objective-C selector 与固定样本不符')
    condition_probe.run(0x102bf0f84, (condition_probe.heap + 0x1a00,), stop=0x102bf0f9c)
    if (condition_probe.cpu.reg_read(UC_ARM64_REG_X1) != 0x104e9d154
            or condition_probe.cpu.reg_read(UC_ARM64_REG_X2) != 0x105754d38):
        raise RuntimeError('插件管理器分支未比较元信息名称与 Main')
    # MainPlugin 的 getMetaInfo 仅执行至首个 Objective-C 调用，再单独核对字典首项的原生准备指令。
    metadata_probe = NativeProbe(read_binary(sample))
    method_name, _, method_target = struct.unpack(
        '<QQQ', metadata_probe.cpu.mem_read(0x105e06700 + 8, 24))
    if (struct.unpack('<Q', metadata_probe.cpu.mem_read(0x105e066d0, 8))[0] != 0x1050391dc
            or bytes(metadata_probe.cpu.mem_read(0x1050391dc, 11)) != b'MainPlugin\0'
            or bytes(metadata_probe.cpu.mem_read(method_name, 12)) != b'getMetaInfo\0'
            or method_target != 0x102a84558):
        raise RuntimeError('MainPlugin getMetaInfo 的 Objective-C 元数据与固定样本不符')
    metadata_probe.run(0x102a84558, (metadata_probe.heap + 0x2000,), stop=0x102a84a1c)
    if (bytes(metadata_probe.cpu.mem_read(0x1068f639e, 5)) != b'Main\0'
            or bytes(metadata_probe.cpu.mem_read(0x1068f63a4, 5)) != b'name\0'):
        raise RuntimeError('MainPlugin 元信息解码的 name/Main 字符串与固定样本不符')
    metadata_probe.run(0x102a84d64, stop=0x102a84d84)
    metadata_stack = metadata_probe.stack + 0xff000
    if (struct.unpack('<Q', metadata_probe.cpu.mem_read(metadata_stack + 0x28, 8))[0] != 0x10574e5f8
            or struct.unpack('<Q', metadata_probe.cpu.mem_read(metadata_stack + 0x48, 8))[0] != 0x10574e618):
        raise RuntimeError('MainPlugin 元信息字典首项的键值指针不符')
    metadata_probe.run(0x102a84e00, stop=0x102a84e10)
    dictionary_selector = struct.unpack('<Q', metadata_probe.cpu.mem_read(0x106222da0, 8))[0]
    if (bytes(metadata_probe.cpu.mem_read(dictionary_selector, 37)) !=
            b'dictionaryWithObjects:forKeys:count:\0'
            or [metadata_probe.cpu.reg_read(register) for register in
                (UC_ARM64_REG_X2, UC_ARM64_REG_X3, UC_ARM64_REG_X4)] !=
            [metadata_stack + 0x48, metadata_stack + 0x28, 4]):
        raise RuntimeError('MainPlugin 元信息字典的数组与计数参数不符')
    # 独立执行目标方法至写入之后，不模拟 Objective-C performSelector 的返回行为。
    probe.run(0x102b6d0b0, (plugin, message_args[2], message_args[3]), stop=0x102b6d150)
    installed = struct.unpack('<Q', probe.cpu.mem_read(0x1068fbe50, 8))[0]
    if installed != 0x102ae03ac:
        raise RuntimeError('MiddleTierPlugin 未将输入函数指针写入 Unified 分发槽')
    # 类元数据指向 OpenInterfaceLibrary 的 init 与 loadPlugin 实现；分别验证清零和返回值回写。
    if (bytes(probe.cpu.mem_read(0x10503a331, 21)) != b'OpenInterfaceLibrary\0'
            or struct.unpack('<Q', probe.cpu.mem_read(0x105e1ed10, 8))[0] != 0x105e1ed38
            or struct.unpack('<Q', probe.cpu.mem_read(0x105e1ed50, 8))[0] != 0x102bef3c4
            or bytes(probe.cpu.mem_read(0x104eb2ebb, 36)) != b'loadPlugin:loadDependency:erroInfo:\0'
            or struct.unpack('<Q', probe.cpu.mem_read(0x105e1edc8, 8))[0] != 0x102bf0ae4):
        raise RuntimeError('OpenInterfaceLibrary 元数据与固定样本不符')
    probe.cpu.reg_write(UC_ARM64_REG_X19, manager)
    probe.run(0x102bef4a0, stop=0x102bef4a4)
    if struct.unpack('<Q', probe.cpu.mem_read(manager + 0x28, 8))[0] != 0:
        raise RuntimeError('OpenInterfaceLibrary init 未清空 router 字段')
    probe.cpu.reg_write(UC_ARM64_REG_X21, manager)
    probe.cpu.reg_write(UC_ARM64_REG_X27, 1)
    probe.cpu.reg_write(UC_ARM64_REG_X28, 0x102ae03ac)
    probe.run(0x102bf1040, stop=0x102bf104c)
    if struct.unpack('<Q', probe.cpu.mem_read(manager + 0x28, 8))[0] != 0x102ae03ac:
        raise RuntimeError('OpenInterfaceLibrary 未把插件返回值写入 router 字段')
    # MainPlugin 的一次性初始化块调用指定类与 selector；公开合成双指针只核对参数形状。
    initializer = NativeProbe(read_binary(sample))
    if (struct.unpack('<Q', initializer.cpu.mem_read(0x1062c0040, 8))[0] != 0x10643dfb0
            or struct.unpack('<Q', initializer.cpu.mem_read(0x10643dfd0, 8))[0] != 0x105e07c50
            or bytes(initializer.cpu.mem_read(0x105039530, 28)) != b'SecurityGuardOpenInitialize\0'
            or struct.unpack('<Q', initializer.cpu.mem_read(0x106255e10, 8))[0] != 0x104c67af1
            or bytes(initializer.cpu.mem_read(0x104c67af1, 4)) != b'new\0'
            or struct.unpack('<Q', initializer.cpu.mem_read(0x106241d10, 8))[0] != 0x104e93592
            or bytes(initializer.cpu.mem_read(0x104e93592, 33)) != b'initialize:withCustomBundlePath:\0'):
        raise RuntimeError('MainPlugin 初始化块的类或 selector 与固定样本不符')
    # 公开初始化方法只转发参数；私有方法在 authCode 为空时选择包内值，不读取该值内容。
    init_methods = 0x105e07c98
    public_method = struct.unpack('<QQQ', initializer.cpu.mem_read(init_methods + 8, 24))
    private_method = struct.unpack('<QQQ', initializer.cpu.mem_read(init_methods + 8 + 8 * 24, 24))
    if (public_method[2] != 0x102aba764 or private_method[2] != 0x102abb5f4
            or bytes(initializer.cpu.mem_read(public_method[0], 33)) !=
            b'initialize:withCustomBundlePath:\0'
            or bytes(initializer.cpu.mem_read(private_method[0], 40)) !=
            b'privateInitialize:withCustomBundlePath:\0'):
        raise RuntimeError('SecurityGuardOpenInitialize 的公开和私有方法元数据不符')
    auth_arg, path_arg, shared_instance = (initializer.heap + 0x2100,
                                           initializer.heap + 0x2200, initializer.heap + 0x2300)
    initializer.cpu.reg_write(UC_ARM64_REG_X21, shared_instance)
    initializer.cpu.reg_write(UC_ARM64_REG_X20, auth_arg)
    initializer.cpu.reg_write(UC_ARM64_REG_X19, path_arg)
    initializer.run(0x102aba7f8, stop=0x102aba80c)
    if [initializer.cpu.reg_read(register) for register in
            (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3)] != [
            shared_instance, 0x104ef68a9, auth_arg, path_arg]:
        raise RuntimeError('公开初始化方法未原样转发 authCode 和自定义路径')
    private_probe = NativeProbe(read_binary(sample))
    private_probe.run(0x102abb614, (shared_instance, 0, auth_arg, path_arg), stop=0x102abb620)
    private_stack = private_probe.stack + 0xff000
    if (private_probe.cpu.reg_read(UC_ARM64_REG_X20) != path_arg
            or struct.unpack('<Q', private_probe.cpu.mem_read(private_stack + 0x48, 8))[0] != auth_arg):
        raise RuntimeError('私有初始化方法未保存输入参数')
    private_probe.run(0x102abbbbc, stop=0x102abbbd4)
    if struct.unpack('<Q', private_probe.cpu.mem_read(private_stack + 0x38, 8))[0] != auth_arg:
        raise RuntimeError('私有初始化方法未保留非空 authCode')
    private_probe.cpu.mem_write(private_stack + 0x48, struct.pack('<Q', 0))
    private_probe.run(0x102abbbbc, stop=0x102abbbd4)
    if struct.unpack('<Q', private_probe.cpu.mem_read(private_stack + 0x38, 8))[0] != 0x104926de0:
        raise RuntimeError('私有初始化方法的空 authCode 分支未选择包内值')
    # 以公开合成指针和长度验证 authCode 结构进入 10501 参数表，不执行 strlen 或 SDK 命令。
    config_probe = NativeProbe(read_binary(sample))
    config_stack = config_probe.stack + 0xff000
    config_auth = config_probe.heap + 0x2100
    config_probe.cpu.reg_write(UC_ARM64_REG_X29, config_stack + 0x1c0)
    config_probe.cpu.mem_write(config_stack + 0x38, struct.pack('<Q', config_auth))
    config_probe.run(0x102abbd9c, stop=0x102abbda4)
    config_probe.run(0x102abbda8, (4,), stop=0x102abbdb0)
    if (struct.unpack('<Q', config_probe.cpu.mem_read(config_stack + 0x130, 8))[0] != config_auth
            or struct.unpack('<I', config_probe.cpu.mem_read(config_stack + 0x138, 4))[0] != 5):
        raise RuntimeError('私有初始化方法的 authCode 指针和长度结构不符')
    config_probe.run(0x102abbe58, stop=0x102abbe9c)
    if (struct.unpack('<I', config_probe.cpu.mem_read(config_stack + 0x68, 4))[0] != 3
            or struct.unpack('<Q', config_probe.cpu.mem_read(config_stack + 0xa0, 8))[0] !=
            config_stack + 0x130):
        raise RuntimeError('authCode 结构未进入初始化命令参数表')
    config_probe.cpu.mem_write(0x1068f6788, struct.pack('<Q', 0x102ae03ac))
    config_probe.run(0x102abbedc, stop=0x102abbef0)
    if [config_probe.cpu.reg_read(register) for register in
            (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X8)] != [
            0x2905, config_stack + 0x68, 0, 0x102ae03ac]:
        raise RuntimeError('私有初始化方法的 10501 分发 ABI 不符')
    config_probe.capture_dispatcher = True
    config_probe.run(0x102ae03ac, (0x2905, config_stack + 0x68, 0))
    routed_command = config_probe.records[-1]
    config_probe.capture_dispatcher = False
    config_probe.run(0x102ae0930)
    registered_handler = [record for record in config_probe.records if
                          record['ids'] == [1, 5, 1, 1] and
                          record['argument4'] == '0x102ae93a8']
    if (routed_command['ids'] != [1, 5, 1, 1]
            or routed_command['argument4'] != hex(config_stack + 0x68)
            or len(registered_handler) != 1):
        raise RuntimeError('10501 拆分结果或初始化处理器注册不符')
    # 10501 处理器只执行两个读取片段，核对 authCode 指针进入 SDK 构造器 x7。
    handler_probe = NativeProbe(read_binary(sample))
    handler_input, auth_field = handler_probe.heap + 0x2400, handler_probe.heap + 0x2500
    handler_auth, other_field = handler_probe.heap + 0x2600, handler_probe.heap + 0x2700
    handler_probe.cpu.mem_write(handler_input + 0x38, struct.pack('<Q', auth_field))
    handler_probe.cpu.mem_write(auth_field, struct.pack('<Q', handler_auth))
    handler_probe.cpu.reg_write(UC_ARM64_REG_X17, handler_input)
    handler_probe.cpu.reg_write(UC_ARM64_REG_X11, other_field)
    handler_probe.run(0x102ae9b48, stop=0x102ae9b64)
    handler_stack = handler_probe.stack + 0xff000
    if struct.unpack('<QQ', handler_probe.cpu.mem_read(handler_stack + 0xe8, 16)) != (
            handler_auth, other_field):
        raise RuntimeError('10501 处理器未从配置 +0x38 读取 authCode 字段')
    handler_probe.run(0x102aeb308, stop=0x102aeb30c)
    if (handler_probe.cpu.reg_read(UC_ARM64_REG_X7) != handler_auth
            or handler_probe.cpu.reg_read(UC_ARM64_REG_X6) != other_field):
        raise RuntimeError('SDK 构造器调用前的 authCode 参数与处理器输入不符')
    handler_probe.cpu.mem_write(handler_stack + 0xd8, struct.pack('<Q', other_field))
    handler_probe.run(0x102aeb2e8, stop=0x102aeb2f0)
    if struct.unpack('<Q', handler_probe.cpu.mem_read(handler_stack, 8))[0] != other_field:
        raise RuntimeError('SDK 构造器首个栈参数未来自处理器 sp+0xd8')
    # SDK 构造器的 x7 与第一个栈参数分别进入 +0x98 和 +0xa8 包装路径。
    constructor_probe = NativeProbe(read_binary(sample))
    constructor_auth = constructor_probe.heap + 0x2800
    constructor_stack_arg = constructor_probe.heap + 0x2900
    constructor_context = constructor_probe.heap + 0x2a00
    constructor_wrapped = constructor_probe.heap + 0x2b00
    constructor_probe.cpu.reg_write(UC_ARM64_REG_X7, constructor_auth)
    constructor_probe.cpu.reg_write(UC_ARM64_REG_X6, constructor_stack_arg)
    constructor_probe.run(0x102a71184, stop=0x102a711a4)
    constructor_probe.cpu.reg_write(UC_ARM64_REG_X19, constructor_context)
    constructor_probe.run(0x102a71280, stop=0x102a71288)
    if (constructor_probe.cpu.reg_read(UC_ARM64_REG_X0) != constructor_auth
            or constructor_probe.cpu.reg_read(UC_ARM64_REG_X1) != 1):
        raise RuntimeError('SDK 构造器未将 authCode 送入 flag=1 包装工厂')
    constructor_probe.run(0x102a7128c, (constructor_wrapped,), stop=0x102a71290)
    if struct.unpack('<Q', constructor_probe.cpu.mem_read(constructor_context + 0x98, 8))[0] != constructor_wrapped:
        raise RuntimeError('SDK 构造器未把 authCode 包装结果写入 +0x98')
    constructor_stack = constructor_probe.stack + 0xff000
    constructor_probe.cpu.reg_write(UC_ARM64_REG_X29, constructor_stack + 0x70)
    constructor_probe.cpu.mem_write(constructor_stack + 0x80,
                                    struct.pack('<QQ', constructor_stack_arg, 0))
    constructor_probe.run(0x102a711cc, stop=0x102a711d4)
    constructor_probe.run(0x102a71290, stop=0x102a71298)
    if (constructor_probe.cpu.reg_read(UC_ARM64_REG_X0) != constructor_stack_arg
            or constructor_probe.cpu.reg_read(UC_ARM64_REG_X1) != 1):
        raise RuntimeError('SDK 构造器 +0xa8 的包装输入并非独立栈参数')
    constructor_probe.run(0x102a7129c, (constructor_wrapped + 8,), stop=0x102a712a0)
    if struct.unpack('<Q', constructor_probe.cpu.mem_read(constructor_context + 0xa8, 8))[0] != constructor_wrapped + 8:
        raise RuntimeError('SDK 构造器未把独立栈参数的包装结果写入 +0xa8')
    # 状态机两个有界片段用公开合成表核对 +0xa8 栈参数的条件来源。
    table_probe = NativeProbe(read_binary(sample))
    table_stack = table_probe.stack + 0xff000
    config_object = table_probe.heap + 0x3000
    config_table = table_probe.heap + 0x4000
    config_value = table_probe.heap + 0x5000
    state_index = 0x7a
    table_probe.cpu.mem_write(table_stack + 0x1ec, struct.pack('<I', state_index))
    table_probe.cpu.mem_write(config_object + ((state_index ^ 0x90) + 0x40),
                              struct.pack('<Q', config_table))
    table_probe.cpu.mem_write(config_table + ((state_index ^ 0x84) << 4),
                              struct.pack('<Q', config_value))
    table_probe.cpu.reg_write(UC_ARM64_REG_X17, config_object)
    table_probe.run(0x102ae9bb4, stop=0x102ae9be0)
    table_probe.run(0x102ae9c34, stop=0x102ae9c60)
    if (struct.unpack('<Q', table_probe.cpu.mem_read(table_stack + 0x68, 8))[0] != config_table
            or struct.unpack('<Q', table_probe.cpu.mem_read(table_stack + 0xd8, 8))[0] != config_value):
        raise RuntimeError('SDK 构造器栈参数的配置表查找与原生指令不符')
    # MainPlugin 先从传入对象 +0x8 取第一参数，并在一次性调用块中捕获该指针。
    plugin_input = initializer.heap + 0x1000
    initializer.cpu.mem_write(plugin_input + 0x8, struct.pack('<QQ', initializer.heap + 0xe00, 0))
    initializer.cpu.reg_write(UC_ARM64_REG_X19, plugin_input)
    initializer.run(0x102a84f4c, stop=0x102a84f50)
    if initializer.cpu.reg_read(UC_ARM64_REG_X20) != initializer.heap + 0xe00:
        raise RuntimeError('MainPlugin 未从输入对象 +0x8 读取初始化参数')
    initializer.run(0x102a84fa8, stop=0x102a84fac)
    if struct.unpack('<Q', initializer.cpu.mem_read(initializer.stack + 0xff000 + 0x30, 8))[0] != initializer.heap + 0xe00:
        raise RuntimeError('MainPlugin 未将输入参数捕获至调用块')
    init_block = initializer.heap + 0xc00
    bundle_arg, init_arg = initializer.heap + 0xd00, initializer.heap + 0xe00
    initializer.cpu.mem_write(init_block + 0x20, struct.pack('<QQ', bundle_arg, init_arg))
    initializer.cpu.reg_write(UC_ARM64_REG_X19, init_block)
    initializer.cpu.reg_write(UC_ARM64_REG_X21, 0x23)
    initializer.run(0x102a85158, (initializer.heap + 0xf00,), stop=0x102a85174)
    init_message = [initializer.cpu.reg_read(register) for register in
                    (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2, UC_ARM64_REG_X3)]
    if init_message != [initializer.heap + 0xf00, 0x104e93592, init_arg, bundle_arg]:
        raise RuntimeError('MainPlugin 初始化块的 Objective-C 参数与原生指令不符')
    initializer.run(0x102a85178, (1,), stop=0x102a85188)
    if struct.unpack('<Q', initializer.cpu.mem_read(0x1068f6370, 8))[0] != 1:
        raise RuntimeError('MainPlugin 初始化成功返回未设置条件槽')
    initializer.run(0x102a85178, (0,), stop=0x102a85188)
    if struct.unpack('<Q', initializer.cpu.mem_read(0x1068f6370, 8))[0] != 0:
        raise RuntimeError('MainPlugin 初始化零返回未清空条件槽')
    # 安装公共分发器后，分别以零和一作为公开合成条件，核对 MainPlugin 的返回值。
    initializer.run(0x102abb85c, stop=0x102abb86c)
    if struct.unpack('<Q', initializer.cpu.mem_read(0x1068f6788, 8))[0] != 0x102ae03ac:
        raise RuntimeError('公共分发器安装点与固定样本不符')
    plugin_returns = []
    for gate in (0, 1):
        initializer.cpu.mem_write(0x1068f6370, struct.pack('<Q', gate))
        initializer.cpu.reg_write(UC_ARM64_REG_X29, initializer.stack + 0xff000 + 0x60)
        initializer.run(0x102a84fc8, stop=0x102a85038)
        initializer.run(0x102a85048, stop=0x102a8504c)
        plugin_returns.append(initializer.cpu.reg_read(UC_ARM64_REG_X0))
    if plugin_returns != [0, 0x102ae03ac]:
        raise RuntimeError('MainPlugin 的条件返回值与原生指令不符')
    return {
        'binary_sha256': EXPECTED_SHA256,
        'entry_to_import_slice': ['0x102b3d39c', '0x102b3d4ac'],
        'post_import_to_dispatch_slice': ['0x102b3d4b0', '0x102b3d528'],
        'command': registers[:4],
        'payload_matches_input_pair': True,
        'error_pointer_forwarded': True,
        'synthetic_dispatch_table_target': True,
        'outer_slice': ['0x102b5a02c', '0x102b5a08c'],
        'outer_command': hex(outer_command),
        'outer_input_pair_stack_offsets': ['sp+0xd0', 'sp+0x1b0'],
        'outer_output_stack_offset': 'sp+0x1e0',
        'common_dispatcher_slice': ['0x102ae03ac', '0x102aa973c'],
        'common_dispatcher_forwarded_command': forwarded[:4],
        'common_dispatcher_preserved_payload_and_output': True,
        'plugin_manager_direct_branch_slice': ['0x102bf0fac', '0x102bf0ffc'],
        'plugin_selector': 'initializePlugin:',
        'plugin_argument_from_synthetic_manager_offset': '+0x28',
        'plugin_manager_record_branch_slices': [
            ['0x102bf0fac', '0x102bf0fc8'], ['0x102bf0fcc', '0x102bf0fd8'],
            ['0x102bf0fdc', '0x102bf0ffc']],
        'plugin_manager_record_fields_if_branch_taken': ['manager+0x28', 'manager+0x18', 'manager+0x20'],
        'plugin_manager_record_field_names': ['router', 'authCode', 'customBundlePath'],
        'plugin_manager_record_branch_metadata_key': 'name',
        'plugin_manager_record_branch_metadata_value': 'Main',
        'main_plugin_metadata_first_prepared_entry': {'name': 'Main'},
        'main_plugin_metadata_decode_slice': ['0x102a84558', '0x102a84a1c'],
        'main_plugin_metadata_dictionary_call_executed': False,
        'real_plugin_metadata_observed': False,
        'manager_field_getter_slices': [
            ['0x102bf3140', '0x102bf3150'], ['0x102bf3248', '0x102bf325c']],
        'real_plugin_manager_record_branch_observed': False,
        'plugin_install_slice': ['0x102b6d0b0', '0x102b6d150'],
        'plugin_installs_supplied_pointer': True,
        'manager_class': 'OpenInterfaceLibrary',
        'manager_init_clears_router_offset_0x28': True,
        'manager_loader_writes_plugin_return_to_router': True,
        'main_plugin_initializer_class': 'SecurityGuardOpenInitialize',
        'main_plugin_initializer_selector': 'initialize:withCustomBundlePath:',
        'public_initialize_forward_slice': ['0x102aba7f8', '0x102aba80c'],
        'private_initialize_input_slice': ['0x102abb614', '0x102abb620'],
        'private_initialize_authcode_choice_slice': ['0x102abbbbc', '0x102abbbd4'],
        'private_initialize_keeps_supplied_authcode': True,
        'private_initialize_uses_embedded_value_if_authcode_absent': True,
        'embedded_authcode_value_read_or_recorded': False,
        'private_init_authcode_field_slices': [
            ['0x102abbd9c', '0x102abbda4'], ['0x102abbda8', '0x102abbdb0']],
        'private_init_config_vector_slice': ['0x102abbe58', '0x102abbe9c'],
        'private_init_dispatch_slice': ['0x102abbedc', '0x102abbef0'],
        'private_init_dispatch_command': '0x2905',
        'private_init_dispatch_expanded_command': [1, 5, 1, 1],
        'private_init_registered_handler': '0x102ae93a8',
        'handler_authcode_read_slice': ['0x102ae9b48', '0x102ae9b64'],
        'handler_constructor_arguments_slice': ['0x102aeb308', '0x102aeb30c'],
        'handler_authcode_forwarded_to_constructor_register': 'x7',
        'handler_constructor_first_stack_argument_source': 'handler sp+0xd8',
        'constructor_authcode_wrapper_slice': ['0x102a71280', '0x102a71288'],
        'constructor_authcode_context_offset': '+0x98',
        'constructor_other_stack_argument_context_offset': '+0xa8',
        'constructor_wrapper_executed_in_this_probe': False,
        'constructor_stack_argument_table_slices': [
            ['0x102ae9bb4', '0x102ae9be0'], ['0x102ae9c34', '0x102ae9c60']],
        'constructor_stack_argument_requires_state_index_at_least': '0x7a',
        'constructor_stack_argument_real_table_observed': False,
        'sdk_constructor_executed_in_this_probe': False,
        'private_init_authcode_field_in_config_vector': True,
        'private_init_sdk_command_executed': False,
        'main_plugin_initializer_arguments_from_block_offset_0x20': True,
        'main_plugin_input_capture_slice': ['0x102a84f4c', '0x102a84f50'],
        'main_plugin_initializer_first_argument_from_input_offset_0x8': True,
        'main_plugin_gate_write_slice': ['0x102a85178', '0x102a85188'],
        'main_plugin_dispatcher_install_slice': ['0x102abb85c', '0x102abb86c'],
        'main_plugin_conditional_return_slice': ['0x102a84fc8', '0x102a85038'],
        'main_plugin_returns_for_synthetic_gate_0_and_1': [hex(value) for value in plugin_returns],
        'real_main_plugin_initializer_result_observed': False,
        'real_plugin_loading_order_observed': False,
        'real_plugin_return_value_observed': False,
        'real_manager_field_or_branch_observed': False,
        'global_slot_target_in_real_initialization_observed': False,
        'outer_to_inner_dispatch_identity_proven': False,
        'full_wrapper_or_real_unified_initialization_executed': False,
        'signer_available': False,
    }


def main():
    """读取摘要锁定的 IPA 并只打印公开的 ABI 验证结果。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    args = parser.parse_args()
    print(json.dumps(inspect(args.sample), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
