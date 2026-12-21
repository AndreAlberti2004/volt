# -*- coding: utf-8 -*-
"""Overlay (81) and sessions (82): config validation, shared layout spec, runtime source, HWiNFO parser,
session statistics, downsampling and the demo routes. Runs on Linux: python3 -m unittest tests/test_overlay_sessions.py"""
import ast, json, os, re, struct, subprocess, sys, tempfile, time, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_TMP = tempfile.mkdtemp(prefix="volt_ov_")
os.environ["VOLT_DEMO"] = "1"
os.environ["VOLT_DATA_DIR"] = _TMP
sys.argv = ["volt.py"]
G = {"__name__": "volt_under_test", "__file__": os.path.join(HERE, "..", "volt.py")}
with open(os.path.join(HERE, "..", "volt.py"), encoding="utf-8") as _f:
    exec(compile(_f.read(), "volt.py", "exec"), G)

SPEC = G["OVERLAY_LAYOUT_SPEC"]
RT_SRC = G["OVERLAY_RUNTIME_SRC"]
RT = G["_ov_rt"]()


class Req(object):
    def __init__(self, query=None, body=None, params=None):
        self.query, self.body, self.params = query or {}, body or {}, params or {}


def call(method, path, query=None, body=None):
    fn, params = G["route_match"](method, path)
    assert fn is not None, "no route for %s %s" % (method, path)
    return fn(Req(query, body, params))


class Config(unittest.TestCase):
    def test_defaults_valid_and_complete(self):
        cfg = G["overlay_validate"]({})
        self.assertEqual(cfg["position"], "tl")
        self.assertEqual(cfg["layout"], "compact")
        on = [i["id"] for i in cfg["items"] if i["on"]]
        for want in ("fps", "fps_1low", "frametime", "gpu_temp", "gpu_util", "cpu_temp", "cpu_util", "vram"):
            self.assertIn(want, on)
        self.assertEqual(sorted(i["id"] for i in cfg["items"]), sorted(G["OVERLAY_ITEM_IDS"]))
        self.assertTrue(cfg["graph"]["on"])
        self.assertEqual(cfg["graph"]["metric"], "frametime")

    def test_clamps_and_rejects(self):
        cfg = G["overlay_validate"]({"scale": 9, "opacity": 0.01, "bg_opacity": -3, "update_ms": 10, "position": "zz",
                                     "theme": "x", "accent": "red", "font": "comic", "layout": "spiral",
                                     "graph": {"seconds": 999, "height": 2, "metric": "x"}, "hotkey": "A",
                                     "items": [{"id": "ram", "on": True}, {"id": "ram", "on": False}, {"id": "evil"}, 5],
                                     "x": -50, "y": 99999, "junk": 1})
        self.assertEqual(cfg["scale"], 2.0)
        self.assertEqual(cfg["opacity"], 0.2)
        self.assertEqual(cfg["bg_opacity"], 0.0)
        self.assertEqual(cfg["update_ms"], 250)
        self.assertEqual((cfg["position"], cfg["theme"], cfg["font"], cfg["layout"]), ("tl", "volt", "mono", "compact"))
        self.assertEqual(cfg["accent"], "#FFD91A")
        self.assertEqual(cfg["graph"], {"on": True, "metric": "frametime", "seconds": 30, "height": 16})
        self.assertEqual(cfg["hotkey"], "Ctrl+Shift+F10")          # a bare letter is refused
        self.assertEqual(cfg["items"][0], {"id": "ram", "on": True, "label": True})
        self.assertEqual(len(cfg["items"]), len(G["OVERLAY_ITEM_IDS"]))
        self.assertEqual((cfg["x"], cfg["y"]), (0, 4320))
        self.assertNotIn("junk", cfg)

    def test_hotkeys(self):
        ph = RT["parse_hotkey"]
        self.assertEqual(ph("ctrl+shift+f10")[2], "Ctrl+Shift+F10")
        self.assertEqual(ph("Shift+Alt+O")[:2], (1 | 4, ord("O")))
        self.assertEqual(ph("F9")[1], 0x78)
        self.assertIsNone(ph("Ctrl+Ctrl+X"))
        self.assertIsNone(ph("Hyper+X"))
        self.assertIsNone(ph(""))

    def test_persist_and_merge(self):
        G["overlay_config_set"]({"theme": "minimal", "scale": 1.25})
        cfg = G["overlay_config_get"]()
        self.assertEqual((cfg["theme"], cfg["scale"]), ("minimal", 1.25))
        G["overlay_config_set"]({"layout": "vertical"})            # partial update keeps the rest
        cfg = G["overlay_config_get"]()
        self.assertEqual((cfg["theme"], cfg["layout"]), ("minimal", "vertical"))
        G["overlay_config_set"](G["OVERLAY_DEFAULTS"])
        self.assertTrue(os.path.exists(os.path.join(_TMP, "overlay.json")))


