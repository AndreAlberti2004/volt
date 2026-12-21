# ===========================================================================
# MODULE 90_cli.py
# ===========================================================================
# -*- coding: utf-8 -*-
# 90_cli.py  [B6]  Entry points: main() dispatch, --selftest, --restore-all, --report, --timer-helper.
#
#   python volt.py                 launcher (85): elevated backend + Edge window, limited mode if UAC is declined
#   python volt.py --serve         backend server (80), started by the launcher through UAC
#   python volt.py --restore-all   reverts every change VOLT made (journal), console output, no UI
#   python volt.py --report        builds the report bundle for Claude, no UI
#   python volt.py --selftest      runs every probe with a per-check timeout -> volt_data/selftest.json
#                                  (never touches the real latest scan: the scans folder is snapshotted and restored)
#   --demo / --dry-run flow through every path; restore/report/selftest also self-elevate (one UAC prompt).

CLI_PROBE_TIMEOUT_S = 30.0
CLI_SCAN_TIMEOUT_S = 300.0

# (function name, args, kwargs, expected shape, timeout seconds). "@hw" / "@cpu" are filled from the hw_detect result.
CLI_PROBES = [
    ("is_admin", (), {}, "bool", 5),
    ("os_info", (), {}, "dict", 30),
    ("hw_detect", (), {"force": True}, "dict", 120),
    ("cpu_spec", ("@cpu",), {}, "dict", 10),
    ("ram_verdict", ("@hw",), {}, "dict", 10),
    ("detect_anticheat", (), {}, "list_ok_empty", 30),
    ("power_active_scheme", (), {}, "str", 15),
    ("power_schemes", (), {}, "list", 15),
    ("power_overlay_get", (), {}, "dict", 15),
    ("power_source", (), {}, "dict", 15),
    ("service_info", ("DiagTrack",), {}, "dict", 15),
    ("nvsmi_path", (), {}, "any", 10),
    ("gpu_info", (), {}, "dict", 30),
    ("display_paths", (), {}, "list", 30),
    ("timer_resolution_query", (), {}, "dict", 10),
    ("mouse_epp_get", (), {}, "bool", 10),
    ("process_list", (), {}, "list", 30),
    ("cpu_sets", (), {}, "list", 15),
    ("perf_snapshot", (), {"seconds": 2}, "dict", 30),
    ("background_snapshot", (), {"seconds": 2}, "dict", 30),
    ("startup_entries", (), {}, "list", 45),
    ("programs_list", (), {}, "list", 60),
    ("appx_list", (), {}, "list", 90),
    ("games_list", (), {}, "list_ok_empty", 60),
    ("gateway_ip", (), {}, "str", 15),
    ("net_adapters", (), {}, "list", 30),
    ("wifi_info", (), {}, "any", 20),
    ("icmp_ping", ("1.1.1.1",), {"count": 5}, "list", 20),
    ("drives_info", (), {}, "list", 60),
    ("trim_enabled", (), {}, "any", 15),
    ("hibernate_info", (), {}, "dict", 15),
    ("vbs_state", (), {}, "dict", 45),
    ("reboot_pending", (), {}, "list_ok_empty", 20),
    ("uptime_days", (), {}, "num", 10),
    ("av_products", (), {}, "list", 45),
    ("event_signals", (), {"days": 7}, "dict", 90),
    ("leftovers_scan", (), {}, "list_ok_empty", 45),
    ("sensors_sample", (), {}, "dict", 20),
    ("lhm_read", (), {}, "any", 10),
    ("tools_status", (), {}, "list", 30),
    ("cat_items", (), {}, "list", 60),
    ("journal_list", (), {}, "list_ok_empty", 15),
    ("scan_latest", (), {}, "any", 15),
    ("scan_history", (), {}, "list_ok_empty", 15),
]


def _cli_msg(en, pt):
    try:
        print(L(en, pt)[settings_get("lang", "pt")])
    except Exception:
        pass


