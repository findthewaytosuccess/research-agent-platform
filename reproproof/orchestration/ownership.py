"""Own a single RPC task and its bounded development children."""

import os
import signal
import subprocess
import uuid


def launch(args, **options):
    job = None
    if os.name == "nt":
        import win32job

        job = win32job.CreateJobObject(None, "ReproProof-Pi-" + uuid.uuid4().hex)
        info = win32job.QueryInformationJobObject(
            job, win32job.JobObjectExtendedLimitInformation
        )
        info["BasicLimitInformation"]["LimitFlags"] |= (
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        )
        win32job.SetInformationJobObject(
            job, win32job.JobObjectExtendedLimitInformation, info
        )
    proc = subprocess.Popen(
        args,
        **options,
        start_new_session=os.name != "nt",
        creationflags=(subprocess.CREATE_NO_WINDOW | 4) if job else 0,
    )
    if job:
        import ctypes

        try:
            win32job.AssignProcessToJobObject(job, int(proc._handle))
            resume = ctypes.WinDLL("ntdll").NtResumeProcess
            resume.argtypes = [ctypes.c_void_p]
            if resume(int(proc._handle)) != 0:
                raise OSError("Could not start owned process")
        except BaseException:
            proc.kill()
            proc.wait()
            job.Close()
            raise
    return proc, job


def usage(job):
    if not job:
        return None
    import win32job

    info = win32job.QueryInformationJobObject(
        job, win32job.JobObjectBasicAccountingInformation
    )
    times = [info.get(k) for k in ("TotalUserTime", "TotalKernelTime")]
    if all(isinstance(v, int) for v in times):
        return sum(times) / 10**7
    if all(hasattr(v, "total_seconds") for v in times):
        return sum(v.total_seconds() for v in times)
    return None


def stop(proc, job):
    if job:
        job.Close()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.wait(timeout=5)