class Spec(unittest.TestCase):
    def test_spec_shape(self):
        for k in ("text", "pad", "row_h", "radius", "themes", "items", "layouts", "font", "graph"):
            self.assertIn(k, SPEC)
        self.assertEqual(set(SPEC["items"]), set(G["OVERLAY_ITEM_IDS"]))
        for th in SPEC["themes"].values():
            for role in ("bg", "label", "value", "unit", "warn", "bad"):
                self.assertRegex(th[role], r"^#[0-9A-Fa-f]{6}$")
        json.dumps(SPEC)

    def test_config_route_returns_spec_and_layout(self):
        r = call("GET", "/api/overlay/config")
        self.assertIs(r["spec"], SPEC)
        self.assertIn("boxes", r["layout"])
        self.assertIn("accent", r["colors"])

    def test_layouts_fit_and_scale(self):
        base = G["overlay_validate"]({})
        for kind in ("compact", "vertical", "horizontal"):
            for sc in (0.75, 1.0, 2.0):
                cfg = G["overlay_validate"]({"layout": kind, "scale": sc}, base)
                lay, _col = G["overlay_layout"](cfg, "pt")
                self.assertGreater(lay["w"], 40)
                self.assertGreater(lay["h"], 20)
                for b in lay["boxes"]:
                    self.assertGreaterEqual(b["x"], 0)
                    self.assertLessEqual(b["x"] + b["w"], lay["w"], (kind, sc, b))
                    self.assertLessEqual(b["y"] + b["h"], lay["h"], (kind, sc, b))
                vals = [b["item"] for b in lay["boxes"] if b["role"] == "value"]
                self.assertEqual(len(vals), len(set(vals)))
                self.assertEqual(set(vals), {i["id"] for i in cfg["items"] if i["on"]})
                if lay["graph"]:
                    g = lay["graph"]
                    self.assertLessEqual(g["x"] + g["w"], lay["w"])
                    self.assertLessEqual(g["y"] + g["h"], lay["h"])
        l1, _ = G["overlay_layout"](G["overlay_validate"]({"scale": 1.0}), "pt")
        l2, _ = G["overlay_layout"](G["overlay_validate"]({"scale": 2.0}), "pt")
        self.assertAlmostEqual(l2["w"] / float(l1["w"]), 2.0, delta=0.05)

    def test_value_roles(self):
        it = SPEC["items"]
        self.assertEqual(RT["value_role"](it["cpu_temp"], 96), "bad")
        self.assertEqual(RT["value_role"](it["cpu_temp"], 91), "warn")
        self.assertEqual(RT["value_role"](it["cpu_temp"], 70), "value")
        self.assertEqual(RT["value_role"](it["battery"], 10), "bad")
        self.assertEqual(RT["value_role"](it["fps"], 280), "accent")
        self.assertEqual(RT["fmt_value"](it["frametime"], 3.456), "3.5")
        self.assertEqual(RT["fmt_value"](it["fps"], None), "--")


