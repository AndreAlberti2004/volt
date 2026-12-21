# ===========================================================================
# MODULE 80_server.py
# ===========================================================================
# -*- coding: utf-8 -*-
# 80_server.py  [B6]  Local HTTP server: security middleware, sessions, SSE, job routes, idle shutdown.
#
# Security model (validated in reports/S8_ui_arch.md section 2; every defence has a test in tests/test_server.py):
#   * bind 127.0.0.1 on a random port, SO_EXCLUSIVEADDRUSE on Windows, allow_reuse_address = False
#   * Host header must be exactly 127.0.0.1:<port> (DNS rebinding); never "localhost" so there is ONE origin
#   * Sec-Fetch-Site, when present, must be same-origin or none; Origin, when present, must equal ours
#   * the window URL carries a one-time key (/auth?k=...) redeemed for an HttpOnly SameSite=Strict cookie
#   * every POST needs the X-Volt-CSRF header (HMAC of the session), served in <meta name="volt-csrf">
#   * strict CSP: scripts only with the per-response nonce injected into every <script> tag; styles may be inline
#   * 1 MiB body cap, Content-Length required, JSON only (text/plain only for the sendBeacon "bye")
#   * at most 32 concurrent connections, 30 s socket timeout, no CORS at all (OPTIONS -> 405)
# Liveness: the UI's SSE stream is the window signal (never the msedge PID: Edge relaunches itself unelevated).
# The watchdog counts 0.5 s ticks, so a laptop sleep never looks like "window gone for an hour".
#
# Route handlers registered with @route(...) by any module receive a SrvRequest (req.query, req.body, req.params,
# req.path, req.method, req.app) and return a JSON-serializable object, a (status, obj) tuple, or SrvRaw(...).

import hmac as _srv_hmac
import select as _srv_select
import socketserver as _srv_socketserver

SRV_MAX_BODY = 1 << 20              # 1 MiB
SRV_MAX_CONNECTIONS = 256
SRV_SSE_MAX_LIFE_S = 60.0           # each SSE stream ends after 60 s and the browser reconnects (bounded threads)
SRV_BOOT_KEY_TTL = 120.0            # seconds a one-time window key stays valid
SRV_TICK_S = 0.5                    # watchdog tick
SRV_BYE_GRACE_S = 3.0               # after the pagehide beacon (a reload reconnects in well under a second)
SRV_SSE_GRACE_S = 1800.0            # silence alone never closes VOLT quickly: on his PC the window went silent while open
                                    # (2026-11-03, twice). Only the close beacon (3 s) or 30 min of silence stop it.
SRV_POLL_GRACE_S = 1800.0             # clients that never opened an SSE stream (polling fallback)
SRV_BOOT_TIMEOUT_S = 120.0          # no window ever connected -> give up
SRV_JOB_STOP_WAIT_S = 8.0           # how long shutdown waits for a running job to honour cancel
SRV_COOKIE_PREFIX = "volt_s_"       # + port: cookies are not port-isolated, the name is
SRV_APP = [None]                    # the running SrvApp (for other modules: srv_window_url, srv_current)
SRV_SHUTDOWN_HOOKS = []             # callables run (no args) at shutdown, newest first
# functions of other modules called with no arguments, in this order, when the server stops (temporary changes are
# undone: stress workers + temporary GPU preference, the timer pin helper, temporary journal entries, sensors)
SRV_SHUTDOWN_NAMES = ("stress_shutdown", "fix_timer_stop", "journal_cleanup_temporary", "sensors_stop",
                      "sessions_shutdown")
# ... and when an elevated/dry backend starts (crash recovery of a previous session)
SRV_STARTUP_NAMES = ("journal_recover", "journal_cleanup_temporary", "stress_cleanup_temporary", "overlay_autostart")

# POST routes refused in limited (no administrator) mode. Other modules may append prefixes.
SRV_ADMIN_PREFIXES = [
    "/api/catalog/apply", "/api/catalog/revert", "/api/plan/apply", "/api/fixes/apply", "/api/fixes/undo",
    "/api/cleaner/run", "/api/startup/set", "/api/services/set", "/api/programs/uninstall", "/api/games/gpu_pref",
    "/api/journal/undo", "/api/restore_all", "/api/restore_point", "/api/hp/",
]

SRV_SEC_HEADERS_API = {
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
}

_SRV_INLINE_HANDLER_RX = re.compile(
    r"""\son(?:click|dblclick|change|input|submit|reset|load|error|key(?:down|up|press)|mouse[a-z]+|pointer[a-z]+|"""
    r"""touch[a-z]+|focus|blur|contextmenu|wheel|scroll|resize|drag[a-z]*|drop|select|toggle|animation[a-z]+|"""
    r"""transition[a-z]+)\s*=\s*["']""", re.I)
_SRV_SCRIPT_TAG_RX = re.compile(r"<script(?=[\s>])", re.I)
_SRV_HEAD_RX = re.compile(r"<head(\s[^>]*)?>", re.I)
_SRV_CSRF_META_RX = re.compile(r"""<meta\s+name=["']volt-csrf["']\s+content=["'][^"']*["']\s*/?>""", re.I)
_SRV_PAGES = ("/", "/stress/gpu", "/manual")

_SRV_FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><rect width="16" height="16" rx="3" '
                'fill="#0d1117"/><path d="M9 1.5L3.5 9h4l-1 5.5L12.5 7h-4z" fill="#f5c542"/></svg>')

_SRV_EXPIRED_PAGE = (
    '<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>VOLT</title>'
    '<body style="background:#0d1117;color:#e6edf3;font:15px system-ui,Segoe UI,sans-serif;padding:40px">'
    '<h2>VOLT</h2><p>%s</p><p style="color:#8b949e">%s</p></body></html>')


class SrvReject(Exception):
    """A request refused by the middleware: HTTP status + bilingual message."""

    def __init__(self, code, msg_l, detail=""):
        Exception.__init__(self, msg_l.get("en", "") if isinstance(msg_l, dict) else str(msg_l))
        self.code = code
        self.msg_l = msg_l if isinstance(msg_l, dict) else L(str(msg_l))
        self.detail = detail


class SrvRaw(object):
    """Return this from a route handler to send non-JSON bytes (e.g. a zip download)."""

    def __init__(self, body, ctype="application/octet-stream", headers=None, status=200):
        self.body = body if isinstance(body, bytes) else str(body).encode("utf-8")
        self.ctype = ctype
        self.headers = headers or {}
        self.status = status


