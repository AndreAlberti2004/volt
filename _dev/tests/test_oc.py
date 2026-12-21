# -*- coding: utf-8 -*-
"""Tests for src/83_oc.py (GPU clock offsets). Linux, stdlib only, fake devices; no real GPU is touched.

    cd /tmp/v4 && python3 build.py --check && python3 -m unittest tests/test_oc.py
"""
import ctypes
import importlib.util
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
V = None
_TMP = None


def setUpModule():
    global V, _TMP
    _TMP = tempfile.mkdtemp(prefix="volt_oc_test_")
    os.environ["VOLT_DEMO"] = "1"
    os.environ["VOLT_DATA_DIR"] = os.path.join(_TMP, "data")
    sys.path.insert(0, ROOT)
    import build  # noqa: E402
    src = build.build()
    path = os.path.join(_TMP, "volt_oc_under_test.py")
    with open(path, "w", encoding="utf-8") as f:
        f.write(src)
    spec = importlib.util.spec_from_file_location("volt_oc_under_test", path)
    V = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(V)


class Req(object):
    def __init__(self, body=None):
        self.body = body or {}
        self.query = {}
        self.params = {}
        self.path = ""


class Base(unittest.TestCase):
    def setUp(self):
        V.settings_set("oc_keep_until_reboot", False)
        for e in V.oc_entries():
            V._oc_close_entry(e["id"], "test_reset")
        self.dev = V.OcSimDevice(inject=[], seed=1)
        V._OC["dev"] = self.dev
        V._OC["scan"] = None
        V._OC["shutdown"] = False

    def scan(self, target="core", seconds=12, job_id="jtest", pre=None):
        if pre:
            V.oc_apply(pre[0], pre[1])
        job = {"id": job_id}
        V._JOB_CANCEL.pop(job_id, None)
        return V.oc_scan_engine(job, target, seconds, self.dev, V.OcSimLoad(self.dev), tick_s=0.0)

    def api_error(self, fn, body, status):
        with self.assertRaises(V.ApiError) as cm:
            fn(Req(body))
        self.assertEqual(cm.exception.status, status)
        return cm.exception


class StructsAndHelpers(Base):
    def test_struct_sizes(self):
        self.assertEqual(ctypes.sizeof(V.OcNvmlClockOffset), 24)
        self.assertEqual(V.OC_NVML_CLOCK_OFFSET_V1, 0x1000018)      # nvmlClockOffset_v1 in pynvml / nvml.h
        self.assertEqual(ctypes.sizeof(V.OcNvmlMarginTemperature), 8)
        self.assertEqual(V.OC_NVML_MARGIN_TEMP_V1, 0x1000008)
        self.assertEqual(ctypes.sizeof(V.OcNvmlUtilization), 8)
        names = [f[0] for f in V.OcNvmlClockOffset._fields_]
        self.assertEqual(names, ["version", "type", "pstate", "clockOffsetMHz", "minClockOffsetMHz",
                                 "maxClockOffsetMHz"])

    def test_limits_never_wider_than_contract_or_driver(self):
        lim = V.oc_effective_limits({"core_min": -1000, "core_max": 1000, "mem_min": -1000, "mem_max": 3000})
        self.assertEqual((lim["core_min"], lim["core_max"], lim["mem_min"], lim["mem_max"]), (-200, 150, -500, 500))
        lim = V.oc_effective_limits({"core_min": -50, "core_max": 90, "mem_max": 250})
        self.assertEqual((lim["core_min"], lim["core_max"], lim["mem_max"]), (-50, 90, 250))
        self.assertEqual(V.oc_effective_limits(None)["core_max"], 150)

    def test_parse_and_clamp(self):
        self.assertEqual(V.oc_parse_offset("60", "c"), 60)
        self.assertEqual(V.oc_parse_offset(-45.0, "c"), -45)
        for bad in ("abc", "12abc", 1.5, True, None, [], float("nan")):
            with self.assertRaises(V.ApiError):
                V.oc_parse_offset(bad, "c")
        lim = V.oc_effective_limits()
        self.assertEqual(V.oc_clamp_offsets(999, -999, lim), (150, -500))
        V.oc_check_limits(150, 500, lim)
        V.oc_check_limits(-200, -500, lim)
        for c, m in ((151, 0), (-201, 0), (0, 501), (0, -501)):
            with self.assertRaises(V.ApiError):
                V.oc_check_limits(c, m, lim)

    def test_hooks_registered(self):
        self.assertIn(V.oc_shutdown, V.SRV_SHUTDOWN_HOOKS)
        self.assertIn("oc_recover", V.SRV_STARTUP_NAMES)
        self.assertIn("/api/oc/", V.SRV_ADMIN_PREFIXES)
        self.assertIsNotNone(V.route_match("POST", "/api/oc/apply")[0])
        self.assertIsNotNone(V.route_match("GET", "/api/oc/status")[0])