class Runtime(unittest.TestCase):
    def test_compiles_and_no_triple_double_quotes(self):
        self.assertNotIn('"' * 3, RT_SRC)
        self.assertNotIn("'" * 3, RT_SRC)
        compile(RT_SRC, "volt_overlay.py", "exec")

    def test_minimal_imports(self):
        tree = ast.parse(RT_SRC)
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                mods.add(node.module.split(".")[0])
        self.assertFalse(mods & {"psutil", "numpy", "tkinter", "urllib", "http", "asyncio"}, mods)

    def test_win32_signatures_are_pointer_safe(self):
        """Every fn(...) declaration names its restype and argtypes; handles, HWND, WPARAM/LPARAM are pointer-sized."""
        decl = re.findall(r"fn\((u|g|k|'shell32'), '(\w+)', ([\w.]+), \[([^\]]*)\]\)", RT_SRC.replace("\n", " "))
        names = {d[1] for d in decl}
        for must in ("CreateWindowExW", "UpdateLayeredWindow", "DefWindowProcW", "CreateDIBSection", "MapViewOfFile",
                     "OpenFileMappingW", "RegisterHotKey", "MsgWaitForMultipleObjects", "GetProcessTimes",
                     "K32GetProcessMemoryInfo", "SetWindowPos", "AssignProcessToJobObject"):
            self.assertIn(must, names)
        self.assertGreaterEqual(len(decl), 50)
        self.assertIn("WPARAM = c_.c_size_t", RT_SRC)
        self.assertIn("LPARAM = c_.c_ssize_t", RT_SRC)
        self.assertIn("LRESULT = c_.c_ssize_t", RT_SRC)
        self.assertIn("HANDLE = HWND = HDC = HGDI = HINST = c_.c_void_p", RT_SRC)
        dd = {d[1]: (d[2], d[3]) for d in decl}
        self.assertEqual(dd["DefWindowProcW"][0], "LRESULT")
        self.assertTrue(dd["CreateWindowExW"][0] == "HWND" and dd["MapViewOfFile"][0] == "c_.c_void_p")
        self.assertIn("WPARAM, LPARAM", dd["DefWindowProcW"][1])
        self.assertEqual(dd["VirtualQuery"][0], "SIZE_T")
        # no Win32 call outside the declared table (catches a forgotten signature)
        used = set(re.findall(r"\bw\.([A-Z]\w+)\(", RT_SRC)) | set(re.findall(r"self\.w\.([A-Z]\w+)\(", RT_SRC))
        self.assertFalse(used - names, used - names)

    def test_hwinfo_parser(self):
        num_s, size_s, size_r = 2, 264 + 128, 316 + 144

        def sensor(name):
            b = struct.pack("<II", 0xF0000300, 0) + name.encode().ljust(128, b"\0") + name.encode().ljust(128, b"\0")
            return b.ljust(size_s, b"\0")

        def reading(typ, sidx, label, unit, value):
            b = struct.pack("<III", typ, sidx, 7) + label.encode().ljust(128, b"\0") + label.encode().ljust(128, b"\0")
            b += unit.encode().ljust(16, b"\0") + struct.pack("<dddd", value, value, value, value)
            return b.ljust(size_r, b"\0")
        rd = [reading(6, 0, "P-core 0 Clock", "MHz", 4400.0), reading(6, 0, "P-core 1 Clock", "MHz", 4200.0),
              reading(6, 0, "E-core 6 Clock", "MHz", 3100.0), reading(1, 1, "Core Max", "C", 91.0),
              reading(1, 1, "CPU Package", "C", 88.0), reading(8, 1, "Package/Ring Thermal Throttling", "Yes/No", 1.0),
              reading(5, 1, "CPU Package Power", "W", 45.5), reading(1, 2, "GPU Hot Spot Temperature", "C", 84.0)]
        off_s = 48
        off_r = off_s + num_s * size_s
        hdr = struct.pack("<IIIq", 0x53695748, 2, 1, int(time.time())) + struct.pack(
            "<6I", off_s, size_s, num_s, off_r, size_r, len(rd))
        blob = hdr.ljust(off_s, b"\0") + sensor("CPU [#0]: Intel Core i7-13620H") + sensor(
            "CPU [#0]: Intel Core i7-13620H: DTS") + b"".join(rd)
        blob = bytearray(blob)
        # sensor 2 = GPU: patch the second sensor's successor by appending a third sensor slot is overkill; the GPU
        # reading points at index 2, which is out of range -> ignored (robustness against bad indices)
        read = lambda off, n: bytes(blob[off:off + n])
        idx = RT["hwinfo_index"](read)
        vals = RT["hwinfo_values"](read, idx)
        self.assertEqual(vals["cpu_temp"], 88.0)              # CPU Package preferred over Core Max
        self.assertEqual(vals["cpu_clock"], 4300.0)           # P-core average, E-cores ignored
        self.assertEqual(vals["cpu_thr"], 1)
        self.assertEqual(vals["cpu_power"], 45.5)
        self.assertNotIn("gpu_hotspot", vals)
        self.assertEqual(RT["hwinfo_index"](lambda off, n: b"DEAD".ljust(n, b"\0") if off == 0 else b"\0" * n),
                         {"dead": True})
        self.assertIsNone(RT["hwinfo_index"](lambda off, n: b""))

    def test_presentmon_header(self):
        c = RT["pm_columns"]("Application,ProcessID,SwapChainAddress,PresentRuntime,MsBetweenPresents,MsPCLatency".split(","))
        self.assertEqual((c["app"], c["pid"], c["ft"], c["lat"]), (0, 1, 4, 5))
        c = RT["pm_columns"](["Application", "ProcessID", "CPUBusy", "CPUWait"])
        self.assertEqual((c["ft"], c["busy"], c["wait"]), (None, 2, 3))
        self.assertIsNone(RT["pm_columns"](["foo", "bar"]))

    def test_frames_ring(self):
        F = RT["Frames"]
        f = F(cap=1000)
        now = time.time()
        for _ in range(3000):
            f.add(4.0, 10.0, now)
        self.assertEqual(len(f.ft), 1000)                     # fixed size
        self.assertAlmostEqual(f.fps(now), 250.0, places=3)
        for _ in range(20):                                   # 2% slow frames -> the 1% low is the slow ones
            f.add(20.0, None, now)
        self.assertLess(f.low1(now, 10), 100)
        self.assertIsNone(f.fps(now + 5))                     # stale -> no fps
        g = f.graph(now, 2, 50)
        self.assertEqual(len(g), 50)
        self.assertEqual(max(v for v in g if v), 20.0)

    def test_headless_runtime_records_a_session(self):
        rt_dir = os.path.join(_TMP, "rt_test")
        os.makedirs(rt_dir, exist_ok=True)
        script = os.path.join(rt_dir, "volt_overlay.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write(RT_SRC)
        paths = {"sessions": os.path.join(rt_dir, "sess"), "status": os.path.join(rt_dir, "status.json"),
                 "cmd": os.path.join(rt_dir, "cmd.json"), "stop": os.path.join(rt_dir, "stop")}
        run = {"config": G["overlay_validate"]({}), "spec": SPEC, "lang": "pt", "paths": paths, "min_session_s": 0}
        with open(os.path.join(rt_dir, "run.json"), "w") as f:
            json.dump(run, f)
        p = subprocess.run([sys.executable, "-I", script, os.path.join(rt_dir, "run.json"), "--headless", "--seconds", "8"],
                           capture_output=True, timeout=40)
        self.assertEqual(p.returncode, 0, p.stderr[-800:])
        with open(paths["status"]) as fh:
            st = json.load(fh)
        self.assertFalse(st["running"])
        self.assertEqual(st["errors"], [])
        self.assertLess(st["rss_mb"], 30)
        metas = [n for n in os.listdir(paths["sessions"]) if n.endswith(".meta.json")]
        self.assertEqual(len(metas), 1)
        with open(os.path.join(paths["sessions"], metas[0])) as fh:
            meta = json.load(fh)
        self.assertGreater(meta["frames"], 500)
        self.assertFalse(meta["active"])
        samples = G["read_jsonl"](os.path.join(paths["sessions"], meta["id"] + ".jsonl"))
        stt = G["session_stats"](meta, samples)
        self.assertTrue(stt["fps"]["exact"])
        self.assertTrue(200 < stt["fps"]["avg"] < 340, stt["fps"])


class Stats(unittest.TestCase):
    def synth(self, n=900, fps=250.0, hot=False):
        t0 = 1_800_000_000.0
        hist = {}
        frames = 0
        ft_sum = 0.0
        rows = []
        for i in range(n):
            f = int(fps)
            frames += f
            hist[str(int(1000.0 / fps * 10))] = hist.get(str(int(1000.0 / fps * 10)), 0) + f - 2
            hist["200"] = hist.get("200", 0) + 2        # two 20 ms frames per second -> 1% low about 50 fps? no: 0.8%
            ft_sum += (f - 2) * 1000.0 / fps + 40.0
            rows.append({"ts": t0 + i, "fps": fps, "fps_1low_window": 140.0, "ft_p99": 7.0, "frames": f,
                         "cpu_temp": 96.0 if hot and i % 3 == 0 else 80.0, "gpu_temp": 70, "gpu_util": 97,
                         "gpu_reasons": 0x4 | (0x40 if i % 10 == 0 else 0), "cpu_thr": 0, "ram": 20.0, "vram": 6.0,
                         "gpu_power": 78.0, "cpu_util": 40.0})
        meta = {"id": "sX", "start": t0, "end": t0 + n, "seconds": n, "frames": frames, "ft_sum_ms": ft_sum,
                "ft_max": 20.0, "ft_bin_ms": 0.1, "ft_hist": hist, "source": "volt"}
        return meta, rows

    def test_exact_stats_from_histogram(self):
        meta, rows = self.synth()
        st = G["session_stats"](meta, rows)
        self.assertTrue(st["fps"]["exact"])
        self.assertAlmostEqual(st["frametime"]["p50"], 4.05, places=2)
        self.assertAlmostEqual(st["frametime"]["p999"], 20.05, places=2)    # 0.8% of frames at 20 ms
        self.assertAlmostEqual(st["fps"]["p01"], 1000 / 20.05, places=0)
        self.assertEqual(st["frametime"]["stutters"], 2 * 900)
        self.assertEqual(st["throttle"]["gpu_pct"], 10.0)
        self.assertEqual(st["throttle"]["reasons"]["sw_power_cap"], 100.0)
        self.assertEqual(st["time_above"]["cpu_90c_s"], 0)
        hot = G["session_stats"](*self.synth(hot=True))
        self.assertEqual(hot["time_above"]["cpu_90c_s"], 300)
        self.assertEqual(hot["cpu"]["temp_max"], 96.0)
        f = G["session_findings"](hot)
        bad = [x for x in f if x["sev"] == "bad"]
        self.assertTrue(any("96" in x["en"] and "300" in x["pt"] for x in bad), f)
        for x in f:
            self.assertTrue(x["en"] and x["pt"] and x["sev"] in ("ok", "warn", "bad"))

    def test_fallback_without_histogram(self):
        meta, rows = self.synth(n=60)
        for k in ("ft_hist", "frames", "ft_sum_ms"):
            meta.pop(k)
        st = G["session_stats"](meta, rows)
        self.assertFalse(st["fps"]["exact"])
        self.assertEqual(st["fps"]["avg"], 250.0)
        self.assertEqual(st["fps"]["p1"], 140.0)

    def test_empty(self):
        st = G["session_stats"]({}, [])
        self.assertIsNone(st["fps"]["avg"])
        self.assertTrue(G["session_findings"](st))

    def test_downsample(self):
        t = list(range(5000))
        ser = {"fps": [float(i % 300) for i in t], "fps_1low_window": [100.0] * 4999 + [5.0], "ft_p99": [3.0] * 4999 + [99.0]}
        tt, out = G["session_downsample"](t, ser, 600)
        self.assertLessEqual(len(tt), 600)
        self.assertTrue(all(len(v) == len(tt) for v in out.values()))
        self.assertEqual(min(out["fps_1low_window"]), 5.0)      # dips survive
        self.assertEqual(max(out["ft_p99"]), 99.0)              # spikes survive
        tt, out = G["session_downsample"](t[:10], {"fps": [1.0] * 10}, 600)
        self.assertEqual(len(tt), 10)


class DemoRoutes(unittest.TestCase):
    def test_overlay_routes(self):
        st = call("GET", "/api/overlay/status")
        self.assertFalse(st["running"])
        st = call("POST", "/api/overlay/start")
        self.assertTrue(st["running"])
        self.assertEqual(st["fps_source"], "presentmon")
        self.assertLess(st["rss_mb"], 30)
        s = call("GET", "/api/overlay/sample")
        for iid in G["OVERLAY_ITEM_IDS"]:
            self.assertIn(iid, s)
            self.assertIn(iid, s["text"])
        self.assertTrue(236 <= s["fps"] <= 318)
        self.assertTrue(118 <= s["fps_1low"] <= 172)
        self.assertTrue(70 <= s["gpu_temp"] <= 79)
        self.assertTrue(80 <= s["cpu_temp"] <= 92)
        self.assertEqual(len(s["graph"]), 60)
        r = call("POST", "/api/overlay/config", body={"theme": "mono"})
        self.assertEqual(r["config"]["theme"], "mono")
        r = call("POST", "/api/overlay/preview_layout", body={"layout": "horizontal"})
        self.assertEqual(r["layout"]["layout"], "horizontal")
        self.assertEqual(G["overlay_config_get"]()["layout"], "compact")   # preview does not save
        self.assertFalse(call("POST", "/api/overlay/stop")["running"])
        call("POST", "/api/overlay/config", body=G["OVERLAY_DEFAULTS"])

    def test_sessions_routes(self):
        rows = call("GET", "/api/sessions")
        games = [r["game"] for r in rows]
        self.assertEqual(sorted(games), ["cs2.exe", "deadlock.exe", "deadlock.exe", "rocketleague.exe"])
        dl = [r for r in rows if r["game"] == "deadlock.exe"][0]
        self.assertTrue(250 <= dl["avg_fps"] <= 310, dl)
        self.assertTrue(120 <= dl["p1_low"] <= 172, dl)
        d = call("GET", "/api/sessions/" + dl["id"])
        self.assertLessEqual(len(d["series"]["t"]), 600)
        for k in ("fps", "frametime", "cpu", "gpu", "ram", "throttle", "time_above"):
            self.assertIn(k, d["stats"])
        self.assertTrue(d["findings"])
        self.assertNotIn("ft_hist", d["meta"])
        c = call("GET", "/api/sessions/compare", query={"a": rows[1]["id"], "b": rows[0]["id"]})
        self.assertIn("avg_fps", c["delta"])
        self.assertTrue(c["findings"])
        again = call("GET", "/api/sessions")                       # deterministic + cached
        self.assertEqual([r["avg_fps"] for r in again], [r["avg_fps"] for r in rows])
        with self.assertRaises(G["ApiError"]):
            call("GET", "/api/sessions/..%2f..%2fsettings")
        with self.assertRaises(G["ApiError"]):
            call("POST", "/api/sessions/delete", body={"id": "../x"})

    def test_manual_session_start_stop_delete(self):
        r = call("POST", "/api/sessions/start", body={"label": "teste"})
        self.assertEqual(r["via"], "volt")
        with self.assertRaises(G["ApiError"]):
            call("POST", "/api/sessions/delete", body={"id": r["id"]})    # still recording
        time.sleep(2.4)
        call("POST", "/api/sessions/stop")
        d = call("GET", "/api/sessions/" + r["id"])
        self.assertEqual(d["meta"]["label"], "teste")
        self.assertIn(G["session_oc_info"](d["meta"])["state"], ("stock", "oc"))
        self.assertGreaterEqual(d["stats"]["samples"], 2)
        self.assertTrue(call("POST", "/api/sessions/delete", body={"id": r["id"]})["ok"])
        self.assertNotIn(r["id"], [x["id"] for x in call("GET", "/api/sessions")])


class OcTagging(unittest.TestCase):
    def test_oc_info_states(self):
        f = G["session_oc_info"]
        self.assertEqual(f({})["state"], "unknown")
        z = {"core_mhz": 0, "mem_mhz": 0}
        o = {"core_mhz": 105, "mem_mhz": 300}
        self.assertEqual(f({"oc": {"start": z, "end": z}})["state"], "stock")
        r = f({"oc": {"start": o, "end": o}})
        self.assertEqual((r["state"], r["core_mhz"], r["mem_mhz"]), ("oc", 105, 300))
        self.assertEqual(f({"oc": {"start": z, "end": o}})["state"], "mixed")
        self.assertEqual(f({"oc": {"start": o, "end": o, "changed": True}})["state"], "mixed")

    def test_demo_rows_tagged_and_measured_gain(self):
        rows = call("GET", "/api/sessions")
        dl = [r for r in rows if r["game"] == "deadlock.exe"]
        states = sorted((r["oc"]["state"], r["oc"]["core_mhz"], r["oc"]["mem_mhz"]) for r in dl)
        self.assertEqual(states, [("oc", 105, 300), ("stock", 0, 0)])
        for r in rows:
            self.assertIn(r["oc"]["state"], ("stock", "oc"))
            self.assertIsNotNone(r["power_cap_pct"])
        m = G["sessions_oc_measured"](rows)
        best = m["best"]
        self.assertEqual(best["game"], "deadlock.exe")
        self.assertEqual(best["oc"], {"core_mhz": 105, "mem_mhz": 300})
        self.assertTrue(1.5 <= best["delta"]["avg_fps_pct"] <= 4.5, best["delta"])
        self.assertTrue(0.3 <= best["delta"]["gpu_temp_avg"] <= 1.8, best["delta"])
        self.assertEqual(best["verdict"], "gain")
        self.assertEqual({p["game"] for p in m["pending"]}, {"cs2.exe", "rocketleague.exe"})

    def test_measured_excludes_mixed_unknown_short(self):
        def row(i, state, fps, secs=600, core=0, mem=0):
            return {"id": "x%d" % i, "game": "g.exe", "seconds": secs, "avg_fps": fps, "p1_low": fps / 2,
                    "gpu_temp_avg": 70, "gpu_temp_max": 75, "gpu_power_avg": 80,
                    "oc": {"state": state, "core_mhz": core, "mem_mhz": mem}}
        rows = [row(1, "stock", 100), row(2, "oc", 101, core=60), row(3, "mixed", 200, core=60),
                row(4, "unknown", 300), row(5, "oc", 400, secs=30, core=60)]
        best = G["sessions_oc_measured"](rows)["best"]
        self.assertEqual(best["stock"]["ids"], ["x1"])
        self.assertEqual(best["with"]["ids"], ["x2"])
        self.assertEqual(best["verdict"], "noise")          # +1 % between different matches

    def test_compare_reports_offsets(self):
        rows = call("GET", "/api/sessions")
        dl = sorted([r for r in rows if r["game"] == "deadlock.exe"], key=lambda r: r["oc"]["core_mhz"])
        c = call("GET", "/api/sessions/compare", query={"a": dl[0]["id"], "b": dl[1]["id"]})
        self.assertEqual(c["oc"]["a"]["state"], "stock")
        self.assertEqual(c["oc"]["b"]["core_mhz"], 105)
        self.assertTrue(any("+105/+300" in f["pt"] for f in c["findings"]), c["findings"])

    def test_runtime_reads_state_file_with_boot_check(self):
        ns = {}
        exec(compile(RT_SRC, "volt_overlay.py", "exec"), ns)
        p = os.path.join(_TMP, "oc_state_test.json")
        self.assertIsNone(ns["read_oc_state"](p, 1000.0))
        with open(p, "w") as f:
            json.dump({"core_mhz": 105, "mem_mhz": 300, "boot": 1000.0}, f)
        self.assertEqual(ns["read_oc_state"](p, 1010.0), {"core_mhz": 105, "mem_mhz": 300})
        self.assertEqual(ns["read_oc_state"](p, 9000.0), {"core_mhz": 0, "mem_mhz": 0})    # rebooted since
        rec = ns["Recorder"](os.path.join(_TMP, "rec_oc"), p)
        rec.boot = 1000.0
        rec.start("g.exe", 1, auto=False, now=time.time())
        with open(p, "w") as f:
            json.dump({"core_mhz": 0, "mem_mhz": 0, "boot": 1000.0}, f)
        meta = rec.meta(time.time())
        self.assertEqual(meta["oc"]["start"], {"core_mhz": 105, "mem_mhz": 300})
        self.assertTrue(meta["oc"]["changed"])
        rec.stop()
        self.assertEqual(G["session_oc_info"](meta)["state"], "mixed")


if __name__ == "__main__":
    unittest.main()