class SrvRequest(object):
    def __init__(self, method, path, query, body, params, app, kind, headers):
        self.method = method
        self.path = path
        self.query = query
        self.body = body
        self.params = params or {}
        self.app = app
        self.kind = kind
        self.headers = headers


class SrvIdle(object):
    """Window-gone detector. Pure state machine fed once per watchdog tick: it never reads the clock, so time spent
    asleep (laptop lid closed) does not count. tick() returns a shutdown reason or None."""

    def __init__(self, tick_s=SRV_TICK_S, bye_grace=SRV_BYE_GRACE_S, sse_grace=SRV_SSE_GRACE_S,
                 poll_grace=SRV_POLL_GRACE_S, boot_timeout=SRV_BOOT_TIMEOUT_S):
        self.tick_s = tick_s
        self.bye_grace = bye_grace
        self.sse_grace = sse_grace
        self.poll_grace = poll_grace
        self.boot_timeout = boot_timeout
        self.idle = 0.0
        self.boot = 0.0
        self.had_ui = False
        self.mode = None            # "sse" once a stream was seen, "poll" for clients that only make requests

    def tick(self, streams, busy, contacted, bye):
        if streams > 0:
            self.had_ui = True
            self.mode = "sse"
            self.idle = 0.0
            return None
        if contacted:
            self.had_ui = True
            if self.mode is None:
                self.mode = "poll"
            self.idle = 0.0
            return None
        if busy:                    # never stop in the middle of a job; the countdown starts when it ends
            self.idle = 0.0
            return None
        if not self.had_ui:
            self.boot += self.tick_s
            if self.boot >= self.boot_timeout:
                return "no window connected in %ds" % int(self.boot_timeout)
            return None
        self.idle += self.tick_s
        grace = self.bye_grace if bye else (self.sse_grace if self.mode == "sse" else self.poll_grace)
        if self.idle >= grace:
            return "window closed" + (" (bye)" if bye else "")
        return None


class SrvApp(object):
    """State of one running server: sessions, keys, liveness counters, shutdown flag."""

    def __init__(self, limited=False, idle=None):
        self.secret = secrets.token_bytes(32)              # HMAC key for CSRF tokens
        self.launcher_token = secrets.token_urlsafe(32)    # lets the local launcher ask for window keys
        self.sessions = {}                                 # sid -> {"kind", "created"}
        self.sse_gen = {}                                  # kind -> generation of the newest SSE stream
        self.boot_keys = {}                                # key -> (kind, expires_monotonic)
        self.lock = threading.Lock()
        self.stopping = threading.Event()
        self.cleaned = threading.Event()
        self.limited = bool(limited)
        self.idle = idle or SrvIdle()
        self.streams = {"ui": 0, "gpu": 0}
        self.contacted = False
        self.bye_flag = False
        self.port = None
        self.origin = None
        self.allowed_hosts = set()
        self.httpd = None
        self.mutex = None
        self.shutdown_reason = None
        self.started = now_iso()
        self.started_ts = time.time()
        self.csp_mode = srv_csp_mode()
        self.serve_thread = None
        self.watchdog_thread = None
        self.cookie_name = SRV_COOKIE_PREFIX + "0"

    # -- binding
    def bind(self, port):
        self.port = port
        self.origin = "http://127.0.0.1:%d" % port
        self.allowed_hosts = {"127.0.0.1:%d" % port}
        self.cookie_name = SRV_COOKIE_PREFIX + str(port)

    # -- one-time window keys and sessions
    def new_window_key(self, kind="ui"):
        kind = kind if kind in ("ui", "gpu") else "ui"
        key = secrets.token_urlsafe(32)
        with self.lock:
            now = time.monotonic()
            self.boot_keys = {k: v for k, v in self.boot_keys.items() if v[1] > now}
            self.boot_keys[key] = (kind, now + SRV_BOOT_KEY_TTL)
        return key

    def window_url(self, kind="ui", query=None):
        url = "%s/auth?k=%s" % (self.origin, self.new_window_key(kind))
        if query:
            url += "&" + urllib.parse.urlencode(query)
        return url

    def redeem(self, key):
        if not key:
            return None
        with self.lock:
            hit = None
            for k in list(self.boot_keys):
                if _srv_hmac.compare_digest(k, key):
                    hit = self.boot_keys.pop(k)                # single use
            if not hit or hit[1] < time.monotonic():
                return None
            sid = secrets.token_urlsafe(32)
            self.sessions[sid] = {"kind": hit[0], "created": now_iso()}
            return sid, hit[0]

    def session(self, sid):
        if not sid:
            return None
        with self.lock:
            for k, v in self.sessions.items():
                if _srv_hmac.compare_digest(k, sid):
                    return k, v
        return None

    def csrf(self, sid=None):
        # One token per server run, not per session: a second VOLT window (or a re-auth) replaces the session cookie,
        # and a per-session token then made every POST of the first window fail with 403 (seen on his PC 2026-11-03).
        # Other sites still cannot read it (same-origin page only), so CSRF protection is unchanged.
        return _srv_hmac.new(self.secret, b"volt-csrf-v1", hashlib.sha256).hexdigest()

    # -- liveness
    def stream_opened(self, kind):
        with self.lock:
            self.streams[kind] = self.streams.get(kind, 0) + 1
            if kind == "ui":
                self.bye_flag = False
                self.contacted = True

    def stream_closed(self, kind):
        with self.lock:
            self.streams[kind] = max(0, self.streams.get(kind, 0) - 1)

    def contact(self, kind="ui"):
        # any VOLT window counts as alive: a GPU-test window shares the cookie and can replace the UI's session
        with self.lock:
            self.contacted = True
            self.bye_flag = False

    def bye(self):
        with self.lock:
            self.bye_flag = True

    def watchdog_once(self):
        with self.lock:
            streams = sum(self.streams.values())
            contacted, self.contacted = self.contacted, False
            bye = self.bye_flag
        try:
            busy = bool(jobs_busy())
        except Exception:
            busy = False
        return self.idle.tick(streams, busy, contacted, bye)

    def watchdog(self):
        while not self.stopping.wait(self.idle.tick_s):
            reason = self.watchdog_once()
            if reason:
                self.request_shutdown(reason)

    def request_shutdown(self, reason):
        if not self.stopping.is_set():
            self.shutdown_reason = reason
            log("server shutdown requested: %s" % reason)
            emit("shutdown", {"reason": reason})
            self.stopping.set()

    def snapshot(self):
        return {"app": APP_NAME, "version": APP_VERSION, "pid": os.getpid(), "port": self.port,
                "admin": launch_is_admin(), "limited": self.limited, "demo": DEMO, "dry": DRY_RUN,
                "seq": _EVENT_SEQ[0], "jobs": jobs_list()[-20:], "lang": settings_get("lang", "pt")}