def cli_setup_console():
    """-I makes Python ignore PYTHONIOENCODING: force UTF-8 with replacement ourselves (R6 1.1 item 6)."""
    for name in ("stdout", "stderr"):
        s = getattr(sys, name, None)
        if s is not None and hasattr(s, "reconfigure"):
            try:
                s.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def cli_interactive():
    try:
        return bool(sys.stdin) and sys.stdin.isatty()
    except Exception:
        return False


def cli_finish(rc):
    """When this copy runs in its own elevated console window, keep the result readable before it closes."""
    if LAUNCH_ARGS.elevated and cli_interactive():
        try:
            if rc:
                input(L("\nPress Enter to close...", "\nPressione Enter para fechar...")[settings_get("lang", "pt")])
            else:
                _cli_msg("\nThis window closes in 10 s.", "\nEsta janela fecha em 10 s.")
                time.sleep(10)
        except (EOFError, KeyboardInterrupt):
            pass
    return rc


def cli_reexec_for_dirs(argv=None):
    """--data-dir/--tools-dir arrive as arguments after UAC (the environment does not cross it). 00_header reads
    them from the environment at import, so re-run once with the variables set. None = nothing to do."""
    argv = list(sys.argv[1:] if argv is None else argv)
    env = None
    for opt, var, cur in (("data_dir", "VOLT_DATA_DIR", DATA_DIR), ("tools_dir", "VOLT_TOOLS_DIR", TOOLS_DIR)):
        want = getattr(LAUNCH_ARGS, opt)
        if want and os.path.normcase(os.path.abspath(want)) != os.path.normcase(os.path.abspath(cur)):
            env = env or dict(os.environ)
            env[var] = want
    if env is None:
        return None
    if os.environ.get("VOLT_REEXEC"):
        log("data folder re-exec skipped (loop guard)", level="warn")
        return None
    env["VOLT_REEXEC"] = "1"
    clean, skip = [], False
    for a in argv:
        if skip:
            skip = False
            continue
        if a in ("--data-dir", "--tools-dir"):
            skip = True
            continue
        if a.startswith("--data-dir=") or a.startswith("--tools-dir="):
            continue
        clean.append(a)
    return subprocess.call(launch_python_cmd() + clean, env=env)


def cli_elevate_if_needed(flag, required):
    """None = continue in this process. Otherwise the exit code of the elevated copy (or 3 if required and denied)."""
    if not IS_WIN or DEMO or launch_is_admin() or ARGS.no_elevate or LAUNCH_ARGS.elevated:
        return None
    _cli_msg("Asking Windows for Administrator (one UAC prompt)...",
             "Pedindo permissão de administrador ao Windows (uma janela do UAC)...")
    res = launch_elevate([flag] + launch_passthrough_args(), show=_LAUNCH_SW_SHOWNORMAL)
    if res.get("ok"):
        _cli_msg("Running as Administrator in another window. Waiting for it to finish...",
                 "Rodando como administrador em outra janela. Aguardando terminar...")
        h = res.get("process")
        code = 0
        while h:
            alive, c = launch_proc_state(h)
            if alive is not True:
                code = c if c is not None else 0
                break
            time.sleep(0.5)
        launch_close_handle(h)
        return int(code)
    if required:
        _cli_msg("This needs Administrator. Nothing was changed.", "Isso precisa de administrador. Nada foi alterado.")
        return 3
    _cli_msg("No Administrator: running here with limited readings.",
             "Sem administrador: rodando aqui com leituras limitadas.")
    return None


# ---------------------------------------------------------------------------
# --selftest
# ---------------------------------------------------------------------------

def cli_short(value, n=160):
    try:
        s = json.dumps(anonymize_obj(value), ensure_ascii=False, default=str)
    except Exception:
        s = repr(value)
    return s if len(s) <= n else s[:n - 3] + "..."