class ApplyAndReset(Base):
    def test_confirm_required(self):
        for body in ({"core_mhz": 30, "mem_mhz": 0}, {"core_mhz": 30, "confirm": "aplicar"},
                     {"core_mhz": 30, "confirm": "yes"}):
            self.api_error(V.api_oc_apply, body, 400)
            self.api_error(V.api_oc_scan, dict(body, target="core"), 400)
        self.assertEqual(self.dev.get_offsets(), (0, 0))
        self.assertEqual(self.dev.writes, [])

    def test_outside_limits_refused_nothing_written(self):
        for body in ({"core_mhz": 165}, {"mem_mhz": 550}, {"core_mhz": -215}, {"core_mhz": "x"}):
            body["confirm"] = "APLICAR"
            self.api_error(V.api_oc_apply, body, 400)
        self.assertEqual(self.dev.writes, [])

    def test_driver_range_narrower_than_contract(self):
        self.dev.range = {"core_min": -100, "core_max": 60, "mem_min": -100, "mem_max": 200}
        self.api_error(V.api_oc_apply, {"core_mhz": 75, "confirm": "APLICAR"}, 400)
        out = V.api_oc_apply(Req({"core_mhz": 60, "mem_mhz": 200, "confirm": "APLICAR"}))
        self.assertTrue(out["ok"])
        self.assertEqual(out["status"]["limits"]["core_max"], 60)

    def test_unsupported_is_honest(self):
        self.dev.supported = (True, False)
        st = V.oc_status()
        self.assertTrue(st["supported"]["core"])
        self.assertFalse(st["supported"]["mem"])
        self.assertIn("NVIDIA App", st["supported"]["reason"]["en"])
        self.assertIn("NVIDIA App", st["supported"]["reason"]["pt"])
        self.api_error(V.api_oc_apply, {"core_mhz": 0, "mem_mhz": 100, "confirm": "APLICAR"}, 409)
        self.api_error(V.api_oc_scan, {"target": "mem", "confirm": "APLICAR"}, 409)

    def test_apply_journals_temporary_and_reset_reverts(self):
        out = V.api_oc_apply(Req({"core_mhz": 90, "mem_mhz": 200, "confirm": "APLICAR"}))
        self.assertTrue(out["ok"])
        self.assertEqual(self.dev.get_offsets(), (90, 200))
        ents = V.oc_entries()
        self.assertEqual(len(ents), 1)
        self.assertTrue(ents[0]["temporary"])
        self.assertEqual(ents[0]["before"], {"core_mhz": 0, "mem_mhz": 0})
        self.assertEqual(out["status"]["applied"]["core_mhz"], 90)
        # a second apply replaces the first (one active entry, before stays stock)
        V.api_oc_apply(Req({"core_mhz": 120, "confirm": "APLICAR", "ack_red": True}))
        self.assertEqual(self.dev.get_offsets(), (120, 200))
        ents = V.oc_entries()
        self.assertEqual(len(ents), 1)
        self.assertEqual(ents[0]["before"], {"core_mhz": 0, "mem_mhz": 0})
        out = V.api_oc_reset(Req({}))
        self.assertTrue(out["ok"])
        self.assertEqual(self.dev.get_offsets(), (0, 0))
        self.assertEqual(V.oc_entries(), [])

    def test_apply_refused_when_hot(self):
        self.dev.forced_temp = 89.0
        self.api_error(V.api_oc_apply, {"core_mhz": 30, "confirm": "APLICAR"}, 409)
        self.assertEqual(self.dev.writes, [])

    def test_profile_save_clear(self):
        V.api_oc_apply(Req({"core_mhz": 45, "mem_mhz": 100, "confirm": "APLICAR"}))
        p = V.api_oc_profile(Req({"action": "save"}))["profile"]
        self.assertEqual((p["core_mhz"], p["mem_mhz"]), (45, 100))
        self.assertEqual(V.oc_status()["profile"]["core_mhz"], 45)
        V.api_oc_profile(Req({"action": "clear"}))
        self.assertIsNone(V.oc_status()["profile"])
        self.api_error(V.api_oc_profile, {"action": "nope"}, 400)