# ---------------------------------------------------------------------------
# HTML injection (CSRF meta + CSP nonce)
# ---------------------------------------------------------------------------

def srv_csp_mode(html_text=None):
    """'nonce' (strict) unless the UI uses inline on*= handler attributes, which a nonce cannot cover; then
    'unsafe-inline' for scripts, so the UI keeps working (logged once)."""
    if html_text is None:
        html_text = (globals().get("UI_HTML") or "") + (globals().get("GPU_STRESS_HTML") or "")
    if _SRV_INLINE_HANDLER_RX.search(html_text or ""):
        log("UI uses inline event handler attributes: CSP script-src falls back to 'unsafe-inline'", level="warn")
        return "unsafe-inline"
    return "nonce"


def srv_csp_header(nonce, mode="nonce"):
    script = ("'nonce-%s'" % nonce) if mode == "nonce" else "'unsafe-inline'"
    return ("default-src 'none'; script-src %s; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "font-src 'self' data:; connect-src 'self'; worker-src 'self' blob:; media-src 'self' data: blob:; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'; object-src 'none'" % script)


def srv_inject(html_text, csrf_token, nonce, mode="nonce"):
    """Puts the CSRF token in <meta name="volt-csrf"> (fills the UI's empty one, else adds it after <head>) and the
    nonce on every <script> tag."""
    meta = '<meta name="volt-csrf" content="%s">' % csrf_token
    text = html_text or ""
    if _SRV_CSRF_META_RX.search(text):
        text = _SRV_CSRF_META_RX.sub(lambda _m: meta, text, count=1)
    else:
        m = _SRV_HEAD_RX.search(text)
        text = (text[:m.end()] + meta + text[m.end():]) if m else (meta + text)
    if mode == "nonce":
        text = _SRV_SCRIPT_TAG_RX.sub('<script nonce="%s"' % nonce, text)
    return text


def srv_html_headers(nonce, mode):
    h = dict(SRV_SEC_HEADERS_API)
    h.update({"Content-Security-Policy": srv_csp_header(nonce, mode), "Cross-Origin-Opener-Policy": "same-origin",
              "X-Frame-Options": "DENY"})
    return h


# ---------------------------------------------------------------------------
# The HTTP server
# ---------------------------------------------------------------------------

class SrvHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False     # HTTPServer sets 1; on Windows SO_REUSEADDR lets another socket steal the port
    daemon_threads = True
    request_queue_size = 16

    def __init__(self, app, port=0):
        self.app = app
        self._slots = threading.BoundedSemaphore(SRV_MAX_CONNECTIONS)
        ThreadingHTTPServer.__init__(self, ("127.0.0.1", int(port or 0)), SrvHandler)
        app.bind(self.server_address[1])

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):    # Windows only: nobody else can bind this port
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        _srv_socketserver.TCPServer.server_bind(self)  # skips HTTPServer's reverse DNS (socket.getfqdn)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]

    def verify_request(self, request, client_address):
        return client_address[0] == "127.0.0.1"

    def handle_error(self, request, client_address):  # the default prints to sys.stderr (None under pythonw)
        e = sys.exc_info()[1]
        if not isinstance(e, (ConnectionError, socket.timeout, OSError)):
            log("http handler error: %r" % (e,), level="error")

    def process_request(self, request, client_address):
        if not self._slots.acquire(blocking=False):    # cap threads: one per connection
            self.shutdown_request(request)
            return
        try:
            ThreadingHTTPServer.process_request(self, request, client_address)
        except Exception:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            ThreadingHTTPServer.process_request_thread(self, request, client_address)
        finally:
            self._slots.release()


class SrvHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "VOLT"
    sys_version = ""
    timeout = 30

    # ---- plumbing
    def setup(self):
        BaseHTTPRequestHandler.setup(self)
        try:
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass

    def log_message(self, fmt, *args):
        log("http " + (fmt % args), level="debug")

    def log_request(self, code="-", size="-"):
        try:
            if int(code) >= 400:
                self.log_message('"%s" %s', self.requestline, code)
        except (TypeError, ValueError):
            pass

    def _send(self, code, body, ctype, headers=None, extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or SRV_SEC_HEADERS_API).items():
            self.send_header(k, v)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, code, obj, extra=None):
        self._send(code, json.dumps(obj, ensure_ascii=False, default=str), "application/json; charset=utf-8",
                   extra=extra)

    def _html(self, code, text, sid=None):
        app = self.server.app
        nonce = secrets.token_urlsafe(16)
        if sid is not None:
            text = srv_inject(text, app.csrf(sid), nonce, app.csp_mode)
        self._send(code, text, "text/html; charset=utf-8", headers=srv_html_headers(nonce, app.csp_mode))

    def _cookie(self):
        name = self.server.app.cookie_name
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
        return None

    # ---- the middleware
    def _guard(self, need_session=True, need_csrf=False):
        app = self.server.app
        host = self.headers.get("Host", "")
        if host not in app.allowed_hosts:                                    # DNS rebinding
            raise SrvReject(421, L("Bad Host header.", "Cabeçalho Host inválido."), host[:80])
        site = self.headers.get("Sec-Fetch-Site")
        if site is not None and site not in ("same-origin", "none"):        # other sites and other localhost ports
            raise SrvReject(403, L("Cross-site request refused.", "Pedido de outro site recusado."), site)
        origin = self.headers.get("Origin")
        if origin is not None and origin != app.origin:                     # also rejects "null"
            raise SrvReject(403, L("Request from another origin refused.", "Pedido de outra origem recusado."),
                            origin[:80])
        if self.command == "POST":
            if self.headers.get("Transfer-Encoding"):
                raise SrvReject(501, L("Chunked bodies are not supported.", "Corpo em partes não suportado."))
            cl = self.headers.get("Content-Length")
            if cl is None or not cl.strip().isdigit():
                raise SrvReject(411, L("Content-Length required.", "Content-Length obrigatório."))
            if int(cl) > SRV_MAX_BODY:
                raise SrvReject(413, L("Request body too large.", "Corpo do pedido grande demais."))
        if not need_session:
            return None
        sess = app.session(self._cookie())
        if not sess:
            raise SrvReject(401, L("Session missing or expired. Open VOLT again.",
                                   "Sessão ausente ou expirada. Abra o VOLT de novo."))
        if need_csrf:
            tok = self.headers.get("X-Volt-CSRF") or ""
            if not _srv_hmac.compare_digest(tok, app.csrf(sess[0])):
                raise SrvReject(403, L("Missing or wrong CSRF token.", "Token CSRF ausente ou errado."))
        return sess

    def _body_json(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(n) if n else b""
        if not raw:
            return {}
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype not in ("application/json", "text/plain"):
            raise SrvReject(415, L("JSON body expected.", "Esperava um corpo JSON."), ctype)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise SrvReject(400, L("Invalid JSON.", "JSON inválido."))
        if not isinstance(obj, dict):
            raise SrvReject(400, L("A JSON object was expected.", "Esperava um objeto JSON."))
        return obj

    def _fail(self, rej, html_page=False):
        # Any rejection may leave a POST body unread: never reuse the connection (a leftover "{}" corrupted the next
        # request line into "{}GET" on his PC, 2026-11-03).
        self.close_connection = True
        try:
            log("http reject %s %s %s: %s %s" % (rej.code, self.command, getattr(self, "path", "")[:60],
                                                 rej.msg_l.get("en", ""), str(rej.detail)[:80]), level="warn")
        except Exception:
            pass
        extra = {"Connection": "close"} if self.close_connection else None
        if html_page:
            nonce = secrets.token_urlsafe(16)
            body = _SRV_EXPIRED_PAGE % (html.escape(rej.msg_l.get("pt", "")), html.escape(rej.msg_l.get("en", "")))
            self._send(rej.code, body, "text/html; charset=utf-8", headers=srv_html_headers(nonce, "nonce"),
                       extra=extra)
            return
        self._json(rej.code, {"error": rej.msg_l, "detail": rej.detail}, extra=extra)

    # ---- methods
    def do_OPTIONS(self):                         # CORS preflights fail closed: never any Access-Control-* header
        self.close_connection = True
        self._json(405, {"error": L("CORS is not supported.", "CORS não é suportado.")},
                   extra={"Allow": "GET, POST", "Connection": "close"})

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        try:
            self._route_get(u)
        except SrvReject as r:
            self._fail(r, html_page=u.path in ("/", "/index.html", "/auth", "/manual", "/stress/gpu"))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
            self.close_connection = True

    def do_POST(self):
        try:
            self._route_post(urllib.parse.urlsplit(self.path))
        except SrvReject as r:
            self._fail(r)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout):
            self.close_connection = True

    def _query(self, u):
        return {k: v[0] for k, v in urllib.parse.parse_qs(u.query, keep_blank_values=True).items()}

    def _route_get(self, u):
        app = self.server.app
        path = u.path
        if path == "/auth":
            self._guard(need_session=False)
            q = self._query(u)
            got = app.redeem(q.pop("k", "") or q.pop("t", ""))
            if not got:
                raise SrvReject(403, L("This window link was already used or has expired. Start VOLT again.",
                                       "Este link de janela já foi usado ou expirou. Abra o VOLT de novo."))
            sid, kind = got
            nxt = q.pop("next", "")
            q.pop("k", None)
            q.pop("t", None)
            if srv_safe_next(nxt):
                dest = nxt
            else:
                dest = "/stress/gpu" if kind == "gpu" else "/"
                if q:
                    dest += "?" + urllib.parse.urlencode(q)
            app.contact(kind)
            self._send(303, b"", "text/plain; charset=utf-8", extra={
                "Location": dest,
                "Set-Cookie": "%s=%s; HttpOnly; SameSite=Strict; Path=/" % (app.cookie_name, sid)})
            return
        if path in ("/favicon.ico", "/favicon.svg"):
            self._guard(need_session=False)
            self._send(200, _SRV_FAVICON, "image/svg+xml", headers=SRV_SEC_HEADERS_API)
            return
        if path == "/api/ping":
            self._guard(need_session=False)
            self._json(200, {"app": APP_NAME, "version": APP_VERSION, "pid": os.getpid(), "port": app.port,
                             "limited": app.limited})
            return
        sid, info = self._guard()
        kind = info.get("kind", "ui")
        if path in ("/", "/index.html"):
            app.contact(kind)
            self._html(200, globals().get("UI_HTML") or "<!doctype html><title>VOLT</title>", sid)
            return
        if path == "/stress/gpu":
            self._html(200, globals().get("GPU_STRESS_HTML") or "<!doctype html><title>GPU</title>", sid)
            return
        if path == "/manual":
            self._html(200, globals().get("MANUAL_HTML") or "<!doctype html><title>Manual</title>", sid)
            return
        query = self._query(u)
        if path == "/api/events":
            if query.get("poll"):
                self._poll(kind, query)
            else:
                self._sse(kind, query)
            return
        app.contact(kind)
        self._dispatch("GET", path, query, {}, kind)

    def _route_post(self, u):
        app = self.server.app
        path = u.path
        if path == "/api/window_key":            # local launcher only: secret from session.json, no browser headers
            self._guard(need_session=False)
            if self.headers.get("Origin") is not None or self.headers.get("Sec-Fetch-Site") is not None:
                raise SrvReject(403, L("Not allowed from a browser.", "Não permitido a partir de um navegador."))
            tok = self.headers.get("X-Volt-Launcher") or ""
            if not _srv_hmac.compare_digest(tok, app.launcher_token):
                raise SrvReject(403, L("Wrong launcher token.", "Token do lançador errado."))
            body = self._body_json()
            kind = body.get("kind") if body.get("kind") in ("ui", "gpu") else "ui"
            url = srv_window_url_for(app, body.get("path") or kind, body.get("query"))
            if not url:
                raise SrvReject(400, L("Unknown page.", "Página desconhecida."))
            self._json(200, {"url": url, "key": url.split("k=", 1)[1].split("&", 1)[0]})
            return
        if path == "/api/bye":                    # navigator.sendBeacon on pagehide: cannot carry custom headers
            sess = self._guard(need_session=True, need_csrf=False)
            n = int(self.headers.get("Content-Length", "0") or 0)
            if n:
                self.rfile.read(n)                # content is irrelevant (Blob, text or JSON): drain it
            if sess[1].get("kind") == "ui":
                app.bye()
            self._json(200, {"ok": True})
            return
        sid, info = self._guard(need_session=True, need_csrf=True)
        kind = info.get("kind", "ui")
        body = self._body_json()
        app.contact(kind)
        if app.limited and any(path.startswith(p) for p in SRV_ADMIN_PREFIXES):
            raise SrvReject(403, L("This needs Administrator rights. Use 'Restart as administrator'.",
                                   "Isso precisa de administrador. Use 'Reiniciar como administrador'."),
                            "limited_mode")
        self._dispatch("POST", path, self._query(u), body, kind)

    def _dispatch(self, method, path, query, body, kind):
        fn, params = route_match(method, path)
        if fn is None:
            other = route_match("POST" if method == "GET" else "GET", path)[0]
            if other is not None:
                raise SrvReject(405, L("Method not allowed.", "Método não permitido."), method)
            raise SrvReject(404, L("Not found.", "Não encontrado."), path)
        req = SrvRequest(method, path, query, body, params, self.server.app, kind, self.headers)
        try:
            res = fn(req)
        except SrvReject:
            raise
        except ApiError as e:
            self._json(e.status, {"error": e.message_l, "detail": e.detail})
            return
        except Exception as e:
            log_exc("route %s %s" % (method, path))
            self._json(500, {"error": L("Internal error: %s" % e, "Erro interno: %s" % e),
                             "detail": traceback.format_exc(limit=3).strip().splitlines()[-1][:300]})
            return
        if isinstance(res, SrvRaw):
            self._send(res.status, res.body, res.ctype, extra=res.headers)
            return
        status = 200
        if isinstance(res, tuple) and len(res) == 2 and isinstance(res[0], int):
            status, res = res
        if res is None:
            res = {"ok": True}
        self._json(status, res)

    # ---- live events
    def _poll(self, kind, query):
        """Long-poll fallback: same envelopes as the SSE stream, as a JSON list."""
        app = self.server.app
        since = safe_int(query.get("since"), 0) or 0
        wait = clamp(safe_float(query.get("timeout"), 8.0) or 0.0, 0.0, 10.0)
        app.stream_opened(kind)
        try:
            evs = srv_coalesce(events_since(since, timeout=wait))
        finally:
            app.stream_closed(kind)
            app.contact(kind)
        gap = bool(evs) and since > 0 and evs[0]["seq"] > since + 1
        self._json(200, {"events": evs, "seq": _EVENT_SEQ[0], "resync": gap})

    def _sse(self, kind, query):
        app = self.server.app
        last = _EVENT_SEQ[0]
        resume = self.headers.get("Last-Event-ID") or query.get("since")
        if resume is not None and str(resume).strip().isdigit():
            r = int(str(resume).strip())
            if 0 < r <= last:
                last = r
        app.stream_opened(kind)
        with app.lock:                                   # newest stream per window kind wins; older ones end
            gen = app.sse_gen.get(kind, 0) + 1
            app.sse_gen[kind] = gen
        started = time.monotonic()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            for k, v in SRV_SEC_HEADERS_API.items():
                self.send_header(k, v)
            self.send_header("Connection", "close")            # no Content-Length: the stream ends on close
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.close_connection = True
            snap = {"seq": _EVENT_SEQ[0], "kind": "snapshot", "data": app.snapshot(), "t": time.time()}
            self.wfile.write(b"retry: 1500\n\n" + srv_frame(snap))
            last_write = time.monotonic()
            while not app.stopping.is_set():
                evs = events_since(last, timeout=1.0)
                if evs:
                    if evs[0]["seq"] > last + 1:
                        self.wfile.write(srv_frame({"seq": evs[0]["seq"] - 1, "kind": "resync", "data": {},
                                                    "t": time.time()}))
                    out = b"".join(srv_frame(e) for e in srv_coalesce(evs))
                    last = evs[-1]["seq"]
                    self.wfile.write(out)
                    last_write = time.monotonic()
                    time.sleep(0.1)                               # natural rate limit: batches at most 10/s
                elif time.monotonic() - last_write >= 15.0:
                    self.wfile.write(b": keepalive\n\n")         # a dead peer surfaces as a write error
                    last_write = time.monotonic()
                if srv_peer_closed(self.connection):              # window closed: noticed within about 1 s
                    break
                if app.sse_gen.get(kind) != gen or time.monotonic() - started > SRV_SSE_MAX_LIFE_S:
                    break                                          # replaced by a newer stream, or recycled
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, socket.timeout, OSError):
            pass
        finally:
            app.stream_closed(kind)