def cli_classify(value, expect):
    """ok / empty / degraded, from the declared shape (R6: 'no exception' alone is not 'ok')."""
    if value is None:
        return "empty"
    if isinstance(value, dict):
        if value.get("error") or value.get("ok") is False:
            return "degraded"
        if not value:
            return "empty"
        if len(value) >= 4 and sum(1 for v in value.values() if v is None) * 2 > len(value):
            return "degraded"
        return "ok" if expect in ("dict", "any") else "degraded"
    if isinstance(value, (list, tuple)):
        if not value:
            return "ok" if expect == "list_ok_empty" else "empty"
        return "ok" if expect in ("list", "list_ok_empty", "any") else "degraded"
    if isinstance(value, bool):
        return "ok" if expect in ("bool", "any") else "degraded"
    if isinstance(value, (int, float)):
        return "ok" if expect in ("num", "any") else "degraded"
    if isinstance(value, str):
        if not value.strip():
            return "empty"
        return "ok" if expect in ("str", "any") else "degraded"
    return "ok"


def cli_run_probe(fn, args, kwargs, timeout):
    """Run one probe in a worker thread with a deadline. Returns {status?, value, error, ms}."""
    box = {}

    def work():
        t = time.perf_counter()
        try:
            box["value"] = fn(*args, **kwargs)
        except Exception as e:
            box["error"] = ("%s: %s" % (type(e).__name__, e))[:300]
        box["ms"] = int((time.perf_counter() - t) * 1000)
    th = threading.Thread(target=work, name="volt-selftest", daemon=True)
    th.start()
    th.join(timeout)
    if th.is_alive():
        return {"status": "timeout", "ms": int(timeout * 1000), "error": "no answer in %ds" % int(timeout)}
    return box


def cli_protect_snapshot():
    """Bytes of every scan/score/history file, so the selftest can never replace his real latest scan."""
    snap = {}
    for dirpath, _dirs, files in os.walk(PATHS["scans"]):
        for f in files:
            p = os.path.join(dirpath, f)
            try:
                snap[p] = open(p, "rb").read() if os.path.getsize(p) <= 16 * 1024 * 1024 else None
            except OSError:
                pass
    try:
        for f in os.listdir(DATA_DIR):
            p = os.path.join(DATA_DIR, f)
            if os.path.isfile(p) and re.search(r"scan|score|history", f, re.I):
                snap[p] = open(p, "rb").read()
    except OSError:
        pass
    return snap


def cli_protect_restore(snap):
    restored = removed = 0
    current = []
    for dirpath, _dirs, files in os.walk(PATHS["scans"]):
        current += [os.path.join(dirpath, f) for f in files]
    try:
        current += [os.path.join(DATA_DIR, f) for f in os.listdir(DATA_DIR)
                    if os.path.isfile(os.path.join(DATA_DIR, f)) and re.search(r"scan|score|history", f, re.I)]
    except OSError:
        pass
    for p in current:
        if p not in snap:
            try:
                os.remove(p)
                removed += 1
            except OSError:
                pass
    for p, data in snap.items():
        if data is None:
            continue
        try:
            same = os.path.exists(p) and open(p, "rb").read() == data
            if not same:
                tmp = p + ".restore.tmp"
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, p)
                restored += 1
        except OSError:
            log_exc("selftest restore %s" % p)
    return {"restored": restored, "removed": removed}


def cli_selftest_custom():
    """Checks that belong to 80/85: data folder, loopback server, browser, elevation."""
    out = []

    def add(name, status, value=None, error=None, ms=0):
        out.append({"name": name, "status": status, "ms": ms, "value": cli_short(value), "error": error})
    t = time.perf_counter()
    try:
        p = os.path.join(DATA_DIR, ".selftest_write.tmp")
        with open(p, "w", encoding="utf-8") as f:
            f.write("ok")
        os.remove(p)
        add("data_dir_writable", "ok", anonymize_path(DATA_DIR), ms=int((time.perf_counter() - t) * 1000))
    except OSError as e:
        add("data_dir_writable", "error", None, str(e))
    t = time.perf_counter()
    prev = SRV_APP[0]
    try:
        app = srv_start(port=0, watchdog=False)
        ping = launch_ping(app.port)
        app.httpd.shutdown()
        app.httpd.server_close()
        add("server_loopback", "ok" if ping else "error", {"port": app.port, "ping": bool(ping)},
            None if ping else "ping failed", int((time.perf_counter() - t) * 1000))
    except Exception as e:
        add("server_loopback", "error", None, "%s: %s" % (type(e).__name__, e))
    finally:
        SRV_APP[0] = prev
    if IS_WIN:
        b = launch_find_browsers()
        add("browser", "ok" if b else "empty", [n for n, _ in b])
    else:
        add("browser", "skipped", None, "not Windows")
    add("elevation", "ok" if (launch_is_admin() or not IS_WIN) else "degraded", launch_is_admin())
    return out


