"""离线执行 lvm_llc_core 的真实注册处理函数，报告注册后的下一个初始化边界。"""
import argparse
import json
import plistlib
import struct
from unittest.mock import patch
from zipfile import ZipFile

from unicorn import UcError
from unicorn.arm64_const import UC_ARM64_REG_D0, UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X8, UC_ARM64_REG_X9, UC_ARM64_REG_X19, UC_ARM64_REG_X20, UC_ARM64_REG_X30

import probe_sds_slice as slice_probe
from guest_empty_state import STATE_ROOT
from module_container import parse_container
from probe_native import ARGUMENT_REGISTERS, EXPECTED_SHA256, read_binary
from probe_core_registry import CoreRegistryProbe
from probe_unified_boundary import MissingLinkedFunction, load_module
from probe_unified_router_init import RouterInitProbe
from probe_vm import MissingCommand

HANDLER_LLC = 0x102ab4068
HANDLER_PATH_OBJECT = 0x102aed450
INSTALLER_CJSON = 0x102ac6f94
SLOT_ALLOC = 0x106686fc8
SLOT_FREE = 0x106686fd0
DEFAULT_ALLOC = 0x1053bc078
DEFAULT_FREE = 0x1053bb838
IMPL1_SELECTOR = 0x1068f7689
# (类名, 类地址, 实现, _objc_getClass 返回地址, _sel_registerName 返回地址, _class_getClassMethod 返回地址)
BRIDGE_SITES = (
    (b'_dklasdm23jsdafImpl1', 0x10643e488, 0x102aefeb8, 0x102a98b3c, 0x102a98b4c, 0x102a98b5c),
    (b'_dklasdm23jsdafImpl2', 0x10643f158, 0x102b9a718, 0x102a98c8c, 0x102a98c9c, 0x102a98cac),
    (b'_dklasdm23jsdafImpl7', 0x10643e618, 0x102b4340c, 0x102a98dd0, 0x102a98de0, 0x102a98df0),
)