def srv_frame(env):
    data = json.dumps(env, ensure_ascii=False, default=str).replace("\n", "\\n")
    return ("id: %d\ndata: %s\n\n" % (int(env.get("seq") or 0), data)).encode("utf-8")


def srv_coalesce(evs):
    """Within one batch keep only the newest 'job' event per job id (it carries the latest state)."""
    last_idx = {}
    for i, e in enumerate(evs):
        if e.get("kind") == "job" and isinstance(e.get("data"), dict):
            last_idx[e["data"].get("id")] = i
    out = []
    for i, e in enumerate(evs):
        if e.get("kind") == "job" and isinstance(e.get("data"), dict) and last_idx.get(e["data"].get("id")) != i:
            continue
        out.append(e)
    return out


def srv_peer_closed(sock):
    try:
        r, _, _ = _srv_select.select([sock], [], [], 0)
        if not r:
            return False
        return sock.recv(1, socket.MSG_PEEK) == b""
    except (OSError, ValueError):
        return True


def srv_clean_query(q):
    """Extra query parameters for a window URL: short [a-z_] keys and short string values only."""
    out = {}
    if isinstance(q, dict):
        for k, v in list(q.items())[:8]:
            if isinstance(k, str) and re.match(r"^[a-z_]{1,24}$", k) and isinstance(v, (str, int, float)):
                out[k] = str(v)[:120]
    return out


# ---------------------------------------------------------------------------
# Lifecycle
# ---------------------------------------------------------------------------

def srv_current():
    return SRV_APP[0]


