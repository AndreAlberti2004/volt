# -*- coding: utf-8 -*-
"""Builds volt.py (one file, standard library only) from src/ and ui/.

  python build.py            write volt.py next to this file
  python build.py --check    also confirm every module compiles

Module order is src/ORDER.txt. The embedded pages (UI_HTML, GPU_STRESS_HTML, MANUAL_HTML) are inserted right after
the module named in PAGES_AFTER. The main UI is assembled as:
  app_head.html + app.css + ui/css/*.css (sorted) + app_body.html + app.js + ui/js/*.js (sorted) + app_tail.html
so new pages and styles live in their own files and never collide with the base UI.
"""
import glob, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
PAGES_AFTER = "70_tools.py"


def rd(*p):
    with open(os.path.join(HERE, *p), encoding="utf-8", newline="") as f:
        return f.read()


def extras(sub, ext):
    files = sorted(glob.glob(os.path.join(HERE, "ui", sub, "*" + ext)))
    out = ""
    for f in files:
        with open(f, encoding="utf-8", newline="") as h:
            body = h.read()
        if not body.endswith("\n"):
            body += "\n"
        out += body
    return out


def guard(name, text):
    if '"""' in text:
        sys.exit("build: %s contains a triple quote, which would break the raw string" % name)
    return text


def pages():
    ui = (rd("ui", "app_head.html") + rd("ui", "app.css") + extras("css", ".css") + rd("ui", "app_body.html")
          + rd("ui", "app.js") + extras("js", ".js") + rd("ui", "app_tail.html"))
    return (rd("ui", "_pages_prefix.txt")
            + 'UI_HTML = r"""' + guard("UI", ui) + '"""\n\n'
            + 'GPU_STRESS_HTML = r"""' + guard("gpu_stress", rd("ui", "gpu_stress.html")) + '"""\n\n'
            + 'MANUAL_HTML = r"""' + guard("manual", rd("ui", "manual.html")) + '"""\n'
            + rd("ui", "_pages_suffix.txt"))


def build():
    order = [l.strip() for l in rd("src", "ORDER.txt").splitlines() if l.strip() and not l.startswith("#")]
    out = []
    for name in order:
        out.append(rd("src", name))
        if name == PAGES_AFTER:
            out.append(pages())
    return "".join(out)


if __name__ == "__main__":
    text = build()
    dst = os.path.join(HERE, "volt.py")
    with open(dst, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    if "--check" in sys.argv:
        compile(text, dst, "exec")
    print("build: wrote %s (%d bytes, %d lines)" % (dst, len(text.encode("utf-8")), text.count("\n")))
