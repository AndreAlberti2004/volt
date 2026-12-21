import copy, json, os, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_TMP = tempfile.mkdtemp(prefix="volt_hs_")
os.environ["VOLT_DEMO"] = "1"
os.environ["VOLT_DATA_DIR"] = _TMP
sys.argv = ["volt.py"]
G = {"__name__": "volt_under_test", "__file__": os.path.join(HERE, "..", "volt.py")}
with open(os.path.join(HERE, "..", "volt.py"), encoding="utf-8") as _f:
    exec(compile(_f.read(), "volt.py", "exec"), G)

EVENTS_XML = """<?xml version="1.0"?>
<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event"><System><Provider Name="Application Error"/><EventID Qualifiers="0">1000</EventID><Level>2</Level><TimeCreated SystemTime="2026-12-09T21:02:50.123456700Z"/></System><EventData><Data>deadlock.exe</Data><Data>1.0.0.0</Data></EventData></Event>
<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event"><System><Provider Name="Application Error"/><EventID Qualifiers="0">1000</EventID><Level>2</Level><TimeCreated SystemTime="2026-12-10T10:00:00.000000000Z"/></System><EventData><Data>C:\\Games\\Deadlock.exe</Data></EventData></Event>
<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event"><System><Provider Name="Application Hang"/><EventID Qualifiers="0">1002</EventID><Level>2</Level><TimeCreated SystemTime="2026-12-11T10:00:00.000000000Z"/></System><EventData><Data>chrome.exe</Data></EventData></Event>
<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event"><System><Provider Name="Microsoft-Windows-MemoryDiagnostics-Results"/><EventID>1201</EventID><TimeCreated SystemTime="2026-05-01T08:00:00.000Z"/></System><UserData><Data>ok</Data></UserData></Event>
<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event"><System><Provider Name="Microsoft-Windows-MemoryDiagnostics-Results"/><EventID>1101</EventID><TimeCreated SystemTime="2026-06-01T08:00:00.000Z"/></System></Event>
"""

DISK_JSON = {"pd": [{"id": "0", "name": "KBG50ZNV1T02 KIOXIA", "media": "SSD", "bus": "NVMe", "health": "Healthy", "size": 1024209543168}],
             "rc": [{"id": "0", "temp": 41, "tmax": 81, "wear": 6, "rerr": 0, "rtot": 0, "werr": 0, "hours": 2910}],
             "part": {"l": "C", "disk": 0}}   # PowerShell collapses single-element arrays to an object