class LLCInitProbe(RouterInitProbe):
    """建模 cJSON 钩子与 _dklasdm23jsdafImplN 桥接，其余依赖继续沿用现有边界模型。"""

    def __init__(self, *args, **kwargs):
        """核对桥接类元数据并缓存实现地址，不执行其方法。"""
        super().__init__(*args, **kwargs)
        self.nsstring_class = self.synthetic_string_receiver
        self.llc_handler_entered = False
        self.llc_handler_returned = False
        self.last_vm_status = None
        self.last_vm_diagnostic = None
        self.sdk_context_from_slice = None
        self.synthetic_state_stat_calls = 0
        self.null_stat_calls = 0
        self.null_mkdir_calls = 0
        self.task_path_trace = {'lookup_input_is_llc_module': None, 'lookup_record_present': None,
                                'zero_output_writes': [], 'numbers_after_lookup': None,
                                'path_builder_numbers': None, 'metadata_dispatch_ids': [],
                                'metadata_dispatch_result_present': [],
                                'bridge_lookup_source_present': [], 'command_lookup_arguments_present': [],
                                'source_lookup_dispatch_ids': [], 'source_lookup_result_present': [],
                                'primary_path_present': None, 'path_check_result': None,
                                'secondary_lookup_result_present': None, 'task_object_path_present': None,
                                'task_object_numbers': None, 'final_task_path_present': None,
                                'path_object_result_present': None}
        self.synthetic_state_stat_hits = 0
        self.synthetic_state_mkdir_calls = 0
        self.synthetic_state_path = None
        self.unmodeled_stat_shape = None
        self.state_files = {}
        self.closed_state_files = {}
        self.file_modes = {}
        self.read_state_files = {}
        self.state_dirs = {STATE_ROOT}
        self.open_dirs = {}
        self.bridge_sites = {}
        for name, class_addr, implementation, _, _, _ in BRIDGE_SITES:
            cls = self.image_classes.get(name)
            if cls != class_addr:
                raise RuntimeError(f'桥接类 {name.decode()} 地址与主程序元数据不符')
            metaclass = struct.unpack('<Q', self.cpu.mem_read(cls, 8))[0]
            ro = struct.unpack('<Q', self.cpu.mem_read(metaclass + 32, 8))[0] & ~7
            methods = struct.unpack('<Q', self.cpu.mem_read(ro + 32, 8))[0]
            entry_size, count = struct.unpack('<II', self.cpu.mem_read(methods, 8))
            if (entry_size, count) != (24, 1):
                raise RuntimeError('桥接类方法表格式不符')
            method_name, _, method_impl = struct.unpack('<QQQ', self.cpu.mem_read(methods + 8, 24))
            if self.cstring(method_name) != b'ksdjk23dskm:' or method_impl != implementation:
                raise RuntimeError('桥接类方法实现与主程序元数据不符')
            self.bridge_sites[class_addr] = {'name': name, 'implementation': implementation}
        self.bridge_get_class_returns = {site[3]: site[1] for site in BRIDGE_SITES}
        self.bridge_sel_returns = {site[4]: site[1] for site in BRIDGE_SITES}
        self.bridge_method_returns = {site[5]: site[1] for site in BRIDGE_SITES}

    def run(self, entry, arguments=(), stop=None):
        """记录前置切片中真实构造器的返回对象，以复核原始全局写入。"""
        result = super().run(entry, arguments, stop)
        if entry == 0x102a71164:
            if self.sdk_context_from_slice is not None:
                raise RuntimeError('SDK 上下文构造器在前置切片中重复调用')
            self.sdk_context_from_slice = result
        return result

    def on_instruction(self, cpu, address, size, context):
        """只在已核对的调用点执行桥接；其他 ObjC 查询仍由父类边界拒绝。"""
        if address == HANDLER_LLC:
            self.llc_handler_entered = True
        elif self.llc_handler_entered and address == 0x102b92340:
            self.llc_handler_returned = True
        name = self.imports.get(address)
        return_address = cpu.reg_read(UC_ARM64_REG_X30)
        a, b, c = (cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:3])
        if address == 0x102a98e30:
            self.task_path_trace['lookup_input_is_llc_module'] = bool(a) and self.cstring(a) == b'lvm_llc_core'
        elif address in (0x102a98f9c, 0x102a98fb8, 0x102a98fd0):
            self.task_path_trace['bridge_lookup_source_present'].append(a != 0)
        elif address == 0x102aa434c:
            self.task_path_trace['command_lookup_arguments_present'].append([
                cpu.reg_read(UC_ARM64_REG_X9) != 0, cpu.reg_read(UC_ARM64_REG_X8) != 0])
        elif address == 0x102aa43cc:
            self.task_path_trace['source_lookup_dispatch_ids'].append(
                [cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:4]])
        elif address == 0x102aa43d0:
            self.task_path_trace['source_lookup_result_present'].append(a != 0)
        elif address == 0x102a99080:
            self.task_path_trace['metadata_dispatch_ids'].append(
                [cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:4]])
        elif address == 0x102a99084:
            self.task_path_trace['metadata_dispatch_result_present'].append(a != 0)
        elif address == 0x102a99174:
            self.task_path_trace['lookup_record_present'] = a != 0
        elif address in (0x102a99200, 0x102a99208):
            self.task_path_trace['zero_output_writes'].append(hex(address))
        elif address == 0x102a66f34:
            stack_pointer = cpu.reg_read(UC_ARM64_REG_SP)
            self.task_path_trace['numbers_after_lookup'] = list(struct.unpack('<II', cpu.mem_read(stack_pointer + 0x18, 8)))
        elif address == 0x102a66f80:
            self.task_path_trace['primary_path_present'] = a != 0
        elif address == 0x102a66f90:
            self.task_path_trace['path_check_result'] = a if a <= 3 else None
        elif address == 0x102a66fa4:
            self.task_path_trace['secondary_lookup_result_present'] = a != 0
        elif address == 0x102a66b34:
            task = cpu.reg_read(UC_ARM64_REG_X19)
            path_pointer, first, second = struct.unpack('<QQQ', cpu.mem_read(task, 24))
            self.task_path_trace['task_object_path_present'] = path_pointer != 0
            self.task_path_trace['task_object_numbers'] = [first, second]
        elif address == 0x102a66b54:
            self.task_path_trace['final_task_path_present'] = a != 0
        elif address == 0x102aafa64:
            self.task_path_trace['path_object_result_present'] = a != 0
        elif address == 0x102ab22e4 and self.task_path_trace['numbers_after_lookup'] is not None:
            self.task_path_trace['path_builder_numbers'] = [b, c]
        if address == self.callback + 0x200:
            route = self.module_routes.get((2, 6, 22, 0))
            if route and self.route_frames and self.route_frames[-1]['module'] == 'lvm_llc_core':
                self.last_vm_status = a
                engine = route[0]
                vm_context = struct.unpack('<Q', cpu.mem_read(engine, 8))[0]
                self.last_vm_diagnostic = list(struct.unpack('<II', cpu.mem_read(vm_context + 0x58, 8))) if vm_context else None
        if name == '_mkdir' and a == 0:
            if self.errno_slot is None:
                raise RuntimeError('NULL mkdir 缺少 errno 槽')
            # 本机 Darwin mkdir(NULL, mode) 返回 -1/EFAULT；不创建目录。
            cpu.mem_write(self.errno_slot, struct.pack('<I', 14))
            self.null_mkdir_calls += 1
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0xffffffffffffffff)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_fopen' and a == 0:
            raise RuntimeError('任务文件 fopen 收到空路径；停止在未定义的平台行为前')
        if name == '_stat':
            if a == 0:
                if not b or self.errno_slot is None:
                    raise RuntimeError('NULL stat 缺少缓冲区或 errno 槽')
                # 本机 Darwin stat(NULL, buffer) 返回 -1/EFAULT；此处不读取空路径。
                cpu.mem_write(self.errno_slot, struct.pack('<I', 14))
                self.null_stat_calls += 1
                cpu.reg_write(ARGUMENT_REGISTERS[0], 0xffffffffffffffff)
                cpu.reg_write(UC_ARM64_REG_PC, return_address)
                return
            path = self.cstring(a)
            if not path.startswith(STATE_ROOT):
                # IPA 资源等其他路径交还父类模型。
                return super().on_instruction(cpu, address, size, context)
            # 两个目录检查调用点会在目录名后带单个斜杠；目录状态按同一路径判断。
            checked_path = path[:-1] if return_address in (0x102a681b4, 0x102a68230) and path.endswith(b'/') else path
            suffix = checked_path[len(STATE_ROOT) + 1:]
            state_path = checked_path == STATE_ROOT or (checked_path.startswith(STATE_ROOT + b'/') and suffix
                                                 and all(part not in (b'', b'.', b'..') for part in suffix.split(b'/')))
            if return_address == 0x102aafb28:
                # 此样本还会查询以合成根开头的 43 字节派生路径；只在该固定形态下按空状态处理。
                state_path = state_path or (len(path) == 43
                                            and b'..' not in path[len(STATE_ROOT):]
                                            and all(32 <= value < 127 for value in path[len(STATE_ROOT):]))
            elif return_address in (0x102a66ba4, 0x102ab2180, 0x102ab0dd4, 0x102ab0e54, 0x102a6835c, 0x102ab0ec8):
                # 任务文件路径：.utask_64/<数字>[/<数字>@<数字>]、.utask_64/tmp[/<数字>]；空状态目录下同样不存在。
                parts = suffix.split(b'/')
                state_path = state_path and parts[0] == b'.utask_64' and (
                    (len(parts) == 2 and parts[1] == b'tmp')
                    or (len(parts) == 2 and parts[1].isdigit())
                    or (len(parts) == 3 and parts[1] == b'tmp' and parts[2].isdigit())
                    or (len(parts) == 3 and parts[1].isdigit()
                        and len(parts[2].split(b'@')) == 2 and all(part.isdigit() and part for part in parts[2].split(b'@'))))
            elif return_address in (0x102ab0518, 0x102ab22b4, 0x102a681b4, 0x102a68230,
                                    0x102a97304, 0x102ab0c48):
                # readdir 得到的名称拼接后再次 stat；只接受合成根下无跳转的路径。
                state_path = state_path and checked_path.startswith(STATE_ROOT + b'/')
            else:
                state_path = False
            if not state_path or not b or self.errno_slot is None:
                self.unmodeled_stat_shape = {
                    'bytes': len(path),
                    'equals_state_root': path == STATE_ROOT,
                    'starts_with_state_root': path.startswith(STATE_ROOT),
                    'starts_with_state_child_prefix': path.startswith(STATE_ROOT + b'/'),
                    'relative_component_lengths': [len(part) for part in path[len(STATE_ROOT) + 1:].split(b'/')] if path.startswith(STATE_ROOT + b'/') else [],
                    'tracked_file': path in self.closed_state_files,
                    'tracked_directory': path in self.state_dirs,
                    'equals_synthetic_context_argument': path == slice_probe.DIRECTORY,
                    'starts_with_synthetic_context_argument': path.startswith(slice_probe.DIRECTORY),
                    'absolute': path.startswith(b'/'),
                }
                raise RuntimeError('stat 请求不在合成空状态目录内')
            if checked_path in self.closed_state_files or checked_path in self.state_dirs:
                stack_pointer = cpu.reg_read(UC_ARM64_REG_SP)
                known_call = ((return_address == 0x102a6835c and b == stack_pointer)
                              or (return_address == 0x102ab0ec8 and b == stack_pointer + 0x28)
                              or (return_address == 0x102ab0518 and b == stack_pointer + 0x18)
                              or (return_address in (0x102ab22b4, 0x102a681b4, 0x102a68230)
                                  and b == stack_pointer + 0x10)
                              or (return_address == 0x102a97304 and b == stack_pointer + 0x10))
                known_call = known_call or (return_address == 0x102ab0c48 and b == stack_pointer + 0x38)
                if not known_call or (checked_path in self.closed_state_files and checked_path not in self.file_modes):
                    self.unmodeled_stat_shape = {'return_address': hex(return_address), 'known_call': known_call,
                                                 'known_mode': checked_path in self.file_modes}
                    raise RuntimeError('stat 请求命中尚未建模的合成状态文件调用点')
                # Darwin arm64 的 struct stat 为 144 字节；当前调用点只读取 +4 的 st_mode 最低位。
                metadata = bytearray(144)
                mode = (0o100000 | self.file_modes[checked_path]) if checked_path in self.closed_state_files else 0o040755
                struct.pack_into('<H', metadata, 4, mode)
                if checked_path in self.closed_state_files:
                    struct.pack_into('<q', metadata, 96, len(self.closed_state_files[checked_path]))
                cpu.mem_write(b, bytes(metadata))
                self.synthetic_state_stat_hits += 1
                cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
                cpu.reg_write(UC_ARM64_REG_PC, return_address)
                return
            self.synthetic_state_path = checked_path
            cpu.mem_write(self.errno_slot, struct.pack('<I', 2))
            self.synthetic_state_stat_calls += 1
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0xffffffffffffffff)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_mkdir' and return_address in (0x102aafb38, 0x102ab2190, 0x102ab0de4,
                                                  0x102ab22c4, 0x102a681c4, 0x102a68240):
            expected_mode = 0o777 if return_address == 0x102aafb38 else 0o755
            requested_path = self.cstring(a)
            allowed_trailing_slash = (return_address in (0x102a681c4, 0x102a68240)
                                      and self.synthetic_state_path is not None
                                      and requested_path == self.synthetic_state_path + b'/')
            if (self.synthetic_state_path is None
                    or (requested_path != self.synthetic_state_path and not allowed_trailing_slash)
                    or b != expected_mode):
                raise RuntimeError('mkdir 请求与已核对的合成状态路径或模式不符')
            self.synthetic_state_mkdir_calls += 1
            self.state_dirs.add(self.synthetic_state_path)
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_opendir' and return_address in (0x102ab02dc, 0x102ab05fc):
            path = self.cstring(a)
            if path not in self.state_dirs:
                raise RuntimeError('opendir 目标不是已创建的合成目录')
            prefix = path + b'/'
            children = sorted(item[len(prefix):] for item in self.state_dirs | self.closed_state_files.keys()
                              if item.startswith(prefix) and b'/' not in item[len(prefix):])
            if any(not child or len(child) > 255 for child in children):
                raise RuntimeError('opendir 子项超出 Darwin dirent 模型')
            handle = self.allocate(8)
            self.open_dirs[handle] = {'path': path, 'entries': [b'.', b'..'] + children, 'cursor': 0,
                                      'entry': self.allocate(1048)}
            cpu.reg_write(ARGUMENT_REGISTERS[0], handle)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_readdir' and return_address in (0x102ab02e8, 0x102ab0330, 0x102ab0348,
                                                      0x102ab0674, 0x102ab06b8):
            directory = self.open_dirs.get(a)
            if directory is None:
                raise RuntimeError('readdir 句柄不属于合成目录')
            cursor = directory['cursor']
            if cursor == len(directory['entries']):
                result = 0
            else:
                entry = directory['entries'][cursor]
                metadata = bytearray(1048)
                struct.pack_into('<H', metadata, 16, (24 + len(entry) + 7) & ~7)
                struct.pack_into('<H', metadata, 18, len(entry))
                metadata[20] = 4 if entry in (b'.', b'..') or directory['path'] + b'/' + entry in self.state_dirs else 8
                metadata[21:21 + len(entry)] = entry
                cpu.mem_write(directory['entry'], bytes(metadata))
                directory['cursor'] += 1
                result = directory['entry']
            cpu.reg_write(ARGUMENT_REGISTERS[0], result)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_closedir' and return_address in (0x102ab0378, 0x102ab0730, 0x102ab075c):
            if a not in self.open_dirs:
                raise RuntimeError('closedir 句柄不属于合成目录')
            del self.open_dirs[a]
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_dispatch_semaphore_create':
            # 单线程切片：信号量仅提供合成句柄，与既有 pthread 锁先例一致。
            cpu.reg_write(ARGUMENT_REGISTERS[0], self.allocate(8))
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name in ('_dispatch_semaphore_wait', '_dispatch_semaphore_signal'):
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '___exp10' and return_address == 0x102ac7568:
            value = struct.unpack('<d', struct.pack('<Q', cpu.reg_read(UC_ARM64_REG_D0)))[0]
            result = 10.0 ** value
            cpu.reg_write(UC_ARM64_REG_D0, struct.unpack('<Q', struct.pack('<d', result))[0])
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_rename' and return_address == 0x102ab0e70:
            if not self.cstring(a).startswith(STATE_ROOT + b'/.utask_64/') or not self.cstring(b).startswith(STATE_ROOT + b'/.utask_64/'):
                raise RuntimeError('rename 请求超出合成状态目录')
            if self.cstring(a) not in self.closed_state_files or self.cstring(b) in self.closed_state_files:
                raise RuntimeError('rename 来源不存在或目标已存在于合成状态文件')
            self.closed_state_files[self.cstring(b)] = self.closed_state_files.pop(self.cstring(a))
            if self.cstring(a) in self.file_modes:
                self.file_modes[self.cstring(b)] = self.file_modes.pop(self.cstring(a))
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_chmod' and return_address == 0x102a68350:
            path = self.cstring(a)
            if not path.startswith(STATE_ROOT + b'/'):
                raise RuntimeError('chmod 请求超出合成状态目录')
            if path not in self.closed_state_files or b != 0x181:
                raise RuntimeError('chmod 目标不是已写入的合成状态文件')
            self.file_modes[path] = b
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_fopen' and return_address in (0x102a66bdc, 0x102a676b8):
            path = self.cstring(a)
            if self.cstring(b) != b'w+' or not path.startswith(STATE_ROOT + b'/') or self.unmodeled_stat_shape:
                raise RuntimeError('fopen 请求超出合成状态文件模型')
            if return_address == 0x102a676b8:
                parts = path[len(STATE_ROOT) + 1:].split(b'/')
                if any(part in (b'', b'.', b'..') for part in parts) or path in self.state_dirs:
                    raise RuntimeError('主线程写入文件路径不是合成根目录内的安全子项')
                if path.rsplit(b'/', 1)[0] not in self.state_dirs:
                    if self.errno_slot is None:
                        self.errno_slot = self.allocate(4)
                    cpu.mem_write(self.errno_slot, struct.pack('<I', 2))
                    cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
                    cpu.reg_write(UC_ARM64_REG_PC, return_address)
                    return
            handle = self.allocate(16)
            self.state_files[handle] = {'path': path, 'data': bytearray()}
            cpu.reg_write(ARGUMENT_REGISTERS[0], handle)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_fopen' and return_address == 0x102a972e8:
            path, mode = self.cstring(a), self.cstring(b)
            if not path.startswith(STATE_ROOT + b'/') or mode not in (b'r', b'rb'):
                raise RuntimeError('只读 fopen 请求超出合成状态目录或已解码模式')
            if path in self.closed_state_files:
                handle = self.allocate(16)
                self.read_state_files[handle] = {'path': path, 'position': 0}
                result = handle
            else:
                if self.errno_slot is None:
                    raise RuntimeError('只读 fopen 缺少 guest errno 槽')
                cpu.mem_write(self.errno_slot, struct.pack('<I', 2))
                result = 0
            cpu.reg_write(ARGUMENT_REGISTERS[0], result)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_fread' and cpu.reg_read(ARGUMENT_REGISTERS[3]) in self.read_state_files:
            handle = cpu.reg_read(ARGUMENT_REGISTERS[3])
            if b == 0 or b * c > 0x1000000:
                raise RuntimeError('合成状态文件 fread 长度超限')
            file = self.read_state_files[handle]
            data = self.closed_state_files[file['path']]
            raw = data[file['position']:file['position'] + b * c]
            cpu.mem_write(a, bytes(raw))
            file['position'] += len(raw)
            cpu.reg_write(ARGUMENT_REGISTERS[0], len(raw) // b)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_fwrite' and return_address in (0x102a66bf8, 0x102a676d4):
            handle = cpu.reg_read(ARGUMENT_REGISTERS[3])
            if handle not in self.state_files or b * c > 0x1000000:
                raise RuntimeError('fwrite 请求超出合成状态文件模型')
            self.state_files[handle]['data'] += bytes(cpu.mem_read(a, b * c))
            cpu.reg_write(ARGUMENT_REGISTERS[0], c)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_fflush' and return_address in (0x102a66c0c, 0x102a676e0) and a in self.state_files:
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_fclose' and return_address in (0x102a66c14, 0x102a676e8) and a in self.state_files:
            file = self.state_files.pop(a)
            self.closed_state_files[file['path']] = file['data']
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_fclose' and a in self.read_state_files:
            del self.read_state_files[a]
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_objc_getClass' and return_address in self.bridge_get_class_returns:
            expected = self.bridge_get_class_returns[return_address]
            if self.cstring(a) != self.bridge_sites[expected]['name']:
                raise RuntimeError('objc_getClass 查询超出已核对类名')
            cpu.reg_write(ARGUMENT_REGISTERS[0], expected)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_sel_registerName' and return_address in self.bridge_sel_returns:
            if self.cstring(a) != b'ksdjk23dskm:':
                raise RuntimeError('sel_registerName 查询超出已核对选择子')
            cpu.reg_write(ARGUMENT_REGISTERS[0], IMPL1_SELECTOR)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_class_getClassMethod' and return_address in self.bridge_method_returns:
            cls = self.bridge_method_returns[return_address]
            if a != cls or b != IMPL1_SELECTOR:
                raise RuntimeError('class_getClassMethod 参数超出已核对桥接')
            method = self.allocate(8)
            self.cpu.mem_write(method, bytes(8))
            cpu.reg_write(ARGUMENT_REGISTERS[0], method)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_objc_msgSend' and a in self.bridge_sites and b == IMPL1_SELECTOR:
            cpu.reg_write(UC_ARM64_REG_PC, self.bridge_sites[a]['implementation'])
            return
        if name == '_objc_msgSend' and self.cstring(b) == b'instancesRespondToSelector:':
            ro = struct.unpack('<Q', cpu.mem_read(a + 32, 8))[0] & ~7
            methods = struct.unpack('<Q', cpu.mem_read(ro + 32, 8))[0]
            entry_size, count = struct.unpack('<II', cpu.mem_read(methods, 8))
            if entry_size != 24:
                raise RuntimeError('类方法表格式不符')
            tested = self.cstring(c)
            result = 0
            for index in range(count):
                name, _, _ = struct.unpack('<QQQ', cpu.mem_read(methods + 8 + index * 24, 24))
                if self.cstring(name) == tested:
                    result = 1
                    break
            cpu.reg_write(ARGUMENT_REGISTERS[0], result)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_NSClassFromString' and (a in self.runtime_objects or a in (0x10574d898, 0x10574d8b8)):
            if a in self.runtime_objects:
                pointer, length = struct.unpack('<QQ', cpu.mem_read(a + 16, 16))
            else:
                pointer, length = struct.unpack('<QQ', cpu.mem_read(a + 16, 16))
            raw = bytes(cpu.mem_read(pointer, length))
            cls = self.image_classes.get(raw)
            if cls is None:
                raise RuntimeError('类查询超出已验证的主程序类')
            cpu.reg_write(ARGUMENT_REGISTERS[0], cls)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        if name == '_objc_msgSend' and a == self.nsstring_class and self.cstring(b) == b'stringWithFormat:' and c == 0x10574d918:
            if a != self.nsstring_class or self.cstring(b) != b'stringWithFormat:' or c != 0x10574d918:
                raise RuntimeError('NSString 消息超出已核对 stringWithFormat 调用点')
            format_ptr, format_len = struct.unpack('<QQ', cpu.mem_read(c + 16, 16))
            if (format_ptr, format_len) != (0x1068f1da4, 2) or bytes(cpu.mem_read(format_ptr, 2)) != b'%s':
                raise RuntimeError('stringWithFormat 格式超出已核对常量')
            stack_pointer = cpu.reg_read(UC_ARM64_REG_SP)
            raw = self.cstring(struct.unpack('<Q', cpu.mem_read(stack_pointer, 8))[0])
            storage = self.allocate(len(raw) + 1)
            cpu.mem_write(storage, raw + b'\0')
            result = self.allocate(32)
            cpu.mem_write(result + 16, struct.pack('<QQ', storage, len(raw)))
            self.runtime_objects.add(result)
            cpu.reg_write(ARGUMENT_REGISTERS[0], result)
            cpu.reg_write(UC_ARM64_REG_PC, return_address)
            return
        return super().on_instruction(cpu, address, size, context)


class RealCoreLLCInitProbe(LLCInitProbe, CoreRegistryProbe):
    """复用 LLC 有界依赖模型，并让核心表安装运行已验证的 POSIX 48 位随机序列。"""

    execution_timeout_us = 60000000


def inspect(sample, real_core_table=False, with_crypto_route=False, with_path_route=False):
    """先准备签名/SDS，再对照真实核心表与可选的原生路由登记。"""
    if with_crypto_route and not real_core_table:
        raise ValueError('原生加密路由对照必须启用真实核心表')
    if with_path_route and not with_crypto_route:
        raise ValueError('路径对象路由对照必须先启用加密路由')
    data = read_binary(sample)
    with ZipFile(sample) as archive:
        resource = archive.read('Payload/Cainiao4iPhone.app/yw_1222.jpg')
        bundle = plistlib.loads(archive.read('Payload/Cainiao4iPhone.app/Info.plist'))['CFBundleIdentifier']
    created = []

    def create_probe(*args, **kwargs):
        """保留单个隔离实例，以便继续原始路由安装。"""
        probe_class = RealCoreLLCInitProbe if real_core_table else LLCInitProbe
        probe = probe_class(*args, scenario='baseline', **kwargs)
        created.append(probe)
        return probe

    with patch.object(slice_probe, 'SDSCoreProbe', create_probe):
        slice_probe.inspect(data, resource, bundle, with_zlib=True, with_sdk_directory=True, with_sample_appkey=True)
    if len(created) != 1:
        raise RuntimeError('隔离探针数量不符')
    probe = created[0]
    try:
        sdk_context = probe.sdk_context_from_slice
        if (sdk_context is None or probe.allocations.get(sdk_context) != 240
                or struct.unpack('<Q', probe.cpu.mem_read(0x1068f9e78, 8))[0] != 0):
            raise RuntimeError('SDK 上下文或原始全局槽与前置切片不符')
        # 原始初始化器 0x102ae9d14 将同一构造器的返回值写入该槽。
        probe.cpu.mem_write(0x1068f9e78, struct.pack('<Q', sdk_context))
        # 建模 dyld 绑定：cJSON 默认钩子槽按 bind 流指向 _malloc/_free（la 槽同样被探针导入模型拦截）。
        probe.cpu.mem_write(DEFAULT_ALLOC, struct.pack('<Q', probe.import_addresses['_malloc']))
        probe.cpu.mem_write(DEFAULT_FREE, struct.pack('<Q', probe.import_addresses['_free']))
        # 执行真实安装器 cJSON_InitHooks(NULL)，把默认钩子复制到运行槽；应用内调用点仍未定位。
        if probe.run(INSTALLER_CJSON, (0,)) != 0:
            raise RuntimeError('cJSON_InitHooks 执行状态不符')
        defaults = (struct.unpack('<Q', probe.cpu.mem_read(DEFAULT_ALLOC, 8))[0],
                    struct.unpack('<Q', probe.cpu.mem_read(DEFAULT_FREE, 8))[0])
        slots = (struct.unpack('<Q', probe.cpu.mem_read(SLOT_ALLOC, 8))[0],
                 struct.unpack('<Q', probe.cpu.mem_read(SLOT_FREE, 8))[0])
        if slots != defaults or slots[0] != probe.import_addresses['_malloc']:
            raise RuntimeError('cJSON 运行槽与默认钩子不符')
        # (1,36,*) 服务对象：注册函数 0x102a730d4 的惰性初始化块调用真实构造器
        # 0x102acd9f0(0x400, 0x102a73260) 并写入 0x1068f5e18；探针按同一参数执行。
        service = probe.run(0x102acd9f0, (0x400, 0x102a73260))
        if not service:
            raise RuntimeError('服务对象构造失败')
        probe.cpu.mem_write(0x1068f5e18, struct.pack('<Q', service))
        # 此探针独立加载的 VM 引擎先需要固定的 lvm_minilibc 依赖。
        _, library_load = load_module(probe, 0x106672500, 65119, 'lvm_minilibc')
        if library_load['load_status'] != 0:
            raise RuntimeError(f'lvm_minilibc 独立加载失败，状态 {library_load["load_status"]}')
        # 加载 lvm_llc_core 引擎，把容器元数据中的业务命令 66020622 接到真实 VM 导出。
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
            raise RuntimeError(f'lvm_llc_core 独立加载失败，状态 {llc_load["load_status"]}')
        probe.module_routes[(2, 6, 22, 0)] = (llc_engine, binding[0]['index'], 'lvm_llc_core')
        # 接上 (1,34,13,0) 的真实处理函数，继续完整初始化。
        probe.native_routes[(1, 34, 13, 0)] = HANDLER_LLC
        probe.native_routes[(1, 1, 8, 0)] = HANDLER_PATH_OBJECT
        # (1,36,1,0) 的注册点 0x102a73178 → 真实处理函数 0x102a73328（模块缓冲分配服务）。
        probe.native_routes[(1, 36, 1, 0)] = 0x102a73328
        router_input = probe.heap
        if real_core_table:
            probe.cpu.mem_write(0x1068f5e40, bytes(8))
            if probe.run(0x102aa9a30) != 1:
                raise RuntimeError('真实核心表安装失败')
            router_input = struct.unpack('<Q', probe.cpu.mem_read(0x1068f5e40, 8))[0]
            callbacks = struct.unpack('<4Q', probe.cpu.mem_read(router_input, 32))
            if callbacks != (0x102aa9658, 0x102aa98d4, 0x102aa973c, 0x102aa9940):
                raise RuntimeError('真实核心表回调地址不符')
            probe.cpu.reg_write(UC_ARM64_REG_X20, 0x1068f5000)
            probe.run(0x102ab41c8, stop=0x102ab43b0)
            root = struct.unpack('<Q', probe.cpu.mem_read(0x1068f7ea0, 8))[0]
            output = probe.allocate(8)
            lookup = probe.run(0x102aa937c, (root, 1, 34, 13, 0, output))
            if lookup != 0 or struct.unpack('<Q', probe.cpu.mem_read(output, 8))[0] != HANDLER_LLC:
                raise RuntimeError('真实核心表未登记 LLC 处理器')
            if with_crypto_route:
                probe.cpu.reg_write(UC_ARM64_REG_X8, callbacks[0])
                probe.run(0x102abc724, stop=0x102abc740)
                probe.cpu.mem_write(output, bytes(8))
                crypto_lookup = probe.run(0x102aa937c, (root, 1, 2, 1, 0, output))
                if crypto_lookup != 0 or struct.unpack('<Q', probe.cpu.mem_read(output, 8))[0] != 0x102abc330:
                    raise RuntimeError('原生加密路由登记未落入真实核心表')
            if with_path_route:
                probe.cpu.reg_write(UC_ARM64_REG_X8, callbacks[0])
                probe.run(0x102aec170, stop=0x102aec18c)
                probe.cpu.mem_write(output, bytes(8))
                path_lookup = probe.run(0x102aa937c, (root, 1, 1, 8, 0, output))
                if path_lookup != 0 or struct.unpack('<Q', probe.cpu.mem_read(output, 8))[0] != HANDLER_PATH_OBJECT:
                    raise RuntimeError('原生路径对象路由登记未落入真实核心表')
        probe.observed_commands.clear()
        prior_module_calls = len(probe.completed_module_calls)
        boundary = None
        try:
            probe.run(0x102b9803c, (router_input,))
            boundary = {'kind': 'returned_to_stop'}
        except MissingCommand:
            boundary = {'kind': 'uninitialized_command', 'ids': probe.missing_command,
                        'pc': hex(probe.cpu.reg_read(UC_ARM64_REG_PC)), 'return_address': hex(probe.cpu.reg_read(UC_ARM64_REG_X30))}
        except MissingLinkedFunction:
            boundary = {'kind': 'linked_function_executed', 'symbol': probe.linked_execution}
        except UcError as stopped:
            boundary = {'kind': 'unmapped_memory', 'error': str(stopped), 'pc': hex(probe.cpu.reg_read(UC_ARM64_REG_PC)),
                        'fault': probe.memory_fault, 'return_address': hex(probe.cpu.reg_read(UC_ARM64_REG_X30)),
                        'registers': [hex(probe.cpu.reg_read(r)) for r in ARGUMENT_REGISTERS[:4]]}
        except RuntimeError as stopped:
            pc = probe.cpu.reg_read(UC_ARM64_REG_PC)
            boundary = {'kind': 'runtime_stop', 'error': str(stopped), 'pc': hex(pc),
                        'import': probe.imports.get(pc),
                        'return_address': hex(probe.cpu.reg_read(UC_ARM64_REG_X30))}
            if probe.imports.get(pc) == '_stat':
                boundary['stat_path_shape'] = probe.unmodeled_stat_shape
        expected = [
            (2, 19, 2, 1), (2, 19, 7, 1), (2, 19, 8, 1),
            (2, 19, 1, 1), (2, 19, 3, 1), (2, 19, 4, 1),
            (2, 19, 5, 1), (2, 4, 1, 1), (2, 29, 1, 1),
            (2, 29, 2, 1), (2, 29, 3, 1), (2, 29, 4, 1),
            (2, 1, 1, 0), (2, 1, 8, 0), (2, 1, 9, 0),
            (2, 1, 10, 0), (2, 1, 13, 0), (2, 1, 17, 0),
            (2, 1, 18, 0), (2, 1, 19, 0), (2, 1, 20, 0),
            (2, 1, 25, 0),
        ]
        records = probe.registration_records
        if not real_core_table and [command for command, _ in records] != expected:
            raise RuntimeError(f'前置注册顺序与证据不符: {records!r}')
        stream = [command for command in probe.observed_commands if command != [1, 37, 1, 1]]
        if (not probe.llc_handler_entered or
                (not real_core_table and (not stream or stream[0] != [1, 34, 13, 0]))):
            raise RuntimeError(f'LLC 分发未在命令流首位: {stream[:8]!r}')
        gate = bytes(probe.cpu.mem_read(0x1069c15b8, 1))[0]
        router = struct.unpack('<Q', probe.cpu.mem_read(0x1068fe200, 8))[0]
        return {
            'binary_sha256': EXPECTED_SHA256,
            'scope': 'bounded native Unified init continuation into real lvm_llc_core registration',
            'entry': '0x102b9803c',
            'real_core_table': real_core_table,
            'native_crypto_registration_prefix_executed': with_crypto_route,
            'native_path_registration_prefix_executed': with_path_route,
            'llc_handler': hex(HANDLER_LLC),
            'path_object_handler': hex(HANDLER_PATH_OBJECT),
            'sdk_context_global_linked_from_slice': True,
            'synthetic_state_stat_calls': probe.synthetic_state_stat_calls,
            'null_stat_calls': probe.null_stat_calls,
            'null_mkdir_calls': probe.null_mkdir_calls,
            'task_path_trace': probe.task_path_trace,
            'synthetic_state_stat_hits': probe.synthetic_state_stat_hits,
            'synthetic_state_mkdir_calls': probe.synthetic_state_mkdir_calls,
            'unmodeled_stat_shape': probe.unmodeled_stat_shape,
            'llc_handler_entered': probe.llc_handler_entered,
            'llc_handler_returned': probe.llc_handler_returned,
            'llc_handler_chain_reached': 'descriptor callback 0x102bac1d8 -> registrar 0x102a66ca8 -> cJSON metadata parse',
            'registrations': [{'ids': list(command), 'handler': hex(target)} for command, target in records],
            'cjson_hooks': {
                'installer': hex(INSTALLER_CJSON),
                'installer_executed_with_null': True,
                'installer_status': 0,
                'default_slots': {'alloc': hex(DEFAULT_ALLOC), 'free': hex(DEFAULT_FREE)},
                'default_bind_symbols': ['_malloc', '_free'],
                'runtime_slots_match_defaults': slots == defaults,
                'app_internal_call_site_of_installer': 'not yet identified',
            },
            'bridge': {
                'selector': 'ksdjk23dskm:',
                'classes': [{'name': site[0].decode('ascii'), 'class_address': hex(site[1]), 'implementation': hex(site[2])} for site in BRIDGE_SITES],
                'implementations_executed_natively': True,
                'returned_opaque_value_not_exported': True,
            },
            'execution_boundary': boundary,
            'last_vm_status': probe.last_vm_status,
            'last_vm_diagnostic': probe.last_vm_diagnostic,
            'independent_module_load_status': {'lvm_minilibc': library_load['load_status'], 'lvm_llc_core': llc_load['load_status']},
            'module_routes': [list(k) for k in probe.module_routes],
            'native_routes': [list(k) for k in probe.native_routes],
            'observed_commands': probe.observed_commands,
            'gate_flag_at_stop': gate,
            'router_slot_at_stop': hex(router),
            'completed_module_calls': len(probe.completed_module_calls),
            'module_calls_during_router_init': len(probe.completed_module_calls) - prior_module_calls,
            'llc_registration_complete': False,
            'sdk_initialization_complete': False,
            'security_factors_generated': False,
            'signature_generated': False,
            'network_requests_sent': 0,
            'private_values_exported': False,
        }
    finally:
        probe.appkey = None
        if probe.candidate is not None:
            probe.candidate[:] = bytes(len(probe.candidate))
            probe.candidate.clear()
        created.clear()


def main():
    """仅输出地址、命令编号与初始化边界，不输出候选、密钥或账号数据。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    parser.add_argument('--real-core-table', action='store_true', help='用原生核心表和登记片段替代合成注册回调')
    parser.add_argument('--with-crypto-route', action='store_true', help='追加已定位的 (1,2,1,0) 原生登记片段')
    parser.add_argument('--with-path-route', action='store_true', help='追加已定位的 (1,1,8,0) 原生登记片段')
    args = parser.parse_args()
    print(json.dumps(inspect(args.sample, args.real_core_table, args.with_crypto_route, args.with_path_route), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
