#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Windows Job Object 沙盒：把命令的进程树装进一个受限 job。"""
import ctypes
import subprocess
from ctypes import wintypes

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll", use_last_error=True)

HANDLE = wintypes.HANDLE
DWORD = wintypes.DWORD
BOOL = wintypes.BOOL

CREATE_SUSPENDED = 0x00000004
PROCESS_SET_QUOTA = 0x0100
PROCESS_TERMINATE = 0x0001
PROCESS_SUSPEND_RESUME = 0x0800

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JobObjectExtendedLimitInformation = 9

# 函数签名
kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
kernel32.CreateJobObjectW.restype = HANDLE
kernel32.SetInformationJobObject.argtypes = [HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD]
kernel32.SetInformationJobObject.restype = BOOL
kernel32.OpenProcess.argtypes = [DWORD, BOOL, DWORD]
kernel32.OpenProcess.restype = HANDLE
kernel32.AssignProcessToJobObject.argtypes = [HANDLE, HANDLE]
kernel32.AssignProcessToJobObject.restype = BOOL
kernel32.CloseHandle.argtypes = [HANDLE]
kernel32.CloseHandle.restype = BOOL
kernel32.TerminateProcess.argtypes = [HANDLE, ctypes.c_uint]
kernel32.TerminateProcess.restype = BOOL
kernel32.TerminateJobObject.argtypes = [HANDLE, ctypes.c_uint]
kernel32.TerminateJobObject.restype = BOOL
ntdll.NtResumeProcess.argtypes = [HANDLE]
ntdll.NtResumeProcess.restype = ctypes.c_long


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [("ReadOperationCount", ctypes.c_ulonglong),
                ("WriteOperationCount", ctypes.c_ulonglong),
                ("OtherOperationCount", ctypes.c_ulonglong),
                ("ReadTransferCount", ctypes.c_ulonglong),
                ("WriteTransferCount", ctypes.c_ulonglong),
                ("OtherTransferCount", ctypes.c_ulonglong)]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", DWORD),
                ("SchedulingClass", DWORD)]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


class JobSandbox:
    def __init__(self, memory_limit_mb: int = 8192, max_processes: int = 16):
        self.handle = kernel32.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = (
            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE |
            JOB_OBJECT_LIMIT_ACTIVE_PROCESS |
            JOB_OBJECT_LIMIT_JOB_MEMORY)
        info.BasicLimitInformation.ActiveProcessLimit = max_processes
        info.JobMemoryLimit = memory_limit_mb * 1024 * 1024
        if not kernel32.SetInformationJobObject(self.handle, JobObjectExtendedLimitInformation,
                                                ctypes.byref(info), ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())

    def run(self, command: str, cwd: str, timeout: int = 90):
        proc = subprocess.Popen(command, shell=True, cwd=cwd,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL)
        hproc = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, proc.pid)
        if hproc:
            kernel32.AssignProcessToJobObject(self.handle, hproc)
            kernel32.CloseHandle(hproc)
        try:
            out, err = proc.communicate(timeout=timeout)
            return {"exit_code": proc.returncode,
                    "stdout": (out or b"").decode("utf-8", "replace")[:4000],
                    "stderr": (err or b"").decode("utf-8", "replace")[:2000]}
        except subprocess.TimeoutExpired:
            kernel32.TerminateJobObject(self.handle, 1)   # 终止整个 job 进程树（含子进程，否则 kill 杀不干净）
            out, err = proc.communicate()
            return {"exit_code": -1,
                    "stdout": (out or b"").decode("utf-8", "replace")[:4000],
                    "stderr": "命令超时(%ds)，已被 job 终止" % timeout}

    def close(self):
        if getattr(self, "handle", None):
            kernel32.CloseHandle(self.handle)
            self.handle = None


if __name__ == "__main__":
    js = JobSandbox()
    r = js.run("echo __JOB_TEST_OK__ && dir", "D:/async-rbench-sandbox")
    print("test1:", r["exit_code"], r["stdout"][:200])
    js.close()
    print("job 关闭完成")