class Scan(Base):
    def assert_stock_and_closed(self):
        self.assertEqual(self.dev.get_offsets(), (0, 0))
        self.assertEqual(V.oc_entries(), [])

    def test_demo_numbers(self):
        self.dev.inject = list(V.DEMO_OC_INJECT)
        r = self.scan("core", seconds=45)
        self.assertEqual(r["outcome"], "failed")
        self.assertEqual(r["reason"], "driver_reset")
        self.assertEqual(r["result"]["last_stable"], 135)
        self.assertEqual(r["result"]["core_mhz"], 135 - 2 * 15)
        self.assertEqual(r["result"]["failed_at"], 150)
        self.assert_stock_and_closed()
        r = self.scan("mem", seconds=45)
        self.assertEqual((r["reason"], r["result"]["last_stable"], r["result"]["mem_mhz"]), ("artifacts", 400, 300))
        self.assertEqual(r["mem_unit_check"]["ratio"], 1.0)
        self.assert_stock_and_closed()

    def test_failure_at_given_step_nvml(self):
        self.dev.inject = [{"target": "core", "above": 45, "mode": "nvml", "after": 3}]
        r = self.scan("core")
        self.assertEqual((r["outcome"], r["reason"]), ("failed", "nvml"))
        self.assertEqual([s["offset"] for s in r["steps"] if s["ok"]], [0, 15, 30, 45])
        self.assertEqual(r["steps"][-1]["offset"], 60)
        self.assertEqual(r["result"]["core_mhz"], 15)
        self.assert_stock_and_closed()

    def test_failure_puts_stock_even_with_previous_offset(self):
        self.dev.inject = [{"target": "mem", "above": 100, "mode": "artifacts", "after": 2}]
        r = self.scan("mem", pre=(60, 0))
        self.assertEqual(r["outcome"], "failed")
        self.assertEqual(r["result"], {"core_mhz": 60, "mem_mhz": 0, "margin": 100, "last_stable": 100,
                                       "failed_at": 150, "target": "mem"})
        self.assert_stock_and_closed()                    # the pre-scan apply entry is closed too

    def test_full_pass_restores_pre_scan(self):
        r = self.scan("core", pre=(0, 150))
        self.assertEqual(r["outcome"], "complete")
        self.assertEqual(r["steps"][-1]["offset"], 150)
        self.assertEqual(r["result"]["core_mhz"], 120)
        self.assertEqual(r["result"]["mem_mhz"], 150)
        self.assertEqual(self.dev.get_offsets(), (0, 150))
        self.assertEqual(len(V.oc_entries((V.OC_SRC_SCAN,))), 0)
        self.assertEqual(len(V.oc_entries((V.OC_SRC_APPLY,))), 1)
        # the other axis was held at the pre-scan value on every step
        self.assertTrue(all(w[1] == 150 for w in self.dev.writes))
        self.assertTrue(all(-200 <= w[0] <= 150 for w in self.dev.writes))

    def test_cancel_mid_scan_reverts_to_pre_scan(self):
        V.oc_apply(0, 100)

        def tick(dev, n):
            if dev.core == 60 and n == 4:
                V._JOB_CANCEL["jcancel"] = True
        self.dev.on_tick = tick
        r = self.scan("core", job_id="jcancel")
        self.assertEqual(r["outcome"], "cancelled")
        self.assertIsNone(r["steps"][-1]["ok"])
        self.assertEqual(r["steps"][-1]["offset"], 60)
        self.assertEqual(r["result"]["core_mhz"], 15)     # informative only
        self.assertEqual(self.dev.get_offsets(), (0, 100))
        self.assertEqual(len(V.oc_entries((V.OC_SRC_SCAN,))), 0)
        V._JOB_CANCEL.pop("jcancel", None)

    def test_temp_guard(self):
        self.dev.inject = [{"target": "core", "above": 30, "mode": "temp", "after": 2}]
        r = self.scan("core")
        self.assertEqual((r["outcome"], r["reason"]), ("aborted", "temp"))
        self.assertEqual(r["steps"][-1]["temp_c"], 89)
        self.assert_stock_and_closed()

    def test_clock_collapse(self):
        self.dev.inject = [{"target": "core", "above": 75, "mode": "collapse", "after": 1}]
        r = self.scan("core")
        self.assertEqual((r["outcome"], r["reason"]), ("failed", "clock_collapse"))
        self.assertEqual(r["result"]["last_stable"], 75)
        self.assert_stock_and_closed()

    def test_load_died(self):
        self.dev.inject = [{"target": "core", "above": 0, "mode": "load_died", "after": 2}]
        r = self.scan("core")
        self.assertEqual((r["outcome"], r["reason"]), ("aborted", "load_died"))
        self.assertEqual(r["result"]["core_mhz"], 0)
        self.assert_stock_and_closed()

    def test_baseline_failure_gives_no_result(self):
        self.dev.inject = [{"target": "core", "above": -1, "mode": "artifacts", "after": 1}]
        r = self.scan("core")
        self.assertEqual(r["outcome"], "failed")
        self.assertIsNone(r["result"])
        self.assert_stock_and_closed()

    def test_readback_mismatch_fails(self):
        dev = self.dev
        orig = dev.set_offsets

        def lazy(core, mem):                 # the driver silently keeps +30 at most
            orig(min(core, 30), mem)
        dev.set_offsets = lazy
        r = self.scan("core")
        self.assertEqual((r["outcome"], r["reason"]), ("failed", "readback"))
        self.assertEqual(r["result"]["last_stable"], 30)
        self.assert_stock_and_closed()

    def test_scan_route_queues_job_and_refuses_second(self):
        out = V.api_oc_scan(Req({"target": "core", "confirm": "APLICAR", "seconds_per_step": 9999}))
        self.assertTrue(out["ok"])
        self.assertEqual(out["scan"]["seconds_per_step"], 300)       # clamped
        self.api_error(V.api_oc_scan, {"target": "core", "confirm": "APLICAR"}, 409)
        self.api_error(V.api_oc_apply, {"core_mhz": 15, "confirm": "APLICAR"}, 409)
        V.api_oc_scan(Req({"action": "cancel"}))
        import time
        t_end = time.time() + 20
        while V._oc_scan_running() and time.time() < t_end:
            time.sleep(0.05)
        self.assertFalse(V._oc_scan_running())
        self.assertEqual(self.dev.get_offsets(), (0, 0))