def cli_selftest(include_scan=True, probes=None, timeout_scale=1.0):
    """Runs every probe (missing ones = skipped) and writes DATA_DIR/selftest.json. Returns the result dict."""
    t0 = time.perf_counter()
    checks = []
    ctx = {}
    for name, args, kwargs, expect, tmo in (probes if probes is not None else CLI_PROBES):
        fn = globals().get(name)
        if not callable(fn):
            checks.append({"name": name, "status": "skipped", "ms": 0, "value": None, "error": "not in this build"})
            continue
        real_args = []
        missing_ctx = False
        for a in args:
            if a == "@hw":
                a = ctx.get("hw")
            elif a == "@cpu":
                a = (ctx.get("hw") or {}).get("cpu")
            if a is None and args:
                missing_ctx = True
            real_args.append(a)
        if missing_ctx:
            checks.append({"name": name, "status": "skipped", "ms": 0, "value": None, "error": "needs hw_detect"})
            continue
        box = cli_run_probe(fn, real_args, kwargs, tmo * timeout_scale)
        if name == "hw_detect" and isinstance(box.get("value"), dict):
            ctx["hw"] = box["value"]
        if "status" in box:
            status = box["status"]
        elif "error" in box:
            status = "error"
        else:
            status = cli_classify(box.get("value"), expect)
        checks.append({"name": name, "status": status, "ms": box.get("ms", 0), "value": cli_short(box.get("value")),
                       "error": box.get("error")})
    checks += cli_selftest_custom()
    scan_guard = None
    if include_scan:
        fn = globals().get("health_full_scan")
        if callable(fn):
            snap = cli_protect_snapshot()
            job = {"id": "selftest", "kind": "selftest", "title": L("Self-test"), "status": "running", "pct": 0,
                   "message": L("")}
            box = cli_run_probe(fn, (job, {"save": False, "selftest": True, "quick": True}), {},
                                CLI_SCAN_TIMEOUT_S * timeout_scale)
            if box.get("status") == "timeout":
                time.sleep(1.0)
            scan_guard = cli_protect_restore(snap)
            val = box.get("value")
            status = box.get("status") or ("error" if "error" in box else cli_classify(val, "dict"))
            summary = None
            if isinstance(val, dict):
                cs = val.get("checks") or []
                summary = {"checks": len(cs), "score": (val.get("score") or {}).get("total")
                           if isinstance(val.get("score"), dict) else val.get("score"),
                           "error_checks": [c.get("id") for c in cs if isinstance(c, dict)
                                            and c.get("status") == "error"][:20]}
            checks.append({"name": "health_full_scan", "status": status, "ms": box.get("ms", 0),
                           "value": cli_short(summary), "error": box.get("error")})
        else:
            checks.append({"name": "health_full_scan", "status": "skipped", "ms": 0, "value": None,
                           "error": "not in this build"})
    counts = collections.Counter(c["status"] for c in checks)
    result = {"version": APP_VERSION, "when": now_iso(), "demo": DEMO, "dry": DRY_RUN, "admin": launch_is_admin(),
              "python": {"exe": sys.executable, "version": platform.python_version(),
                         "isolated": bool(sys.flags.isolated), "psutil": HAVE_PSUTIL, "numpy": HAVE_NUMPY},
              "platform": platform.platform(), "launcher": LAUNCH_ARGS.launcher or None,
              "took_s": round(time.perf_counter() - t0, 2), "counts": dict(counts),
              "failing": [c["name"] for c in checks if c["status"] in ("error", "timeout")],
              "scan_guard": scan_guard, "checks": checks}
    result = anonymize_obj(result)
    write_json(os.path.join(DATA_DIR, "selftest.json"), result)
    log("selftest: %s" % dict(counts))
    return result