def srv_safe_next(p):
    """A post-login destination must be one of our own pages (no scheme, no host, no //, no backslash)."""
    if not isinstance(p, str) or not p.startswith("/") or p.startswith("//") or "\\" in p or len(p) > 400:
        return False
    u = urllib.parse.urlsplit(p)
    return not u.scheme and not u.netloc and u.path in _SRV_PAGES


def srv_window_url_for(app, kind_or_path="ui", query=None):
    q = srv_clean_query(query)
    if isinstance(kind_or_path, str) and kind_or_path.startswith("/"):
        if not srv_safe_next(kind_or_path):
            return None
        kind = "gpu" if urllib.parse.urlsplit(kind_or_path).path == "/stress/gpu" else "ui"
        q["next"] = kind_or_path
        return app.window_url(kind, q)
    return app.window_url(kind_or_path if kind_or_path in ("ui", "gpu") else "ui", q)


def srv_window_url(kind_or_path="ui", query=None):
    """A fresh one-time window URL of the running server. Accepts a window kind ("ui", "gpu") or one of our page
    paths with its query, e.g. srv_window_url("/stress/gpu?run=ab12&s=300") (used by 50_stress)."""
    app = SRV_APP[0]
    if app is None or not app.port:
        return None
    return srv_window_url_for(app, kind_or_path, query)


def srv_on_shutdown(fn):
    """Register a no-argument callable run at shutdown (newest first). Use it for temporary changes."""
    if callable(fn) and fn not in SRV_SHUTDOWN_HOOKS:
        SRV_SHUTDOWN_HOOKS.append(fn)
    return fn


def srv_compute_limited(flag=False):
    return bool(flag) or (IS_WIN and not DRY_RUN and not launch_is_admin())


def srv_start(port=0, limited=False, watchdog=True, idle=None):
    """Bind, start serving in a daemon thread and (optionally) the watchdog. Returns the SrvApp."""
    app = SrvApp(limited=limited, idle=idle)
    httpd = SrvHTTPServer(app, port)
    app.httpd = httpd
    t = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.25}, name="volt-http", daemon=True)
    t.start()
    app.serve_thread = t
    if watchdog:
        w = threading.Thread(target=app.watchdog, name="volt-watchdog", daemon=True)
        w.start()
        app.watchdog_thread = w
    SRV_APP[0] = app
    log("server listening on %s (limited=%s, csp=%s)" % (app.origin, app.limited, app.csp_mode))
    return app


def srv_write_session(app):
    data = {"app": APP_NAME, "version": APP_VERSION, "pid": os.getpid(), "port": app.port,
            "token": app.launcher_token, "started": app.started, "started_ts": app.started_ts,
            "admin": launch_is_admin(), "limited": app.limited, "demo": DEMO, "dry": DRY_RUN,
            "data_dir": DATA_DIR, "python": sys.executable}
    write_json(SESSION_FILE, data)
    return data


def srv_run_hooks(names, label):
    for name in names:
        fn = globals().get(name)
        if callable(fn):
            try:
                fn()
                log("%s: %s done" % (label, name))
            except Exception:
                log_exc("%s: %s" % (label, name))


def srv_recover_temp():
    """Backend start: undo temporary changes a crashed session may have left behind."""
    if DRY_RUN or launch_is_admin():
        srv_run_hooks(SRV_STARTUP_NAMES, "startup recovery")


def srv_cleanup(app, reason=None):
    """Idempotent shutdown: cancel jobs, revert temporary changes, stop the server, drop session.json + mutex."""
    if app is None or app.cleaned.is_set():
        return
    try:
        app.request_shutdown(reason or app.shutdown_reason or "cleanup")
        busy = []
        try:
            busy = jobs_busy()
            for jid in busy:
                job_cancel(jid)
        except Exception:
            log_exc("cancel jobs")
        deadline = SRV_JOB_STOP_WAIT_S
        while busy and deadline > 0:
            time.sleep(0.25)
            deadline -= 0.25
            try:
                busy = [j for j in jobs_busy() if (job_get(j) or {}).get("status") == "running"]
            except Exception:
                busy = []
        for fn in reversed(list(SRV_SHUTDOWN_HOOKS)):
            try:
                fn()
            except Exception:
                log_exc("shutdown hook")
        srv_run_hooks(SRV_SHUTDOWN_NAMES, "shutdown")
        time.sleep(0.2)                                   # let SSE threads flush the shutdown event
        if app.httpd is not None:
            try:
                app.httpd.shutdown()
                app.httpd.server_close()
            except Exception:
                log_exc("server stop")
        try:
            cur = read_json(SESSION_FILE, {}) or {}
            if cur.get("pid") == os.getpid() and cur.get("port") == app.port:
                os.remove(SESSION_FILE)
        except OSError:
            pass
        if app.mutex:
            launch_mutex_release(app.mutex)
            app.mutex = None
        log("server stopped: %s" % (app.shutdown_reason,))
    finally:
        app.cleaned.set()


def srv_serve_main(limited=False, open_window=False):
    """`--serve`: the backend process. Blocks until the window is gone (or Ctrl+C / console close)."""
    limited = srv_compute_limited(limited or LAUNCH_ARGS.limited)
    mutex, already = launch_mutex_acquire()
    if already and LAUNCH_ARGS.handoff:
        for _ in range(60):                                 # the old (limited) backend is letting go
            time.sleep(0.25)
            mutex, already = launch_mutex_acquire()
            if not already:
                break
    if already or (not IS_WIN and launch_existing_session()):
        log("another VOLT backend is already running for this data folder")
        if open_window:
            sess = launch_existing_session()
            if sess:
                launch_open_for_session(sess)
        return 0
    if LAUNCH_ARGS.launcher_user and LAUNCH_ARGS.launcher_user != launch_user_hash():
        log("elevated as a DIFFERENT Windows account than the one that started VOLT", level="warn")
    srv_recover_temp()
    try:
        app = srv_start(port=ARGS.port, limited=limited, watchdog=True)
    except OSError as e:
        log("could not start the server: %s" % e, level="error")
        if mutex:
            launch_mutex_release(mutex)
        print(L("VOLT could not start its local server: %s" % e,
                "O VOLT não conseguiu iniciar o servidor local: %s" % e)[settings_get("lang", "pt")])
        return 1
    app.mutex = mutex
    srv_write_session(app)
    launch_install_stop_handlers(app)
    lang = settings_get("lang", "pt")
    if open_window:
        res = launch_open_window(app.window_url("ui"), "ui")
        if not res.get("ok"):
            print(L("Open this address in Edge or Chrome within 2 minutes:",
                    "Abra este endereço no Edge ou Chrome em até 2 minutos:")[lang])
            print("  " + app.window_url("ui"))
    elif ARGS.no_browser and not ARGS.serve:
        print("  " + app.window_url("ui"))
    try:
        while not app.stopping.wait(0.5):
            pass
    except KeyboardInterrupt:
        app.request_shutdown("Ctrl+C")
    srv_cleanup(app)
    return 0