class Lifetime(Base):
    def test_shutdown_reverts(self):
        V.oc_apply(105, 300)
        V.oc_shutdown()
        self.assertEqual(self.dev.get_offsets(), (0, 0))
        self.assertEqual(V.oc_entries(), [])

    def test_keep_until_reboot(self):
        V.oc_apply(105, 300)
        V.api_oc_keep(Req({"on": True}))
        self.assertFalse(V.oc_entries()[0]["temporary"])
        V.oc_shutdown()
        V.journal_cleanup_temporary()                 # what 80_server runs right after the hooks
        self.assertEqual(self.dev.get_offsets(), (105, 300))
        # next start, same boot: kept
        self.assertEqual([r[1] for r in V.oc_recover()], ["kept"])
        self.assertEqual(self.dev.get_offsets(), (105, 300))
        # next start after a reboot that did not clear the driver offset: reverted
        eid = V.oc_entries()[0]["id"]
        V._jr_status(eid, "applied", result="test", extra={"op": {"gpu": 0, "boot": 1.0}})
        V.oc_recover()
        self.assertEqual(self.dev.get_offsets(), (0, 0))
        self.assertEqual(V.oc_entries(), [])
        V.api_oc_keep(Req({"on": False}))

    def test_keep_off_again_makes_entry_temporary(self):
        V.settings_set("oc_keep_until_reboot", True)
        V.oc_apply(30, 0)
        self.assertFalse(V.oc_entries()[0]["temporary"])
        V.settings_set("oc_keep_until_reboot", False)
        V.oc_status()
        self.assertTrue(V.oc_entries()[0]["temporary"])

    def test_crash_recovery(self):
        V.oc_apply(75, 150)
        V.journal_reload()                            # a new process reads the journal again
        V.journal_cleanup_temporary()
        V.oc_recover()
        self.assertEqual(self.dev.get_offsets(), (0, 0))
        self.assertEqual(V.oc_entries(), [])

    def test_recovery_after_reboot_cleared_offsets(self):
        V.oc_apply(75, 150)
        self.dev.core, self.dev.mem = 0, 0            # the reboot cleared the driver offsets
        V.settings_set("oc_keep_until_reboot", True)
        V.oc_sync_keep()
        eid = V.oc_entries()[0]["id"]
        V._jr_status(eid, "applied", result="test", extra={"op": {"gpu": 0, "boot": 1.0}})
        out = V.oc_recover()
        self.assertEqual(out, [(eid, "closed")])
        self.assertEqual(self.dev.writes[-1], (75, 150))  # nothing written by recovery
        V.settings_set("oc_keep_until_reboot", False)


