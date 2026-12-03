"""在主线程释放队列锁后运行一个原生工作线程，空队列等待时恢复主线程。"""
import argparse
import json
import struct

from unicorn.arm64_const import UC_ARM64_REG_PC, UC_ARM64_REG_SP, UC_ARM64_REG_X8, UC_ARM64_REG_X9, UC_ARM64_REG_X30
from probe_10501_monitor import QueuePrefixProbe, inspect as inspect_monitor
from probe_native import ARGUMENT_REGISTERS
from guest_empty_state import STATE_ROOT


class QueueWorkerProbe(QueuePrefixProbe):
    """用独立 guest 栈和 TLS 有界调度每个队列的第一个工作线程。"""

    execution_timeout_us = 60_000_000

    def __init__(self, *args, expire_delays=False, **kwargs):
        """保留主线程上下文及每个已启动工作线程的暂停上下文。"""
        self.active_worker = None
        self.pending_worker = None
        self.main_frame = None
        self.worker_frames = {}
        self.worker_switches = 0
        self.worker_waits = 0
        self.tasks_started = []
        self.tasks_completed = 0
        self.synthetic_time_ns = 0
        self.timed_waits = 0
        self.timed_waits_parked = 0
        self.expire_delays = expire_delays
        self.worker_stat_checks = []
        self.worker_file_operations = []
        self.worker_created_handles = set()
        self.crc_headers = []
        super().__init__(*args, **kwargs)
        self.instruction_limit = 30_000_000

    def suspend_frame(self, cpu):
        """保存寄存器及线程私有运行时数据，堆和原生队列保持进程共享。"""
        return {'cpu': cpu.context_save(), 'tls': self.tls,
                'route_frames': self.route_frames, 'errno_slot': self.errno_slot}

    def restore_frame(self, cpu, frame):
        """恢复同一线程的寄存器、TLS、VM 回调栈和 errno 存储。"""
        cpu.context_restore(frame['cpu'])
        self.tls = frame['tls']
        self.route_frames = frame['route_frames']
        self.errno_slot = frame['errno_slot']

    def on_instruction(self, cpu, address, size, context):
        """运行真实工作线程的出队及回调指令，在明确等待点切回主线程。"""
        name = self.imports.get(address)
        caller = cpu.reg_read(UC_ARM64_REG_X30)
        a, b, c = (cpu.reg_read(register) for register in ARGUMENT_REGISTERS[:3])
        if address == 0x102a63640:
            length = cpu.reg_read(UC_ARM64_REG_X9) & 0xffffffff
            self.crc_headers.append({'header_length': length, 'input_bound': c & 0xffffffff,
                                     'payload_length_underflows': length < 20})
            if length < 20:
                raise RuntimeError('原生 CRC 路径长度小于 20，继续会产生 32 位减法下溢')
        if self.active_worker is not None and address == 0x102a72138:
            # 回调目标实际位于 x8，参数不读取、不导出。
            target = cpu.reg_read(UC_ARM64_REG_X8)
            if not 0x100000000 <= target < 0x1053b8000:
                raise RuntimeError('队列回调目标超出固定主程序代码范围')
            self.tasks_started.append(hex(target))
        elif self.active_worker is not None and address == 0x102a7213c:
            self.tasks_completed += 1
        if name == '_fopen' and caller == 0x102a97e24 and self.active_worker is not None:
            path, mode = self.cstring(a), self.cstring(b)
            child = path.startswith(STATE_ROOT + b'/') and all(
                part not in (b'', b'.', b'..') for part in path[len(STATE_ROOT) + 1:].split(b'/'))
            if (not child or b != 0x1068f765f or mode not in (b'w', b'wb', b'w+')
                    or path in self.state_dirs):
                raise RuntimeError('工作线程创建空状态文件超出已核对路径或写入模式')
            parent_exists = path.rsplit(b'/', 1)[0] in self.state_dirs
            self.worker_file_operations.append({'operation': 'fopen', 'mode': mode.decode('ascii'),
                                                'within_state_root': True, 'parent_exists': parent_exists})
            result = 0
            if parent_exists:
                result = self.allocate(16)
                data = bytearray()
                self.state_files[result] = {'path': path, 'data': data}
                self.closed_state_files[path] = data
                self.worker_created_handles.add(result)
            else:
                if self.errno_slot is None:
                    self.errno_slot = self.allocate(4)
                cpu.mem_write(self.errno_slot, struct.pack('<I', 2))
            cpu.reg_write(ARGUMENT_REGISTERS[0], result)
            cpu.reg_write(UC_ARM64_REG_PC, caller)
            return
        if name == '_fclose' and caller == 0x102a97e2c and self.active_worker is not None:
            if a not in self.worker_created_handles or a not in self.state_files:
                raise RuntimeError('工作线程关闭的状态文件不是本次创建的句柄')
            file = self.state_files.pop(a)
            self.closed_state_files[file['path']] = file['data']
            self.worker_created_handles.remove(a)
            self.worker_file_operations.append({'operation': 'fclose'})
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, caller)
            return
        if name == '_stat' and caller == 0x102a72e50 and self.active_worker is not None:
            path = self.cstring(a)
            child = path.startswith(STATE_ROOT + b'/') and all(
                part not in (b'', b'.', b'..') for part in path[len(STATE_ROOT) + 1:].split(b'/'))
            if (not child or b != cpu.reg_read(UC_ARM64_REG_SP) + 0x10
                    or path in self.state_dirs or path in self.closed_state_files):
                raise RuntimeError('工作线程状态文件 stat 不符合已声明的缺失文件模型')
            self.worker_stat_checks.append({'bytes': len(path), 'within_state_root': True,
                                            'exists_in_model': False, 'errno': 2})
            if self.errno_slot is None:
                self.errno_slot = self.allocate(4)
            cpu.mem_write(self.errno_slot, struct.pack('<I', 2))
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0xffffffffffffffff)
            cpu.reg_write(UC_ARM64_REG_PC, caller)
            return
        if name in ('_gettimeofday', '_time'):
            seconds, nanoseconds = divmod(self.synthetic_time_ns, 1_000_000_000)
            if a:
                cpu.mem_write(a, struct.pack('<qi4x', seconds, nanoseconds // 1000)
                              if name == '_gettimeofday' else struct.pack('<q', seconds))
            if name == '_gettimeofday' and b:
                cpu.mem_write(b, bytes(8))
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0 if name == '_gettimeofday' else seconds)
            cpu.reg_write(UC_ARM64_REG_PC, caller)
            return
        if name == '_pthread_cond_timedwait' and self.active_worker is not None:
            owner = self.active_worker
            if (caller != 0x102a720ec or (a, b) != (owner + 0x40, owner)
                    or c != cpu.reg_read(UC_ARM64_REG_SP) or self.main_frame is None):
                raise RuntimeError('队列定时等待超出已核对的原生工作线程调用')
            seconds, nanoseconds = struct.unpack('<qq', cpu.mem_read(c, 16))
            queue = struct.unpack('<Q', cpu.mem_read(owner + 0x78, 8))[0]
            count = struct.unpack('<I', cpu.mem_read(queue + 8, 4))[0]
            if not count or seconds < 0 or not 0 <= nanoseconds < 1_000_000_000:
                raise RuntimeError('队列定时等待缺少任务或截止时间非法')
            entries = struct.unpack('<Q', cpu.mem_read(queue, 8))[0]
            task = struct.unpack('<Q', cpu.mem_read(entries, 8))[0]
            task_seconds, task_micros = struct.unpack('<qi', cpu.mem_read(task + 0x10, 12))
            deadline = seconds * 1_000_000_000 + nanoseconds
            if ((seconds, nanoseconds) != (task_seconds, task_micros * 1000)
                    or deadline <= self.synthetic_time_ns):
                raise RuntimeError('定时等待截止时间未匹配队首任务或没有向前推进')
            if not self.expire_delays:
                # 保持截止时间未到；只有后续原生入队通知才恢复该线程，并返回一次被唤醒的 0。
                cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
                cpu.reg_write(UC_ARM64_REG_PC, caller)
                self.worker_frames[owner] = self.suspend_frame(cpu)
                self.restore_frame(cpu, self.main_frame)
                self.main_frame = None
                self.active_worker = None
                self.timed_waits_parked += 1
                return
            # 单线程离线调度期间无其他唤醒者；推进显式合成时钟后返回 Darwin ETIMEDOUT。
            self.synthetic_time_ns = deadline
            self.timed_waits += 1
            cpu.reg_write(ARGUMENT_REGISTERS[0], 60)
            cpu.reg_write(UC_ARM64_REG_PC, caller)
            return
        if name == '_pthread_cond_signal':
            owner = a - 0x40
            if caller != 0x102a7245c or a not in self.queue_conditions or owner not in self.pool_worker_owners:
                raise RuntimeError('队列通知没有对应的已初始化工作线程')
            if self.active_worker is not None:
                raise RuntimeError('工作线程内的队列通知需要继续实现嵌套调度')
            self.pending_worker = owner
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, caller)
            return
        if name == '_pthread_mutex_unlock' and self.pending_worker is not None:
            if self.active_worker is not None or caller != 0x102a72478 or a != self.pending_worker:
                raise RuntimeError('工作线程只能在已核对的主线程队列解锁后开始运行')
            owner = self.pending_worker
            self.pending_worker = None
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, caller)
            self.main_frame = self.suspend_frame(cpu)
            self.active_worker = owner
            self.worker_switches += 1
            index = self.pool_worker_owners.index(owner)
            self.deferred_pool_workers[index]['executed'] = True
            if owner in self.worker_frames:
                self.restore_frame(cpu, self.worker_frames.pop(owner))
            else:
                stack = self.allocate(0x100000)
                self.tls, self.route_frames, self.errno_slot = {}, [], None
                cpu.reg_write(UC_ARM64_REG_SP, stack + 0xff000)
                cpu.reg_write(ARGUMENT_REGISTERS[0], owner)
                cpu.reg_write(UC_ARM64_REG_X30, self.callback + 0x604)
                cpu.reg_write(UC_ARM64_REG_PC, 0x102a72008)
            return
        if name == '_pthread_cond_wait' and self.active_worker is not None:
            owner = self.active_worker
            queue = struct.unpack('<Q', cpu.mem_read(owner + 0x78, 8))[0]
            if (caller != 0x102a72054 or (a, b) != (owner + 0x40, owner)
                    or struct.unpack('<I', cpu.mem_read(queue + 8, 4))[0] != 0
                    or self.main_frame is None):
                raise RuntimeError('工作线程等待不对应空队列和活动主线程')
            cpu.reg_write(ARGUMENT_REGISTERS[0], 0)
            cpu.reg_write(UC_ARM64_REG_PC, caller)
            self.worker_frames[owner] = self.suspend_frame(cpu)
            self.restore_frame(cpu, self.main_frame)
            self.main_frame = None
            self.active_worker = None
            self.worker_waits += 1
            return
        if name == '_pthread_self' and self.active_worker is not None:
            cpu.reg_write(ARGUMENT_REGISTERS[0], self.pool_worker_owners.index(self.active_worker) + 2)
            cpu.reg_write(UC_ARM64_REG_PC, caller)
            return
        if address == self.callback + 0x604:
            raise RuntimeError('原生工作线程意外返回，需核对退出路径')
        return super().on_instruction(cpu, address, size, context)