def cli_selftest_main():
    r = cli_elevate_if_needed("--selftest", required=False)
    if r is not None:
        return r
    _cli_msg("VOLT self-test: running every probe (each one has a time limit)...",
             "Autoteste do VOLT: rodando cada leitura (cada uma tem tempo limite)...")
    res = cli_selftest()
    for c in res["checks"]:
        detail = c.get("error") or c.get("value") or ""
        try:
            print("  %-9s %-24s %7d ms  %s" % (c["status"], c["name"], c.get("ms") or 0, str(detail)[:70]))
        except Exception:
            pass
    print("  " + ", ".join("%s=%d" % kv for kv in sorted(res["counts"].items())))
    _cli_msg("Saved to %s" % anonymize_path(os.path.join(DATA_DIR, "selftest.json")),
             "Salvo em %s" % anonymize_path(os.path.join(DATA_DIR, "selftest.json")))
    return cli_finish(1 if res["failing"] else 0)


# ---------------------------------------------------------------------------
# --restore-all, --report, --timer-helper
# ---------------------------------------------------------------------------

def cli_restore_all():
    r = cli_elevate_if_needed("--restore-all", required=True)
    if r is not None:
        return r
    fn = globals().get("journal_restore_all")
    if not callable(fn):
        _cli_msg("Restore is not available in this build.", "A restauração não está disponível nesta versão.")
        return cli_finish(2)
    entries = None
    try:
        entries = (globals().get("journal_list") or (lambda: None))()
    except Exception:
        log_exc("journal_list (restore-all)")
    if isinstance(entries, dict):
        entries = entries.get("entries")
    if isinstance(entries, list):
        active = [e for e in entries if isinstance(e, dict) and e.get("status") == "applied"]
        kept = [e for e in active if e.get("kept")]
        _cli_msg("Changes VOLT made that are still active: %d. Kept on purpose (imported from VOLT 2, not undone "
                 "here): %d." % (len(active) - len(kept), len(kept)),
                 "Mudanças do VOLT ainda ativas: %d. Mantidas de propósito (vindas do VOLT 2, não são desfeitas "
                 "aqui): %d." % (len(active) - len(kept), len(kept)))
        if len(active) == len(kept):
            _cli_msg("Nothing to restore.", "Nada para restaurar.")
            return cli_finish(0)
    if not ARGS.yes and cli_interactive():
        try:
            ans = input(L("Type Y and Enter to undo everything (just Enter cancels): ",
                          "Digite S e Enter para desfazer tudo (só Enter cancela): ")[settings_get("lang", "pt")])
        except (EOFError, KeyboardInterrupt):
            ans = ""
        if ans.strip().lower() not in ("s", "sim", "y", "yes"):
            _cli_msg("Cancelled. Nothing was changed.", "Cancelado. Nada foi alterado.")
            return cli_finish(0)
    try:
        res = run_job_sync(fn)
    except Exception as e:
        log_exc("restore-all")
        _cli_msg("Restore failed: %s (details in volt_data\\logs\\volt.log)" % e,
                 "A restauração falhou: %s (detalhes em volt_data\\logs\\volt.log)" % e)
        return cli_finish(1)
    rc = 0
    lang = settings_get("lang", "pt")
    if isinstance(res, dict):
        for r in res.get("results") or []:
            if isinstance(r, dict) and r.get("result") in ("failed", "changed"):
                print("  %-8s %s" % (r.get("result"), cli_short(r.get("label") or r.get("target") or r.get("id"), 90)))
        for k in ("summary", "kept_note"):
            if isinstance(res.get(k), dict):
                print("  " + str(res[k].get(lang, "")))
        if any(isinstance(r, dict) and r.get("result") == "failed" for r in res.get("results") or []) \
                or res.get("ok") is False:
            rc = 1
        if res.get("reboot") or res.get("reboot_needed"):
            _cli_msg("Restart Windows to finish.", "Reinicie o Windows para concluir.")
    else:
        print("  " + cli_short(res, 300))
    if rc:
        _cli_msg("Some items could not be restored. See the list above and volt_data\\logs\\volt.log.",
                 "Alguns itens não puderam ser restaurados. Veja a lista acima e volt_data\\logs\\volt.log.")
    else:
        _cli_msg("Done. Everything VOLT changed was put back.", "Pronto. Tudo o que o VOLT mudou foi desfeito.")
    return cli_finish(rc)