BATT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<BatteryReport xmlns="http://schemas.microsoft.com/battery/2012"><Batteries><Battery><Id>HP Battery</Id>
<DesignCapacity>83000</DesignCapacity><FullChargeCapacity>73040</FullChargeCapacity><CycleCount>142</CycleCount></Battery></Batteries></BatteryReport>"""


def demo_raw():
    return copy.deepcopy(G["_HS_DEMO"])


def check(res, comp, cid):
    c = [c for c in res["components"] if c["id"] == comp][0]
    return [k for k in c["checks"] if k["id"] == cid][0]


class Parsing(unittest.TestCase):
    def test_events_xml_and_crash_grouping(self):
        ev = G["hs_parse_events_xml"](EVENTS_XML)
        self.assertEqual(len(ev), 5)
        self.assertEqual(ev[0]["id"], 1000)
        self.assertEqual(ev[0]["data"][0], "deadlock.exe")
        g = G["hs_group_crashes"](ev, ["Deadlock.exe"])
        self.assertEqual(g[0]["exe"].lower(), "deadlock.exe")
        self.assertEqual(g[0]["n"], 2)
        self.assertTrue(g[0]["game"])
        self.assertFalse([x for x in g if x["exe"] == "chrome.exe"][0]["game"])
        self.assertEqual([x for x in g if x["exe"] == "chrome.exe"][0]["hangs"], 1)

    def test_bad_xml_is_empty(self):
        self.assertEqual(G["hs_parse_events_xml"]("garbage <Event"), [])
        self.assertEqual(G["hs_parse_events_xml"](""), [])

    def test_memdiag_newest_wins(self):
        m = G["hs_parse_memdiag"](G["hs_parse_events_xml"](EVENTS_XML))
        self.assertTrue(m["errors"])
        self.assertTrue(m["t"].startswith("2026-06"))
        self.assertIsNone(G["hs_parse_memdiag"]([]))

    def test_xpath(self):
        q = G["hs_xpath"]((1000, 1002), 30)
        self.assertIn("EventID=1000 or EventID=1002", q)
        self.assertIn("2592000000", q)
        self.assertIn("Provider[@Name='X']", G["hs_xpath"]((1,), 1, "X"))

    def test_disk_json_single_object(self):
        d = G["hs_parse_disk_json"](DISK_JSON)
        self.assertEqual(len(d), 1)
        self.assertEqual((d[0]["wear_pct"], d[0]["temp_c"], d[0]["letters"]), (6, 41, ["C"]))
        self.assertTrue(d[0]["has_counters"])
        self.assertEqual(G["hs_parse_disk_json"](None), [])

    def test_battery_xml(self):
        b = G["hs_parse_battery_xml"](BATT_XML)
        self.assertEqual(b[0]["cycles"], 142)
        self.assertAlmostEqual(b[0]["health_pct"], 88.0, places=1)
        self.assertEqual(G["hs_parse_battery_xml"]("<nope"), [])


class Scoring(unittest.TestCase):
    def test_demo_expected_statuses(self):
        r = G["hs_evaluate"](demo_raw())
        self.assertEqual(check(r, "gpu", "gpu_nvlddmkm")["status"], "warn")
        self.assertEqual(check(r, "disk", "disk_smart")["status"], "ok")
        self.assertEqual(check(r, "disk", "disk_free")["status"], "bad")
        self.assertEqual(check(r, "battery", "battery_health")["status"], "ok")
        self.assertEqual(check(r, "ram", "ram_sticks")["status"], "warn")
        self.assertEqual(check(r, "system", "sys_kp41")["status"], "warn")
        self.assertEqual(check(r, "ram", "ram_memdiag")["status"], "unknown")
        self.assertLessEqual(r["score"], 80)
        self.assertGreater(r["score"], 40)

    def test_unknown_never_ok(self):
        r = G["hs_evaluate"]({"days": 30})        # nothing readable at all
        for c in r["components"]:
            for k in c["checks"]:
                self.assertEqual(k["status"], "unknown", (c["id"], k["id"]))
        self.assertLess(r["score"], 60)
        self.assertEqual(G["hs_component_status"]([{"status": "unknown"}, {"status": "ok"}]), "unknown")

    def test_all_ok_scores_high_and_bad_caps(self):
        raw = demo_raw()
        raw["events"]["nvlddmkm"] = raw["events"]["tdr"] = raw["events"]["kp41"] = {"n": 0, "ids": {}, "levels": {}, "events": []}
        raw["drives"][0]["free"] = raw["drives"][0]["total"] // 2
        raw["memdiag"] = {"t": "2026-05-01", "errors": False}
        raw["hw"]["ram_modules"][1]["size_mb"] = 8192
        raw["nv_eval"]["sev"] = "ok"
        r = G["hs_evaluate"](raw)
        self.assertGreaterEqual(r["score"], 95)
        raw["events"]["whea"] = {"n": 1, "ids": {"18": 1}, "levels": {"1": 1}}
        r2 = G["hs_evaluate"](raw)
        self.assertEqual(check(r2, "cpu", "cpu_whea")["status"], "bad")
        self.assertLessEqual(r2["score"], 80)

    def test_thresholds(self):
        raw = demo_raw()
        raw["disks"][0]["health"] = "Warning"
        self.assertEqual(check(G["hs_evaluate"](raw), "disk", "disk_smart")["status"], "bad")
        raw = demo_raw()
        raw["battery"][0]["health_pct"] = 55
        self.assertEqual(check(G["hs_evaluate"](raw), "battery", "battery_health")["status"], "bad")
        raw = demo_raw()
        raw["battery"] = []
        self.assertNotIn("battery", [c["id"] for c in G["hs_evaluate"](raw)["components"]])
        raw = demo_raw()
        raw["crashes"][1]["n"] = 12
        self.assertEqual(check(G["hs_evaluate"](raw), "system", "sys_crash_games")["status"], "bad")

    def test_events_unreadable_is_unknown(self):
        raw = demo_raw()
        raw["events"] = {"ok": False, "error": "denied"}
        r = G["hs_evaluate"](raw)
        self.assertEqual(check(r, "gpu", "gpu_nvlddmkm")["status"], "unknown")
        self.assertEqual(check(r, "cpu", "cpu_whea")["status"], "unknown")


class DemoRoute(unittest.TestCase):
    def test_shape_and_persistence(self):
        job = {"id": "t1", "kind": "healthscan"}
        res = G["hs_run"](job, False)
        self.assertIsInstance(res["score"], int)
        self.assertTrue(0 <= res["score"] <= 100)
        self.assertIn("when", res)
        self.assertIn("seconds", res)
        ids = [c["id"] for c in res["components"]]
        self.assertEqual(ids, [i for i in G["HS_ORDER"] if i in ids])
        for c in res["components"]:
            self.assertIn(c["status"], ("ok", "warn", "bad", "unknown"))
            self.assertTrue(c["name"]["pt"] and c["name"]["en"] and c["summary"]["pt"] and c["summary"]["en"])
            for k in c["checks"]:
                for f in ("id", "name", "status", "value", "expected", "evidence", "fix", "source"):
                    self.assertIn(f, k)
                self.assertIn(k["status"], ("ok", "warn", "bad", "unknown"))
                if k["status"] != "ok":
                    self.assertTrue(k["fix"] and k["fix"]["pt"] and k["fix"]["en"], k["id"])
                self.assertNotIn("weight", k)
        json.dumps(res)
        last = G["api_healthscan_last"](None)
        self.assertEqual(last["when"], res["when"])
        self.assertTrue(os.path.isfile(os.path.join(_TMP, "healthscan", "last.json")))

    def test_history_keeps_ten(self):
        for _ in range(12):
            G["hs_run"]({"id": "t2"}, False)
        h = G["api_healthscan_history"](None)["items"]
        self.assertEqual(len(h), 10)
        self.assertIn("score", h[0])

    def test_routes_registered(self):
        pats = [r[3] for r in G["ROUTES"]]
        for p in ("/api/healthscan/run", "/api/healthscan/last"):
            self.assertIn(p, pats)

    def test_cancel(self):
        G["_JOB_CANCEL"]["tc"] = True
        try:
            self.assertIsNone(G["hs_run"]({"id": "tc"}, False))
        finally:
            G["_JOB_CANCEL"].pop("tc", None)


if __name__ == "__main__":
    unittest.main()
