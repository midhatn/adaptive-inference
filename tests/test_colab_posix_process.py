# SPDX-License-Identifier: Apache-2.0
"""Portable unit tests for adaptive_inference.colab.posix_process (zero skips)."""
from __future__ import annotations

import errno
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from adaptive_inference.colab.posix_process import (
    PR_SET_PDEATHSIG,
    PidReuseError,
    PosixJob,
    PosixOps,
    PosixProcessHandle,
    ProcStat,
    ProcessContainmentError,
    UnsupportedPlatformError,
    is_port_free,
    list_cgroup_pids,
    list_descendant_pids_and_pgids,
    list_pgid_pids,
    make_child_preexec_fn,
    parse_proc_stat,
    read_proc_cgroup,
    read_proc_stat,
)


def _stat_line(
    pid: int,
    comm: str = "strata-q4-lite",
    state: str = "S",
    ppid: int = 1,
    pgid: int | None = None,
    session: int | None = None,
    utime: int = 12,
    stime: int = 4,
    starttime: int = 50000,
) -> str:
    pgid_val = pid if pgid is None else pgid
    sess_val = pgid_val if session is None else session
    # Fields 3..22: state(0) ppid(1) pgrp(2) session(3) tty(4) tpgid(5) flags(6)
    # minflt(7) cminflt(8) majflt(9) cmajflt(10) utime(11) stime(12) cutime(13)
    # cstime(14) priority(15) nice(16) threads(17) itreal(18) starttime(19)
    trailing = [
        state, str(ppid), str(pgid_val), str(sess_val), "0", "-1", "4194304",
        "10", "0", "0", "0", str(utime), str(stime), "0",
        "0", "20", "0", "4", "0", str(starttime),
        "12345678", "2048",
    ]
    return f"{pid} ({comm}) " + " ".join(trailing) + "\n"


class _FakeProcess:
    def __init__(self, pid: int, *, exit_on_sigterm: bool = True, exit_on_sigkill: bool = True):
        self.pid = pid
        self.exit_on_sigterm = exit_on_sigterm
        self.exit_on_sigkill = exit_on_sigkill
        self.returncode: int | None = None
        self.killed = False

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout or 0)
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


