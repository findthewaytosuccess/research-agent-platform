"""OS ownership of a single attempt's process tree, with bounded pipe draining."""

import os
import signal
import subprocess
import sys
import threading
import time
from .bindings import ROOT
from .contracts import Fault, MIB, uid


def _drain(pipe, path):
    with pipe, path.open("xb") as log:
        remaining = MIB - 40
        truncated = False
        while data := pipe.read(65536):
            n = min(remaining, len(data))
            log.write(data[:n])
            remaining -= n
            truncated |= n < len(data)
        if truncated:
            log.write(b"\n[diagnostics truncated at 1 MiB]\n")


class Worker:
    def __init__(self, work, command=None):
        self.work = work
        self.started = time.monotonic()
        self.job = None
        self.threads = []
        # command is an internal test seam, never a binding or CLI parameter.
        command = command or [sys.executable, "-m", "reproproof.research_runtime.worker", str(work)]
        env = {
            k: os.environ[k]
            for k in (
                "PATH",
                "SYSTEMROOT",
                "WINDIR",
                "COMSPEC",
                "TEMP",
                "TMP",
                "USERPROFILE",
                "APPDATA",
                "LOCALAPPDATA",
                "HOME",
                "LANG",
                "LC_ALL",
                "REPROPROOF_PI_HOME",
            )
            if k in os.environ
        }
        env.update(
            PYTHONUTF8="1",
            MPLBACKEND="Agg",
            HF_HUB_OFFLINE="1",
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="1",
        )
        if os.name == "nt":
            try:
                import win32job

                self.job = win32job.CreateJobObject(None, "ReproProof-" + uid())
                info = win32job.QueryInformationJobObject(
                    self.job, win32job.JobObjectExtendedLimitInformation
                )
                info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, info)
            except Exception:
                raise Fault("PROCESS_TREE_UNAVAILABLE") from None
        self.proc = subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            close_fds=True,
            start_new_session=os.name != "nt",
            # Suspend even the venv launcher until it belongs to the job.
            creationflags=(subprocess.CREATE_NO_WINDOW | 4) if os.name == "nt" else 0,
        )
        try:
            if self.job:
                import ctypes

                try:
                    win32job.AssignProcessToJobObject(self.job, int(self.proc._handle))
                    resume = ctypes.WinDLL("ntdll").NtResumeProcess
                    resume.argtypes = [ctypes.c_void_p]
                    if resume(int(self.proc._handle)) != 0:
                        raise OSError()
                except Exception:
                    raise Fault("PROCESS_TREE_UNAVAILABLE") from None
            for stream, label in ((self.proc.stdout, "stdout"), (self.proc.stderr, "stderr")):
                thread = threading.Thread(target=_drain, args=(stream, work / (label + ".log")), daemon=True)
                thread.start()
                self.threads.append(thread)
            self.proc.stdin.write(b"G")
            self.proc.stdin.close()
        except BaseException:
            self.proc.kill()
            self.close(False)
            raise

    def close(self, cooperate):
        if cooperate and self.proc.poll() is None:
            (self.work / "cancel").touch()
            try:
                self.proc.wait(0.35)
            except subprocess.TimeoutExpired:
                pass
        if self.job:
            import win32job

            win32job.TerminateJobObject(self.job, 1)
            end = time.monotonic() + 4
            while win32job.QueryInformationJobObject(self.job, win32job.JobObjectBasicAccountingInformation)[
                "ActiveProcesses"
            ]:
                if time.monotonic() > end:
                    raise Fault("PROCESS_TREE_UNAVAILABLE")
                time.sleep(0.02)
            self.job.Close()
            self.job = None
        else:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.proc.wait(timeout=5)
        for thread in self.threads:
            thread.join(timeout=2)
        return self.proc.returncode