def cli_report():
    r = None if ARGS.selftest else cli_elevate_if_needed("--report", required=False)
    if ARGS.selftest and r is None and IS_WIN and not DEMO and not launch_is_admin() and not ARGS.no_elevate \
            and not LAUNCH_ARGS.elevated:
        # one UAC prompt for both: the elevated copy runs the self-test and then builds the report
        _cli_msg("Asking Windows for Administrator (one UAC prompt)...",
                 "Pedindo permissão de administrador ao Windows (uma janela do UAC)...")
        res = launch_elevate(["--report", "--selftest"] + launch_passthrough_args(), show=_LAUNCH_SW_SHOWNORMAL)
        if res.get("ok"):
            h = res.get("process")
            code = 0
            while h:
                alive, c = launch_proc_state(h)
                if alive is not True:
                    code = c if c is not None else 0
                    break
                time.sleep(0.5)
            launch_close_handle(h)
            return int(code)
    if r is not None:
        return r
    if ARGS.selftest:
        _cli_msg("Step 1 of 2: self-test (every probe, each with a time limit)...",
                 "Passo 1 de 2: autoteste (cada leitura com tempo limite)...")
        try:
            st = cli_selftest()
            print("  " + ", ".join("%s=%d" % kv for kv in sorted(st["counts"].items())))
        except Exception:
            log_exc("selftest before report")
        _cli_msg("Step 2 of 2: report bundle...", "Passo 2 de 2: pacote do relatório...")
    fn = globals().get("report_cli")
    try:
        if callable(fn):
            rc = fn()
            return cli_finish(int(rc or 0) if isinstance(rc, (int, bool, type(None))) else 0)
        fn = globals().get("report_build")
        if callable(fn):
            res = run_job_sync(fn)
            path = res.get("path") if isinstance(res, dict) else None
            if path:
                _cli_msg("Report ready: %s" % path, "Relatório pronto: %s" % path)
                return cli_finish(0)
            _cli_msg("The report could not be built.", "Não consegui montar o relatório.")
            return cli_finish(1)
    except Exception as e:
        log_exc("report")
        _cli_msg("The report failed: %s" % e, "O relatório falhou: %s" % e)
        return cli_finish(1)
    _cli_msg("The report is not available in this build.", "O relatório não está disponível nesta versão.")
    return cli_finish(2)


def cli_timer_helper():
    fn = globals().get("timer_helper_main")
    if not callable(fn):
        log("timer helper requested but not in this build", level="error")
        return 2
    rc = fn()
    return int(rc or 0) if isinstance(rc, (int, bool, type(None))) else 0


def main():
    cli_setup_console()
    rc = cli_reexec_for_dirs()
    if rc is not None:
        sys.exit(rc)
    try:
        if ARGS.timer_helper:
            rc = cli_timer_helper()
        elif ARGS.serve:
            rc = srv_serve_main(limited=LAUNCH_ARGS.limited, open_window=False)
        elif ARGS.restore_all:
            rc = cli_restore_all()
        elif ARGS.report:
            rc = cli_report()
        elif ARGS.selftest:
            rc = cli_selftest_main()
        else:
            rc = launch_main()
    except KeyboardInterrupt:
        rc = 130
    except Exception as e:
        log_exc("main")
        _cli_msg("VOLT stopped with an error: %s. Details in volt_data\\logs\\volt.log" % e,
                 "O VOLT parou com um erro: %s. Detalhes em volt_data\\logs\\volt.log" % e)
        rc = 1
        if not ARGS.serve and not ARGS.timer_helper:
            cli_finish(rc)
    sys.exit(int(rc or 0))


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    main()