# ---------------------------------------------------------------------------
# Routes owned by 80 (section 6): state, heartbeat, quit, jobs, log, settings, open, elevate
# ---------------------------------------------------------------------------

_SRV_CACHE = {}
_SRV_CACHE_LOCK = threading.Lock()


def _srv_cached(key, ttl, fn):
    now = time.monotonic()
    with _SRV_CACHE_LOCK:
        hit = _SRV_CACHE.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _SRV_CACHE_LOCK:
        _SRV_CACHE[key] = (now, val)
    return val


def _srv_call(name, *args, **kwargs):
    fn = globals().get(name)
    if not callable(fn):
        return None
    return fn(*args, **kwargs)


def srv_hw_summary():
    hw = read_json(os.path.join(DATA_DIR, "hardware.json"), None)
    if not hw and callable(globals().get("hw_detect")):
        if DEMO or not IS_WIN:
            hw = _srv_call("hw_detect")
        else:
            with _SRV_CACHE_LOCK:
                started = _SRV_CACHE.get("hw_thread")
                if not started:
                    _SRV_CACHE["hw_thread"] = True

            def work():
                try:
                    h = _srv_call("hw_detect")
                    emit("state", {"hw": srv_trim_hw(h)})
                except Exception:
                    log_exc("hw_detect (state)")
            if not started:
                threading.Thread(target=work, name="volt-hw", daemon=True).start()
            return None
    return srv_trim_hw(hw)


def srv_trim_hw(hw):
    """The Hardware dict (section 5) for the UI, minus internal bookkeeping fields."""
    if not isinstance(hw, dict):
        return None
    return {k: v for k, v in hw.items() if k not in ("sources", "fingerprint", "schema", "took_ms")}


def srv_power_summary():
    """power_source() + active plan name + power mode overlay, the way the UI header and 'Este PC' card show it."""
    out = dict(_srv_call("power_source") or {})
    try:
        ov = _srv_call("power_overlay_get") or {}
        out["overlay"] = ov.get("ac_key") or ov.get("key") if out.get("on_ac", True) else ov.get("dc_key") or ov.get("key")
    except Exception:
        log_exc("state power overlay")
    try:
        for s in _srv_call("power_schemes") or []:
            if isinstance(s, dict) and s.get("active"):
                out["plan"] = s.get("guid")
                out["plan_name"] = s.get("name")
                break
    except Exception:
        log_exc("state power schemes")
    return out


def srv_scan_summary():
    scan = _srv_call("scan_latest")
    if not isinstance(scan, dict) or not scan:
        return None
    score = scan.get("score") or {}
    checks = scan.get("checks") or []
    counts = collections.Counter(c.get("status") for c in checks if isinstance(c, dict))
    return {"when": scan.get("when"), "score": score.get("total") if isinstance(score, dict) else score,
            "by_cat": score.get("by_cat") if isinstance(score, dict) else None, "fail": counts.get("fail", 0),
            "warn": counts.get("warn", 0), "pass": counts.get("pass", 0), "checks": len(checks),
            "verdict": scan.get("verdict"), "demo": scan.get("demo"), "took_s": scan.get("took_s")}


def srv_journal_info():
    fn = globals().get("journal_counts")
    if callable(fn):
        return fn(), None
    entries = _srv_call("journal_list")
    if not isinstance(entries, list):
        return None, None
    counts = collections.Counter(e.get("status") for e in entries if isinstance(e, dict))
    counts = dict(counts)
    counts["total"] = len(entries)
    pending = None
    fn = globals().get("journal_reboot_pending")
    if callable(fn):
        pending = fn()
    else:
        up = _srv_call("uptime_days")
        if isinstance(up, (int, float)):
            boot = datetime.now() - timedelta(days=float(up))
            n = 0
            for e in entries:
                if isinstance(e, dict) and e.get("status") == "applied" and e.get("reboot"):
                    try:
                        if datetime.strptime(str(e.get("when"))[:19], "%Y-%m-%dT%H:%M:%S") > boot:
                            n += 1
                    except ValueError:
                        pass
            pending = n
    return counts, pending


def srv_tools_summary():
    tools = _srv_call("tools_status")
    if not isinstance(tools, list):
        return None
    found = [t.get("id") for t in tools if isinstance(t, dict) and t.get("found")]
    missing = [t.get("id") for t in tools if isinstance(t, dict) and not t.get("found")]
    return {"found": len(found), "total": len(tools), "missing": missing}


@route("GET", "/api/state")
def srv_api_state(req):
    app = req.app
    errors = {}

    def part(name, fn):
        try:
            return fn()
        except Exception as e:
            errors[name] = str(e)[:200]
            log_exc("state part %s" % name)
            return None
    journal = part("journal", srv_journal_info) or (None, None)
    st = {
        "app": APP_NAME, "version": APP_VERSION, "pid": os.getpid(), "port": app.port,
        "admin": launch_is_admin(), "limited": app.limited, "demo": DEMO, "dry": DRY_RUN,
        "can_elevate": bool(IS_WIN and not DRY_RUN and not launch_is_admin()),
        "lang": settings_get("lang", "pt"), "profile": settings_get("profile"),
        "first_run_done": settings_get("first_run_done", False),
        "started": app.started, "uptime_s": int(time.time() - app.started_ts), "seq": _EVENT_SEQ[0],
        "python": {"exe": anonymize_path(sys.executable), "version": platform.python_version(),
                   "isolated": bool(sys.flags.isolated), "psutil": HAVE_PSUTIL, "numpy": HAVE_NUMPY},
        "launcher": LAUNCH_ARGS.launcher or None,
        "other_account": bool(LAUNCH_ARGS.launcher_user and LAUNCH_ARGS.launcher_user != launch_user_hash()),
        "hw": part("hw", srv_hw_summary),
        "last_scan_summary": part("scan", srv_scan_summary),
        "jobs_running": [j for j in jobs_list() if j.get("status") in ("queued", "running")],
        "journal_counts": journal[0],
        "reboot_pending_by_volt": journal[1],
        "tools_summary": part("tools", lambda: _srv_cached("tools", 30.0, srv_tools_summary)),
        "power": part("power", lambda: _srv_cached("power", 5.0, srv_power_summary)),
        "csp": app.csp_mode,
    }
    if errors:
        st["errors"] = errors
    return st