class ReviewFixes(Base):
    """Regressions for the safety review of the scan / reset / recovery paths."""

    def _threaded_scan(self, target="core", job_id="jrace", seconds=12, tick_s=0.01):
        import threading
        V._JOB_CANCEL.pop(job_id, None)
        out = {}

        def run():
            out["r"] = V.oc_scan_engine({"id": job_id}, target, seconds, self.dev, V.OcSimLoad(self.dev), tick_s=tick_s)
        th = threading.Thread(target=run)
        th.start()
        return th, out

    def test_reset_during_scan_leaves_no_untracked_offset(self):
        import time
        V.oc_apply(60, 100)
        th, out = self._threaded_scan("core", "jrace")
        t_end = time.time() + 10
        while not (V._OC.get("scan") or {}).get("eid") and time.time() < t_end:
            time.sleep(0.01)
        time.sleep(0.1)
        self.assertTrue(V._OC["scan"]["running"])
        res = V.api_oc_reset(Req({}))
        self.assertTrue(res["ok"])
        self.assertTrue(res["scan_stopped"])
        self.assertEqual(self.dev.get_offsets(), (0, 0))     # right after the reset call ...
        th.join(10)
        self.assertFalse(th.is_alive())
        self.assertEqual(self.dev.get_offsets(), (0, 0))     # ... and after the scan thread has fully exited
        self.assertEqual(V.oc_entries(), [])
        self.assertEqual(self.dev.writes[-1], (0, 0))
        self.assertEqual(out["r"]["restored_to"], {"core_mhz": 0, "mem_mhz": 0})
        V._JOB_CANCEL.pop("jrace", None)

    def test_late_finally_after_shutdown_restores_stock(self):
        V.oc_apply(0, 100)
        V.oc_shutdown()
        self.assertTrue(V._OC["shutdown"])                     # stays set
        self.dev.set_offsets(0, 100)                           # pretend a late scan sees the pre-scan value
        r = self.scan("core")
        self.assertEqual(r["restored_to"], {"core_mhz": 0, "mem_mhz": 0})
        self.assertEqual(self.dev.get_offsets(), (0, 0))

    def test_finally_writes_are_journaled_when_entry_undone_elsewhere(self):
        V.oc_apply(0, 100)

        def tick(dev, n):
            sc = V._OC.get("scan") or {}
            if dev.core == 30 and n == 2 and sc.get("eid"):
                V.journal_revert_ids([sc["eid"]], force=True)   # e.g. RESTAURAR_TUDO from the journal page
                V._JOB_CANCEL["jundo"] = True
        self.dev.on_tick = tick
        r = self.scan("core", job_id="jundo")
        self.assertEqual(r["outcome"], "cancelled")
        self.assertEqual(self.dev.get_offsets(), (0, 0))     # not the untracked pre-scan +100
        self.assertEqual(V.oc_entries(), [])
        V._JOB_CANCEL.pop("jundo", None)

    def test_silent_driver_reset_seen_by_readback(self):
        self.dev.inject = [{"target": "core", "above": 30, "mode": "drop", "after": 2}]
        r = self.scan("core")
        self.assertEqual((r["outcome"], r["reason"]), ("failed", "driver_reset"))
        self.assertEqual(r["result"]["last_stable"], 30)
        self.assertEqual(self.dev.get_offsets(), (0, 0))

    def test_missing_temperature_fails_nvml(self):
        self.dev.inject = [{"target": "core", "above": 15, "mode": "notemp", "after": 1}]
        r = self.scan("core")
        self.assertEqual((r["outcome"], r["reason"]), ("failed", "nvml"))
        self.assertEqual(r["steps"][-1]["offset"], 30)
        self.assertLessEqual(r["steps"][-1]["seconds"], 1 + V.OC_NO_TEMP_TICKS)
        self.assertEqual(self.dev.get_offsets(), (0, 0))

    def test_mem_unit_check_aborts_and_blocks_apply(self):
        try:
            os.remove(V.OC_UNIT_FILE)
        except OSError:
            pass
        self.dev.mem_clock_factor = 2.0                   # the driver doubles what VOLT thinks it wrote
        r = self.scan("mem")
        self.assertEqual((r["outcome"], r["reason"]), ("aborted", "unit"))
        self.assertIsNone(r["result"])
        self.assertEqual(r["mem_unit_check"]["ratio"], 2.0)
        self.assertFalse(r["mem_unit_check"]["ok"])
        self.assertEqual([s["offset"] for s in r["steps"]], [0, 50])
        self.assertEqual(self.dev.get_offsets(), (0, 0))
        old = (V.DEMO, V.DRY_RUN)
        V.DEMO = V.DRY_RUN = False                         # as on the real Windows PC
        try:
            e = self.api_error(V.api_oc_apply, {"core_mhz": 0, "mem_mhz": 100, "confirm": "APLICAR"}, 409)
            self.assertIn("busca automática da memória", e.message_l["pt"])
            self.assertTrue(V.api_oc_apply(Req({"core_mhz": 30, "confirm": "APLICAR"}))["ok"])   # core still fine
            st = V.oc_status()
            self.assertFalse(st["supported"]["mem_apply"])
            self.assertTrue(st["supported"]["mem_reason"]["en"])
            self.dev.mem_clock_factor = 1.0
            V.api_oc_reset(Req({}))
            r = self.scan("mem")
            self.assertTrue(r["mem_unit_check"]["ok"])
            self.assertTrue(V.oc_status()["supported"]["mem_apply"])
            self.assertTrue(V.api_oc_apply(Req({"core_mhz": 0, "mem_mhz": 100, "confirm": "APLICAR"}))["ok"])
        finally:
            V.DEMO, V.DRY_RUN = old
        # never a unit check: blocked outside DEMO too
        os.remove(V.OC_UNIT_FILE)
        V.DEMO = V.DRY_RUN = False
        try:
            self.assertFalse(V.oc_mem_unit_ok(self.dev))
        finally:
            V.DEMO, V.DRY_RUN = old
        self.assertTrue(V.oc_mem_unit_ok(self.dev))

    def test_recover_reverts_newest_first(self):
        V.oc_apply(30, 0)
        V.journal_apply_op(V.OC_KIND, {"gpu": 0, "boot": 1.0, "scan": True}, {"core_mhz": 60, "mem_mhz": 0},
                           V.OC_SRC_SCAN, temporary=True)
        self.assertEqual(self.dev.get_offsets(), (60, 0))
        V.oc_recover()
        self.assertEqual(self.dev.get_offsets(), (0, 0))
        self.assertEqual(V.oc_entries(), [])

    def test_restore_foreign_before_outside_limits(self):
        self.dev.core = 200                                # MSI Afterburner left +200 (above VOLT's +150)
        V.oc_apply(30, 0)
        self.assertEqual(V.oc_entries()[0]["before"], {"core_mhz": 200, "mem_mhz": 0})
        V.api_oc_reset(Req({}))
        self.assertEqual(self.dev.get_offsets(), (200, 0))      # exactly the entry's before is allowed back
        self.assertEqual(V.oc_entries(), [])
        self.dev.set_offsets(30, 0)
        ok, err = V._oc_journal_write({}, {"core_mhz": 400, "mem_mhz": 0})   # not any entry's before
        self.assertFalse(ok)
        self.assertIn("stock", err)
        self.assertEqual(self.dev.get_offsets(), (0, 0))