def inspect(sample, expire_delays=False):
    """在已核对的监控和目录前缀后调度队列，只输出回调代码地址和完成计数。"""
    created = []

    def create_probe(*args, **kwargs):
        """保存单个队列探针以读取上下文切换和原生回调计数。"""
        probe = QueueWorkerProbe(*args, expire_delays=expire_delays, **kwargs)
        created.append(probe)
        return probe

    evidence = inspect_monitor(sample, with_cjson_hooks=True, with_state_root=True,
                               with_embedded_auth=True, probe_class=create_probe)
    if len(created) != 1:
        raise RuntimeError('原生队列调度实验实例数不符')
    probe = created[0]
    evidence['queue_scheduler'] = {
        'schedule': 'main runs until queue unlock; one worker per queue runs until a condition wait',
        'expire_delays_before_main_resumes': expire_delays,
        'switches_to_worker': probe.worker_switches,
        'empty_queue_waits': probe.worker_waits,
        'native_callback_entries': probe.tasks_started,
        'native_callbacks_returned': probe.tasks_completed,
        'timed_waits_expired': probe.timed_waits,
        'timed_waits_parked': probe.timed_waits_parked,
        'synthetic_elapsed_nanoseconds': probe.synthetic_time_ns,
        'worker_stat_checks': probe.worker_stat_checks,
        'worker_file_operations': probe.worker_file_operations,
        'worker_active_at_boundary': probe.active_worker is not None,
        'main_context_suspended': probe.main_frame is not None,
        'per_thread_tls_vm_frames_errno': True,
        'device_schedule_observed': False,
        'instruction_limit_per_run': probe.instruction_limit,
        'timeout_microseconds_per_run': probe.execution_timeout_us,
        'native_crc_headers': probe.crc_headers,
    }
    evidence['scope'] = 'synthetic 10501 continuation with one native worker per queue and explicit synthetic time'
    evidence['synthetic_dependencies'][0] = 'main runs to queue unlock; one worker runs until a condition wait'
    evidence['synthetic_dependencies'][1] = 'background thread 0x102adc70c remains deferred; queue workers tracked separately'
    evidence['synthetic_dependencies'][4] = ('fixed zero arc4random; synthetic wall clock advances to verified task deadlines'
                                            if expire_delays else 'fixed zero arc4random and zero wall clock; timed waits park workers')
    evidence['queue_prefix_runtime']['tasks_executed'] = probe.tasks_completed
    return evidence


def main():
    """运行离线工作线程对照，不联网或输出任务参数。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sample')
    parser.add_argument('--expire-delays', action='store_true', help='对照：主线程暂停期间推进合成时间并执行到期任务')
    args = parser.parse_args()
    print(json.dumps(inspect(args.sample, args.expire_delays), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