@route("POST", "/api/heartbeat")
def srv_api_heartbeat(req):
    return {"ok": True, "t": now_iso(), "seq": _EVENT_SEQ[0], "jobs_running": len(jobs_busy())}


@route("POST", "/api/quit")
def srv_api_quit(req):
    threading.Timer(0.3, req.app.request_shutdown, args=("quit from the interface",)).start()
    return {"ok": True}


@route("GET", "/api/jobs")
def srv_api_jobs(req):
    jobs = jobs_list()
    if "since" in req.query:
        since = safe_int(req.query.get("since"), 0) or 0
        return {"jobs": jobs, "events": srv_coalesce(events_since(since, 0.0)), "seq": _EVENT_SEQ[0]}
    return jobs


@route("GET", "/api/jobs/<id>")
def srv_api_job(req):
    j = job_get(req.params.get("id"))
    if not j:
        raise ApiError(404, L("No such task.", "Tarefa não encontrada."), req.params.get("id"))
    return j


@route("POST", "/api/jobs/<id>/cancel")
def srv_api_job_cancel(req):
    jid = req.params.get("id")
    if not job_get(jid):
        raise ApiError(404, L("No such task.", "Tarefa não encontrada."), jid)
    return {"ok": True, "job": job_cancel(jid)}


@route("GET", "/api/log")
def srv_api_log(req):
    n = int(clamp(safe_int(req.query.get("tail"), 200) or 200, 1, 3000))
    level = req.query.get("level")
    with _LOG_LOCK:
        recs = list(LOG_RING)
    if level in ("warn", "error"):
        recs = [r for r in recs if r.get("level") in (("warn", "error") if level == "warn" else ("error",))]
    return {"lines": recs[-n:], "file": anonymize_path(LOG_FILE), "total": len(recs)}


_SRV_SETTING_KEY_RX = re.compile(r"^[a-z][a-z0-9_]{0,40}$")


@route("GET", "/api/settings")
def srv_api_settings_get(req):
    return settings_all()


@route("POST", "/api/settings")
def srv_api_settings_set(req):
    body = req.body or {}
    updates = body.get("set") if isinstance(body.get("set"), dict) else body
    if "key" in body and "value" in body and len(body) == 2:
        updates = {body["key"]: body["value"]}
    if not updates:
        raise ApiError(400, L("Nothing to change.", "Nada para mudar."))
    for k, v in updates.items():
        if not isinstance(k, str) or not _SRV_SETTING_KEY_RX.match(k):
            raise ApiError(400, L("Invalid setting name.", "Nome de configuração inválido."), str(k)[:60])
        if len(json.dumps(v, default=str)) > 4096:
            raise ApiError(400, L("Setting value too large.", "Valor de configuração grande demais."), k)
        if k == "lang" and v not in ("pt", "en"):
            raise ApiError(400, L("Language must be pt or en.", "O idioma deve ser pt ou en."), str(v)[:20])
    for k, v in updates.items():
        settings_set(k, v)
    out = settings_all()
    emit("settings", out)
    return out


def srv_open_targets():
    return {"data": DATA_DIR, "reports": PATHS["reports"], "tools": TOOLS_DIR}


@route("POST", "/api/open")
def srv_api_open(req):
    what = (req.body or {}).get("what")
    targets = srv_open_targets()
    if what not in targets:
        raise ApiError(400, L("Only the data, reports or tools folders can be opened.",
                              "Só dá para abrir as pastas data, reports ou tools."), str(what)[:80])
    folder = targets[what]
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        pass
    if not IS_WIN:
        return {"ok": True, "simulated": True, "path": anonymize_path(folder)}
    explorer = sys_exe("explorer")  # absolute path from GetSystemDirectoryW, not the SystemRoot env var
    res = launch_spawn_unelevated([explorer, os.path.normpath(folder)])
    if not res.get("ok"):
        raise ApiError(500, L("Could not open the folder.", "Não consegui abrir a pasta."), res.get("error", ""))
    return {"ok": True, "path": anonymize_path(folder), "method": res.get("method")}


@route("POST", "/api/elevate")
def srv_api_elevate(req):
    app = req.app
    if launch_is_admin() and not app.limited:
        return {"ok": True, "already": True}
    if not IS_WIN or DRY_RUN:
        return {"ok": False, "simulated": True,
                "message": L("Demo/simulation: nothing to elevate.", "Demo/simulação: não há o que elevar.")}
    return srv_handoff_elevated(app)


def srv_handoff_elevated(app):
    """Limited backend -> start an elevated backend (one UAC prompt), open its window, then step down."""
    t0 = time.time()
    if app.mutex:
        launch_mutex_release(app.mutex)
        app.mutex = None
    res = launch_elevate(["--serve", "--handoff", str(os.getpid())] + launch_passthrough_args(serve=True), show=0)
    if not res.get("ok"):
        app.mutex = launch_mutex_acquire()[0]
        if res.get("declined"):
            raise ApiError(409, L("Administrator permission was not granted (UAC: No).",
                                  "A permissão de administrador não foi concedida (UAC: Não)."))
        raise ApiError(500, L("Could not restart as administrator.", "Não consegui reiniciar como administrador."),
                       str(res.get("code")))

    def follow():
        sess = launch_wait_session(t0, timeout=60, proc=res.get("process"), exclude_pid=os.getpid())
        if sess:
            opened = launch_open_for_session(sess)
            emit("elevated", {"ok": True, "window": bool(opened.get("ok"))})
            time.sleep(1.5)
            app.request_shutdown("handed over to the elevated backend")
        else:
            emit("elevated", {"ok": False, "error": L("The administrator copy did not start.",
                                                      "A cópia como administrador não iniciou.")})
            app.mutex = launch_mutex_acquire()[0]
        launch_close_handle(res.get("process"))
    threading.Thread(target=follow, name="volt-handoff", daemon=True).start()
    return {"ok": True, "started": True}