class ZonesEstimate(Base):
    LIM = None

    def lim(self):
        return V.oc_effective_limits(self.dev.probe()["range"])

    def test_default_zones(self):
        z = V.oc_zones(self.lim(), scans={})
        self.assertEqual(z["basis"], "default")
        core = [(b["from"], b["to"], b["level"]) for b in z["core"]]
        self.assertEqual(core, [(-200, 0, "green"), (0, 75, "green"), (75, 120, "yellow"), (120, 150, "red")])
        mem = [(b["from"], b["to"], b["level"]) for b in z["mem"]]
        self.assertEqual(mem, [(-500, 0, "green"), (0, 250, "green"), (250, 400, "yellow"), (400, 500, "red")])
        for b in z["core"] + z["mem"]:
            self.assertTrue(b["why"]["pt"] and b["why"]["en"])
        self.assertEqual(V.oc_zone_of(z, "core", 75), "green")
        self.assertEqual(V.oc_zone_of(z, "core", 90), "yellow")
        self.assertEqual(V.oc_zone_of(z, "core", 135), "red")
        self.assertEqual(V.oc_zone_of(z, "mem", -300), "green")

    def test_zones_anchor_to_scan(self):
        self.dev.inject = [{"target": "core", "above": 135, "mode": "reset", "after": 3}]
        self.scan("core")
        z = V.oc_zones(self.lim())
        self.assertEqual(z["basis_axis"]["core"], "scan")
        core = [(b["from"], b["to"], b["level"]) for b in z["core"] if b["from"] >= 0]
        self.assertEqual(core[0], (0, 105, "green"))       # result = last stable 135 - 2 steps
        self.assertEqual(core[1], (105, 150, "yellow"))    # passed up to 135 ... failed at 150
        self.assertEqual(core[-1][2], "yellow")
        self.assertTrue(any(p["ok"] is False and p["offset"] == 150 for p in z["ladder"]["core"]))
        self.assertIsNotNone(z["scan_when"])
        # a failure lower down: red from the failed rung to the hard max
        self.dev.inject = [{"target": "core", "above": 80, "mode": "reset", "after": 3}]
        self.scan("core", job_id="jz2")
        z = V.oc_zones(self.lim())
        core = [(b["from"], b["to"], b["level"]) for b in z["core"] if b["from"] >= 0]
        self.assertEqual(core, [(0, 45, "green"), (45, 90, "yellow"), (90, 150, "red")])
        self.assertIn("90", z["core"][-1]["why"]["pt"])
        self.assertEqual(V.oc_zone_of(z, "core", 105), "red")

    def test_red_zone_needs_explicit_ack(self):
        self.dev.inject = [{"target": "core", "above": 80, "mode": "reset", "after": 3}]
        self.scan("core", job_id="jz3")
        e = self.api_error(V.api_oc_apply, {"core_mhz": 120, "confirm": "APLICAR"}, 409)
        self.assertEqual(e.detail, "red_zone_ack")
        self.assertEqual(self.dev.get_offsets(), (0, 0))
        self.assertTrue(V.api_oc_apply(Req({"core_mhz": 120, "confirm": "APLICAR", "ack_red": True}))["ok"])
        self.assertEqual(self.dev.get_offsets(), (120, 0))
        V.api_oc_reset(Req({}))

    def model(self, pl, gb, th=0.0):
        m = dict(V.OC_EST_GENERIC)
        m.update({"power_limited": pl, "thermal_limited": th, "gpu_bound": gb, "basis": "sessions", "n": 3,
                  "minutes": 90, "confidence": "medium", "games": [], "coef": dict(V.OC_EST_COEF)})
        return m

    def test_estimate_monotonic_and_ordered(self):
        m = self.model(0.5, 0.9)
        prev = None
        for core in range(-200, 151, 15):
            e = V.oc_estimate(core, 0, m)
            for k in ("fps_pct", "clock_mhz", "power_w", "temp_c"):
                self.assertLessEqual(e[k][0], e[k][1], (core, k, e[k]))
            if prev:
                self.assertGreaterEqual(e["fps_pct"][0], prev["fps_pct"][0])
                self.assertGreaterEqual(e["fps_pct"][1], prev["fps_pct"][1])
                self.assertGreaterEqual(e["clock_mhz"][1], prev["clock_mhz"][1])
            prev = e
        prev = None
        for mem in range(-500, 501, 50):
            e = V.oc_estimate(60, mem, m)
            if prev:
                self.assertGreaterEqual(e["fps_pct"][1], prev["fps_pct"][1])
                self.assertGreaterEqual(e["power_w"][1], prev["power_w"][1])
            prev = e
        z = V.oc_estimate(0, 0, m)
        self.assertEqual((z["fps_pct"], z["clock_mhz"], z["power_w"], z["temp_c"]), ([0, 0], [0, 0], [0, 0], [0, 0]))
        self.assertTrue(z["estimated"])

    def test_power_capped_gains_less_and_heats_less(self):
        capped, free = V.oc_estimate(105, 0, self.model(1.0, 0.95)), V.oc_estimate(105, 0, self.model(0.0, 0.95))
        self.assertLess(capped["fps_pct"][1], free["fps_pct"][1])
        self.assertLess(capped["clock_mhz"][1], free["clock_mhz"][1])
        self.assertLessEqual(capped["power_w"][1], 1.0)          # same watts under the cap
        self.assertLess(capped["temp_c"][1], free["temp_c"][1])
        self.assertGreater(free["power_w"][1], 3.0)
        cpu_bound = V.oc_estimate(105, 0, self.model(0.0, 0.2))
        self.assertLess(cpu_bound["fps_pct"][1], free["fps_pct"][1])  # GPU not the limit: little FPS
        self.assertIn("energia", capped["basis"]["pt"])

    def test_model_from_demo_sessions_and_route(self):
        model = V.oc_estimate_model()
        self.assertEqual(model["basis"], "sessions")
        dl = [g for g in model["games"] if g["game"] == "deadlock.exe"][0]
        self.assertTrue(0.6 <= dl["power_limited"] <= 0.9, dl)      # demo: Deadlock capped ~78 %, GPU-bound
        self.assertGreater(dl["gpu_bound"], 0.9)
        self.assertLess(model["gpu_bound"], dl["gpu_bound"])         # CS2 / Rocket League pull the mix down
        r = V.api_oc_estimate(type("Q", (), {"query": {"core": "105", "mem": "300"}})())
        self.assertTrue(0 < r["fps_pct"][0] < r["fps_pct"][1] < 8, r)
        self.assertIn(r["zones"]["core"], ("green", "yellow", "red"))
        st = V.oc_status()
        self.assertIn("zones", st)
        self.assertIn("model", st["estimate"])
        self.assertEqual(st["measured"]["best"]["game"], "deadlock.exe")

    def test_state_file_follows_writes(self):
        V.oc_apply(45, 0)
        d = V.oc_state_read()
        self.assertEqual((d["core_mhz"], d["mem_mhz"]), (45, 0))
        self.assertIn("boot", d)
        V.api_oc_reset(Req({}))
        d = V.oc_state_read()
        self.assertEqual((d["core_mhz"], d["mem_mhz"]), (0, 0))