class ProcParsingTests(unittest.TestCase):
    def test_parse_proc_stat_handles_spaces_and_parens_in_comm(self):
        line = _stat_line(
            4242,
            comm="worker (IQ3_S) #2 (beta)",
            state="R",
            ppid=100,
            pgid=4200,
            session=4200,
            utime=333,
            stime=77,
            starttime=987654,
        )
        st = parse_proc_stat(line)
        self.assertEqual(st.pid, 4242)
        self.assertEqual(st.comm, "worker (IQ3_S) #2 (beta)")
        self.assertEqual(st.state, "R")
        self.assertEqual(st.ppid, 100)
        self.assertEqual(st.pgid, 4200)
        self.assertEqual(st.session, 4200)
        self.assertEqual(st.utime_ticks, 333)
        self.assertEqual(st.stime_ticks, 77)
        self.assertEqual(st.starttime_ticks, 987654)

    def test_parse_proc_stat_rejects_malformed_inputs(self):
        for bad in ("", "123 no_parens S 1 2", "123 (short) S 1 2 3", "-1 (bad) S " + " 0" * 20):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_proc_stat(bad)

    def test_read_proc_stat_cgroup_and_pgid_enumeration(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc_root = Path(tmp) / "proc"
            for pid, line, cg in (
                (100, _stat_line(100, pgid=100, starttime=111), "0::/jupyter/job1\n"),
                (101, _stat_line(101, ppid=100, pgid=100, starttime=222), "0::/jupyter/job1\n"),
                (102, _stat_line(102, state="Z", ppid=100, pgid=100, starttime=223), "0::/jupyter/job1\n"),
                (200, _stat_line(200, pgid=200, starttime=333), "1:name=systemd:/other\n0::/other\n"),
            ):
                pdir = proc_root / str(pid)
                pdir.mkdir(parents=True)
                (pdir / "stat").write_text(line, encoding="utf-8")
                (pdir / "cgroup").write_text(cg, encoding="utf-8")

            st = read_proc_stat(101, proc_root=proc_root)
            self.assertEqual(st.starttime_ticks, 222)
            self.assertEqual(read_proc_cgroup(100, proc_root=proc_root), "/jupyter/job1")
            self.assertEqual(read_proc_cgroup(200, proc_root=proc_root), "/other")
            self.assertEqual(list_pgid_pids(100, proc_root=proc_root), {100, 101})
            self.assertEqual(list_pgid_pids(100, proc_root=proc_root, include_zombies=True), {100, 101, 102})

    def test_list_cgroup_pids_recursive_and_traversal_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            cg_root = Path(tmp) / "cgroup"
            sub = cg_root / "adaptive" / "worker1"
            nested = sub / "leaf"
            nested.mkdir(parents=True)
            (sub / "cgroup.procs").write_text("501\n502\n", encoding="utf-8")
            (nested / "cgroup.procs").write_text("503\n", encoding="utf-8")

            self.assertEqual(list_cgroup_pids("/adaptive/worker1", cgroup_root=cg_root, recursive=False), {501, 502})
            self.assertEqual(list_cgroup_pids("/adaptive/worker1", cgroup_root=cg_root, recursive=True), {501, 502, 503})
            with self.assertRaises(ValueError):
                list_cgroup_pids("../../outside", cgroup_root=cg_root)

    def test_is_port_free_via_proc_net_tcp_and_connections_fn(self):
        with tempfile.TemporaryDirectory() as tmp:
            net_dir = Path(tmp) / "net"
            net_dir.mkdir()
            # 18098 = 0x46B2, 18100 = 0x46B4, 18099 = 0x46B3
            # 0100007F = 127.0.0.1 (little-endian), 00000000 = 0.0.0.0
            (net_dir / "tcp").write_text(
                "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt uid timeout inode\n"
                "   0: 0100007F:46B2 00000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 123\n"
                "   1: 0100007F:46B3 00000000:0000 06 00000000:00000000 00:00000000 00000000 0 0 124\n"
                "   2: 00000000:46B4 00000000:0000 0A 00000000:00000000 00:00000000 00000000 0 0 125\n",
                encoding="utf-8",
            )
            (net_dir / "tcp6").write_text(
                "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt uid timeout inode\n"
                "   0: 00000000000000000000000000000000:46B5 00000000000000000000000000000000:0000 0A 0 0 0 0 0 126\n",
                encoding="utf-8",
            )
            self.assertFalse(is_port_free(18098, "127.0.0.1", proc_net_root=net_dir))
            self.assertTrue(is_port_free(18099, "127.0.0.1", proc_net_root=net_dir))  # TIME_WAIT (06), not LISTEN
            self.assertFalse(is_port_free(18100, "127.0.0.1", proc_net_root=net_dir))  # 0.0.0.0 wildcard
            self.assertFalse(is_port_free(18101, "127.0.0.1", proc_net_root=net_dir))  # :: wildcard (0x46B5)
            self.assertTrue(is_port_free(18102, "127.0.0.1", proc_net_root=net_dir))

        fake_conns = lambda: [
            SimpleNamespace(status="LISTEN", laddr=SimpleNamespace(ip="127.0.0.1", port=18098)),
            SimpleNamespace(status="ESTABLISHED", laddr=SimpleNamespace(ip="127.0.0.1", port=18110)),
        ]
        self.assertFalse(is_port_free(18098, "127.0.0.1", connections_fn=fake_conns))
        self.assertTrue(is_port_free(18110, "127.0.0.1", connections_fn=fake_conns))

    def test_list_descendant_pids_and_pgids_walks_new_session_tree_safely(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc_root = Path(tmp) / "proc"
            proc_root.mkdir()
            # Non-numeric and malformed entries must be ignored safely
            (proc_root / "self").mkdir()
            (proc_root / "meminfo").write_text("MemTotal: 1024 kB\n", encoding="utf-8")
            (proc_root / "998").mkdir()
            (proc_root / "998" / "stat").write_text("corrupt stat line", encoding="utf-8")

            for pid, line in (
                (800, _stat_line(800, comm="python3", ppid=1, pgid=800, session=800, starttime=100)),
                (900, _stat_line(900, comm="strata", ppid=800, pgid=900, session=900, starttime=200)),
                (901, _stat_line(901, comm="strata-worker", ppid=900, pgid=900, session=900, starttime=201)),
                (902, _stat_line(902, comm="reaped-child", state="Z", ppid=800, pgid=902, session=902, starttime=202)),
                (999, _stat_line(999, comm="unrelated", ppid=1, pgid=999, session=999, starttime=300)),
            ):
                pdir = proc_root / str(pid)
                pdir.mkdir(parents=True)
                (pdir / "stat").write_text(line, encoding="utf-8")

            pids, pgids = list_descendant_pids_and_pgids([800], proc_root=proc_root)
            self.assertEqual(pids, {800, 900, 901})
            self.assertEqual(pgids, {800, 900})

            pids_z, pgids_z = list_descendant_pids_and_pgids([800], proc_root=proc_root, include_zombies=True)
            self.assertEqual(pids_z, {800, 900, 901, 902})
            self.assertEqual(pgids_z, {800, 900, 902})

            self.assertEqual(list_descendant_pids_and_pgids([], proc_root=proc_root), (set(), set()))
            self.assertEqual(
                list_descendant_pids_and_pgids([800], proc_root=Path(tmp) / "missing"),
                (set(), set()),
            )


class PosixJobAndHandleTests(unittest.TestCase):
    def _harness(self, *, exit_on_sigterm: bool = True, leftover_child: bool = False):
        clock = [100.0]
        procs: dict[int, _FakeProcess] = {}
        stats: dict[int, ProcStat] = {}
        pgid_members: dict[int, set[int]] = {}
        cgroup_pids: set[int] = set()
        open_fds: set[int] = set()
        signals_sent: list[tuple[int, int]] = []
        prctl_calls: list[tuple[int, int]] = []
        next_fd = [50]

        def monotonic() -> float:
            return clock[0]

        def sleep(dt: float) -> None:
            clock[0] += dt

        def popen(cmd, **kwargs):
            pid = 700 + len(procs)
            proc = _FakeProcess(pid, exit_on_sigterm=exit_on_sigterm)
            procs[pid] = proc
            stats[pid] = parse_proc_stat(_stat_line(pid, comm=cmd[0], pgid=pid, starttime=12345 + pid))
            members = {pid}
            if leftover_child:
                child_pid = pid + 1000
                stats[child_pid] = parse_proc_stat(_stat_line(child_pid, comm="grandchild", ppid=pid, pgid=pid, starttime=99000))
                members.add(child_pid)
            pgid_members[pid] = members
            cgroup_pids.update(members)
            return proc

        def pidfd_open(pid: int, flags: int) -> int:
            fd = next_fd[0]
            next_fd[0] += 1
            open_fds.add(fd)
            return fd

        def poll_pidfd(fd: int, timeout_s: float) -> bool:
            clock[0] += min(timeout_s, 0.01)
            # Ready if associated proc already exited
            for proc in procs.values():
                if proc.returncode is not None:
                    return True
            return False

        def close_fd(fd: int) -> None:
            if fd not in open_fds:
                raise OSError(errno.EBADF, "Bad file descriptor")
            open_fds.remove(fd)

        def killpg(pgid: int, sig: int) -> None:
            signals_sent.append((pgid, sig))
            proc = procs.get(pgid)
            if proc is None and not pgid_members.get(pgid):
                raise ProcessLookupError(errno.ESRCH, "No such process")
            if sig == getattr(signal, "SIGTERM", 15):
                if proc is not None and proc.exit_on_sigterm:
                    proc.returncode = -15
                    pgid_members[pgid].clear()
                    cgroup_pids.clear()
            elif sig == getattr(signal, "SIGKILL", 9):
                if proc is not None and proc.exit_on_sigkill:
                    proc.returncode = -9
                pgid_members[pgid].clear()
                cgroup_pids.clear()

        ops = PosixOps(
            is_linux=True,
            popen=popen,
            pidfd_open=pidfd_open,
            pidfd_send_signal=lambda fd, sig: None,
            poll_pidfd=poll_pidfd,
            close_fd=close_fd,
            killpg=killpg,
            getpgid=lambda pid: stats[pid].pgid,
            read_stat=lambda pid: stats[pid],
            list_pgid_pids=lambda pgid: set(pgid_members.get(pgid, ())),
            list_cgroup_pids=lambda rel: set(cgroup_pids),
            prctl=lambda opt, arg: prctl_calls.append((opt, arg)) or 0,
            monotonic=monotonic,
            sleep=sleep,
        )
        return ops, procs, stats, pgid_members, open_fds, signals_sent, prctl_calls

    def test_off_linux_gate_rejects_unmocked_spawn(self):
        non_linux_ops = PosixOps(is_linux=False)
        job = PosixJob("off-linux", ops=non_linux_ops)
        with self.assertRaises(UnsupportedPlatformError):
            job.spawn(["echo", "hi"])

    def test_spawn_terminate_sigterm_and_pidfd_cleanup(self):
        ops, procs, _stats, _pgid_members, open_fds, signals_sent, _ = self._harness(exit_on_sigterm=True)
        with PosixJob("test-job", cgroup_rel_path="/adaptive/job1", ops=ops) as job:
            handle = job.spawn(["strata-q4-lite", "--port", "18098"], label="strata")
            self.assertTrue(handle.verify_identity())
            self.assertEqual(handle.identity()["pgid"], handle.pid)
            self.assertTrue(handle.identity()["pidfd_open"])
            self.assertEqual(len(open_fds), 1)
            proof = job.terminate_all(grace_s=2.0)
            self.assertTrue(proof["cleanup_confirmed"])
            self.assertEqual(proof["confirmed_exits"], 1)
            self.assertEqual(proof["remaining_pgid_pids"], [])
            self.assertEqual(proof["remaining_cgroup_pids"], [])
            self.assertTrue(proof["handles"][0]["sigterm_sent"])
            self.assertFalse(proof["handles"][0]["sigkill_sent"])
            self.assertTrue(proof["handles"][0]["pidfd_exited"])
            self.assertEqual(signals_sent, [(handle.pgid, getattr(signal, "SIGTERM", 15))])
        self.assertEqual(open_fds, set())
        handle.close()  # idempotent

    def test_sigkill_escalation_when_sigterm_ignored_or_descendant_lingers(self):
        ops, _procs, _stats, _pgid_members, _open_fds, signals_sent, _ = self._harness(
            exit_on_sigterm=False, leftover_child=True
        )
        with PosixJob("stubborn", ops=ops) as job:
            handle = job.spawn(["ctest", "--output-on-failure"])
            proof = handle.terminate_group(grace_s=0.2)
            self.assertTrue(proof["exited"])
            self.assertTrue(proof["sigterm_sent"])
            self.assertTrue(proof["sigkill_sent"])
            self.assertEqual(proof["returncode"], -9)
            self.assertEqual(proof["remaining_pgid_pids"], [])
            self.assertEqual(
                [sig for _pgid, sig in signals_sent],
                [getattr(signal, "SIGTERM", 15), getattr(signal, "SIGKILL", 9)],
            )

    def test_pid_reuse_refuses_killpg_and_raises_pid_reuse_error(self):
        ops, _procs, stats, _pgid_members, _open_fds, signals_sent, _ = self._harness(exit_on_sigterm=True)
        job = PosixJob("reuse-guard", ops=ops)
        handle = job.spawn(["ffmpeg", "-i", "in.mp4"])
        # Simulate PID reuse: an unrelated process now owns `handle.pid` with a different starttime.
        stats[handle.pid] = parse_proc_stat(_stat_line(handle.pid, comm="unrelated-proc", starttime=9999999))
        self.assertFalse(handle.verify_identity())
        with self.assertRaises(PidReuseError):
            handle.terminate_group(grace_s=1.0)
        self.assertEqual(signals_sent, [])
        job.close()

    def test_pid_reuse_between_sigterm_and_sigkill_refuses_sigkill(self):
        ops, procs, stats, pgid_members, _open_fds, signals_sent, _ = self._harness(exit_on_sigterm=False)
        job = PosixJob("mid-reuse", ops=ops)
        handle = job.spawn(["worker"])
        orig_killpg = ops.killpg

        def mutating_killpg(pgid: int, sig: int) -> None:
            orig_killpg(pgid, sig)
            if sig == getattr(signal, "SIGTERM", 15):
                # Suppose leader exited & got reaped and PID was reused before SIGKILL!
                procs[handle.pid].returncode = 0
                stats[handle.pid] = parse_proc_stat(_stat_line(handle.pid, comm="new-owner", starttime=777777))

        ops.killpg = mutating_killpg
        with self.assertRaises(PidReuseError):
            handle.terminate_group(grace_s=0.1)
        self.assertEqual(signals_sent, [(handle.pgid, getattr(signal, "SIGTERM", 15))])
        job.close()

    def test_spawn_detects_pgid_containment_failure_and_cleans_up(self):
        ops, procs, stats, _pgid_members, open_fds, _signals, _ = self._harness()
        ops.getpgid = lambda pid: 1  # Wrong PGID != pid
        job = PosixJob("bad-pgid", ops=ops)
        with self.assertRaises(ProcessContainmentError):
            job.spawn(["bad-child"])
        self.assertEqual(open_fds, set())
        self.assertTrue(all(p.killed for p in procs.values()))

    def test_make_child_preexec_fn_calls_prctl_pdeathsig(self):
        recorded: list[tuple[int, int]] = []
        ops = PosixOps(is_linux=True, prctl=lambda opt, arg: recorded.append((opt, arg)) or 0)
        fn = make_child_preexec_fn(pdeathsig=9, memory_limit_bytes=None, set_pgid=False, ops=ops)
        fn()
        self.assertEqual(recorded, [(PR_SET_PDEATHSIG, 9)])
        with self.assertRaises(ValueError):
            make_child_preexec_fn(memory_limit_bytes=0, ops=ops)

    def test_owned_pgids_and_terminate_all_handle_new_session_descendant_and_reuse_guard(self):
        non_linux_ops = PosixOps(is_linux=False)
        self.assertEqual(non_linux_ops.list_descendant_pids_and_pgids([800]), (set(), set()))

        with tempfile.TemporaryDirectory() as tmp:
            proc_root = Path(tmp) / "proc"
            proc_root.mkdir()
            clock = [100.0]
            procs: dict[int, _FakeProcess] = {}
            stats: dict[int, ProcStat] = {}
            pgid_members: dict[int, set[int]] = {}
            open_fds: set[int] = set()
            signals_sent: list[tuple[int, int]] = []
            descendant_ignores_sigterm = [False]

            def write_proc(pid: int, comm: str, ppid: int, pgid: int, starttime: int) -> None:
                line = _stat_line(pid, comm=comm, ppid=ppid, pgid=pgid, session=pgid, starttime=starttime)
                pdir = proc_root / str(pid)
                pdir.mkdir(parents=True, exist_ok=True)
                (pdir / "stat").write_text(line, encoding="utf-8")
                stats[pid] = parse_proc_stat(line)

            def popen(cmd, **kwargs):
                pid = 800
                proc = _FakeProcess(pid)
                procs[pid] = proc
                write_proc(pid, "python3", ppid=1, pgid=800, starttime=10800)
                pgid_members[800] = {800}
                # Spawned serve.server launches C++ strata child in its own session (PGID 900 != 800)
                write_proc(900, "strata", ppid=800, pgid=900, starttime=10900)
                pgid_members[900] = {900}
                return proc

            def killpg(pgid: int, sig: int) -> None:
                signals_sent.append((pgid, sig))
                if pgid == 800:
                    procs[800].returncode = -sig
                    pgid_members[800].clear()
                elif pgid == 900:
                    if sig == getattr(signal, "SIGTERM", 15) and descendant_ignores_sigterm[0]:
                        return
                    pgid_members[900].clear()
                else:
                    raise ProcessLookupError(errno.ESRCH, "No such process")

            ops = PosixOps(
                is_linux=True,
                popen=popen,
                pidfd_open=lambda pid, flags: open_fds.add(50 + pid) or (50 + pid),
                pidfd_send_signal=lambda fd, sig: None,
                poll_pidfd=lambda fd, t: any(p.returncode is not None for p in procs.values()),
                close_fd=lambda fd: open_fds.discard(fd),
                killpg=killpg,
                getpgid=lambda pid: stats[pid].pgid,
                read_stat=lambda pid: stats[pid],
                list_pgid_pids=lambda pgid: set(pgid_members.get(pgid, ())),
                list_descendant_pids_and_pgids=lambda roots: list_descendant_pids_and_pgids(
                    roots, proc_root=proc_root
                ),
                list_cgroup_pids=lambda rel: set(),
                prctl=lambda opt, arg: 0,
                monotonic=lambda: clock[0],
                sleep=lambda dt: clock.__setitem__(0, clock[0] + dt),
            )

            job = PosixJob("strata-new-session", ops=ops, cleanup_on_exit=False)
            job.spawn(["python3", "-m", "serve.server"], label="strata")
            self.assertEqual(job.owned_pgids(), {800, 900})
            self.assertEqual(job.owned_tree_pids(), {800, 900})

            # Case 1: descendant ignores SIGTERM -> escalates to SIGKILL for PGID 900
            descendant_ignores_sigterm[0] = True
            proof = job.terminate_all(grace_s=0.1)
            self.assertTrue(proof["cleanup_confirmed"])
            self.assertEqual(proof["remaining_pgid_pids"], [])
            self.assertEqual(proof["descendant_pgids"], [900])
            self.assertIn((800, getattr(signal, "SIGTERM", 15)), signals_sent)
            self.assertIn((900, getattr(signal, "SIGTERM", 15)), signals_sent)
            self.assertIn((900, getattr(signal, "SIGKILL", 9)), signals_sent)
            job.close()

            # Case 2: descendant PID reuse refuses killpg(900)
            signals_sent.clear()
            procs.clear()
            stats.clear()
            pgid_members.clear()
            job2 = PosixJob("strata-reuse-guard", ops=ops, cleanup_on_exit=False)
            job2.spawn(["python3", "-m", "serve.server"], label="strata")
            self.assertEqual(job2.owned_pgids(), {800, 900})
            # Simulate PID 900 replaced by an unrelated process with a different starttime
            write_proc(900, "unrelated", ppid=1, pgid=900, starttime=999999)
            with self.assertRaises(PidReuseError):
                job2.terminate_all(grace_s=0.1)
            self.assertNotIn((900, getattr(signal, "SIGTERM", 15)), signals_sent)
            self.assertNotIn((900, getattr(signal, "SIGKILL", 9)), signals_sent)
            job2.close()


if __name__ == "__main__":
    unittest.main()