class FakeNvmlLib(object):
    """Stands in for nvml.dll: functions get ctypes byref() arguments, as with the real library."""

    def __init__(self, clock_offsets=True, set_code=0):
        self.raw = {0: 0, 2: 0}
        self.calls = []
        self.set_code = set_code
        lib = self

        def fn(name, impl):
            def f(*a):
                lib.calls.append(name)
                return impl(*a)
            setattr(self, name, f)

        def obj(x):
            return x._obj
        fn("nvmlInit_v2", lambda: 0)
        fn("nvmlShutdown", lambda: 0)
        fn("nvmlDeviceGetCount_v2", lambda p: setattr(obj(p), "value", 1) or 0)
        fn("nvmlDeviceGetHandleByIndex_v2", lambda i, p: setattr(obj(p), "value", 1234) or 0)
        if clock_offsets:
            def get_co(h, p):
                s = obj(p)
                if s.version != 0x1000018:
                    return 25
                s.clockOffsetMHz = lib.raw[s.type]
                s.minClockOffsetMHz, s.maxClockOffsetMHz = (-1000, 1000) if s.type == 0 else (-2000, 6000)
                return 0

            def set_co(h, p):
                s = obj(p)
                if lib.set_code:
                    return lib.set_code
                lib.raw[s.type] = s.clockOffsetMHz
                return 0
            fn("nvmlDeviceGetClockOffsets", get_co)
            fn("nvmlDeviceSetClockOffsets", set_co)

        def get_vf(t):
            return lambda h, p: setattr(obj(p), "value", lib.raw[t]) or 0

        def set_vf(t):
            return lambda h, v: lib.raw.__setitem__(t, v.value) or 0
        fn("nvmlDeviceGetGpcClkVfOffset", get_vf(0))
        fn("nvmlDeviceGetMemClkVfOffset", get_vf(2))
        fn("nvmlDeviceSetGpcClkVfOffset", set_vf(0))
        fn("nvmlDeviceSetMemClkVfOffset", set_vf(2))
        fn("nvmlDeviceGetGpcClkMinMaxVfOffset", lambda h, a, b: (setattr(obj(a), "value", -500),
                                                                 setattr(obj(b), "value", 500)) and 0)
        fn("nvmlDeviceGetMemClkMinMaxVfOffset", lambda h, a, b: (setattr(obj(a), "value", -1000),
                                                                 setattr(obj(b), "value", 3000)) and 0)


class RealDeviceClass(unittest.TestCase):
    def dev(self, lib):
        d = V.OcNvmlDevice()
        d.lib = lib
        return d

    def test_clock_offsets_method_and_mem_units(self):
        lib = FakeNvmlLib()
        d = self.dev(lib)
        p = d.probe()
        self.assertEqual((p["core"], p["mem"], p["method"]), (True, True, "nvml_clock_offsets"))
        self.assertEqual(p["range"], {"core_min": -1000, "core_max": 1000, "mem_min": -1000, "mem_max": 3000})
        d.set_offsets(105, 300)
        self.assertEqual(lib.raw, {0: 105, 2: 600})          # driver gets the doubled memory value
        self.assertEqual(d.get_offsets(), (105, 300))

    def test_vf_fallback(self):
        lib = FakeNvmlLib(clock_offsets=False)
        d = self.dev(lib)
        p = d.probe()
        self.assertEqual((p["core"], p["mem"], p["method"]), (True, True, "nvml_vf_offset"))
        self.assertEqual(p["range"]["mem_max"], 1500)
        d.set_offsets(-30, 250)
        self.assertEqual(lib.raw, {0: -30, 2: 500})
        self.assertEqual(d.get_offsets(), (-30, 250))

    def test_no_permission_marks_unsupported(self):
        lib = FakeNvmlLib(set_code=4)
        d = self.dev(lib)
        with self.assertRaises(V.OcDevError) as cm:
            d.set_offsets(30, 0)
        self.assertEqual(cm.exception.code, 4)
        d.mark_unsupported(4)
        p = d.probe()
        self.assertFalse(p["core"] or p["mem"])
        self.assertIn("administrator", p["reason"]["en"])
        self.assertIn("NVIDIA App", p["reason"]["pt"])

    def test_missing_library(self):
        d = V.OcNvmlDevice()
        d._load = lambda: (_ for _ in ()).throw(V.OcDevError("load", 12))
        p = d.probe()
        self.assertFalse(p["core"] or p["mem"])
        self.assertIn("nvml.dll", p["reason"]["en"])


if __name__ == "__main__":
    unittest.main()
