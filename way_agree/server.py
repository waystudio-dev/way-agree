"""Hardened local 127.0.0.1 HTTP server with SSE, token auth, Host/Origin checks, and error surfacing."""

from __future__ import annotations

import errno
import json
import os
import secrets
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from . import adapters, board, runner

WEB_DIR = Path(__file__).parent / "web"

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/tokens.css": ("tokens.css", "text/css; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/way-mark.svg": ("way-mark.svg", "image/svg+xml; charset=utf-8"),
    "/way-wordmark.svg": ("way-wordmark.svg", "image/svg+xml; charset=utf-8"),
}


def _has_active_live_seats(state: Dict[str, Any]) -> bool:
    live = state.get("live") or {}
    return any(board.is_live_thinking_active(v) for v in live.values())


def build_snapshot(
    board_dir: Path,
    *,
    read_only: bool = False,
    last_error: str = "",
    round_running: bool = False,
) -> Dict[str, Any]:
    state = board.load_state(board_dir)
    consensus = board.evaluate_consensus(state)
    rounds_map = state.get("rounds", {})
    rounds_parsed: List[Dict[str, Any]] = []
    for rk in sorted(rounds_map.keys(), key=int):
        ro = rounds_map[rk]
        rounds_parsed.append(
            {
                "round": int(rk),
                "mode": ro.get("mode", "review"),
                "started_at": ro.get("started_at"),
                "delta": ro.get("delta", ""),
                "expected_seats": ro.get("expected_seats", []),
                "entries": list((ro.get("entries") or {}).values()),
            }
        )

    return {
        "title": state.get("title", "Untitled Review"),
        "brief": state.get("brief", ""),
        "git_sha": state.get("git_sha", ""),
        "status": state.get("status", "OPEN"),
        "resolution_version": state.get("resolution_version", 1),
        "code_access": bool(state.get("code_access", False)),
        "context_blocks": [
            {
                "kind": b.get("kind"),
                "label": b.get("label"),
                "sha256": b.get("sha256"),
                "truncated": bool(b.get("truncated")),
            }
            for b in (state.get("context_blocks") or [])
        ],
        "locked_at": state.get("locked_at"),
        "finalized_at": state.get("finalized_at"),
        "created_at": state.get("created_at"),
        "updated_at": state.get("updated_at"),
        "board_path": str(board.board_path(board_dir)),
        "resolution_available": board.resolution_path(board_dir).exists(),
        "read_only_server": read_only,
        "round_running": bool(round_running or _has_active_live_seats(state)),
        "last_error": last_error,
        "seats": state.get("seats", []),
        "notes": state.get("notes", []),
        "live": state.get("live", {}),
        "metrics": state.get("metrics", {}),
        "decision_card": None if board.decision_card_is_stale(state) else state.get("decision_card"),
        "rounds": rounds_parsed,
        "consensus": consensus,
        "detected_adapters": adapters.detect_adapters(),
    }


def _state_signature(board_dir: Path) -> tuple[int, int]:
    sp = board.state_path(board_dir)
    try:
        st = sp.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return (0, 0)


class WayAgreeServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        board_dir: Path,
        *,
        auth_token: Optional[str] = None,
        read_only: bool = False,
    ):
        self.board_dir = board_dir.expanduser().resolve()
        self.auth_token = auth_token or secrets.token_urlsafe(24)
        self.read_only = read_only
        self.round_lock = threading.Lock()
        self.round_running = False
        self.last_error = ""
        super().__init__(server_address, WayAgreeHandler)

    def allowed_hosts(self) -> set[str]:
        port = self.server_address[1]
        return {f"127.0.0.1:{port}", f"localhost:{port}"}

    def allowed_origins(self) -> set[str]:
        port = self.server_address[1]
        return {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}


class WayAgreeHandler(BaseHTTPRequestHandler):
    server: WayAgreeServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _check_host(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        return host in self.server.allowed_hosts()

    def _check_origin(self) -> bool:
        origin = (self.headers.get("Origin") or "").strip().lower()
        if not origin:
            return True
        return origin in self.server.allowed_origins()

    def _check_token(self, query: Dict[str, List[str]]) -> bool:
        hdr = (self.headers.get("X-WayAgree-Token") or "").strip()
        qtok = (query.get("token") or [""])[0].strip()
        candidate = hdr or qtok
        return bool(candidate) and secrets.compare_digest(candidate, self.server.auth_token)

    def _read_json(self) -> Dict[str, Any]:
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            raise PermissionError("Content-Type must be application/json.")
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > 2 * 1024 * 1024:
            raise ValueError("Payload too large.")
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object.")
        return data

    def do_GET(self) -> None:  # noqa: N802
        if not self._check_host():
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid Host header."})
            return

        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path in STATIC_FILES:
            fname, ctype = STATIC_FILES[path]
            fpath = WEB_DIR / fname
            if not fpath.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            data = fpath.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(data)
            return

        if path.startswith("/api/"):
            if not self._check_origin() or not self._check_token(query):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Missing or invalid WayAgree token/origin."})
                return

        if path == "/api/state":
            try:
                snap = build_snapshot(
                    self.server.board_dir,
                    read_only=self.server.read_only,
                    last_error=self.server.last_error,
                    round_running=self.server.round_running,
                )
                self._send_json(HTTPStatus.OK, snap)
            except FileNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            return

        if path == "/api/board.md":
            self._serve_file(board.board_path(self.server.board_dir), "text/markdown; charset=utf-8")
            return

        if path == "/api/resolution.md":
            self._serve_file(board.resolution_path(self.server.board_dir), "text/markdown; charset=utf-8")
            return

        if path == "/api/events":
            self._handle_sse()
            return

        self.send_error(HTTPStatus.NOT_FOUND)

    def _serve_file(self, fpath: Path, ctype: str) -> None:
        if not fpath.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Missing {fpath.name}"})
            return
        data = fpath.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _handle_sse(self) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        last_sig: tuple[int, int] = (-1, -1)
        last_running: Optional[bool] = None
        last_err: Optional[str] = None
        last_ping = time.monotonic()

        try:
            while True:
                sig = _state_signature(self.server.board_dir)
                running = self.server.round_running
                err_txt = self.server.last_error
                if sig != last_sig or running != last_running or err_txt != last_err:
                    last_sig, last_running, last_err = sig, running, err_txt
                    try:
                        snap = build_snapshot(
                            self.server.board_dir,
                            read_only=self.server.read_only,
                            last_error=err_txt,
                            round_running=running,
                        )
                        payload = json.dumps(snap, ensure_ascii=False)
                        self.wfile.write(f"event: state\ndata: {payload}\n\n".encode("utf-8"))
                        self.wfile.flush()
                    except FileNotFoundError:
                        pass
                elif time.monotonic() - last_ping >= 15.0:
                    last_ping = time.monotonic()
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                time.sleep(0.25)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def do_POST(self) -> None:  # noqa: N802
        if not self._check_host():
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid Host header."})
            return

        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if not self._check_origin() or not self._check_token(query):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Missing or invalid WayAgree token/origin."})
            return

        if self.server.read_only:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Server is running in --read-only mode."})
            return

        try:
            body = self._read_json()
        except PermissionError as exc:
            self._send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": str(exc)})
            return
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON body: {exc}"})
            return

        if path == "/api/note":
            try:
                raw_rn = body.get("round")
                rn = int(raw_rn) if raw_rn is not None else None
                author = str(body.get("author") or "Moderator").strip()
                text = str(body.get("text") or "").strip()
                voter = bool(body.get("voter", False))
                res = board.post_note(self.server.board_dir, author=author, text=text, round_num=rn, voter=voter)
                self._send_json(HTTPStatus.OK, {"ok": True, "item": res})
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        if path == "/api/round":
            try:
                st = board.load_state(self.server.board_dir)
                board.require_open(st)
                raw_rn = body.get("round")
                round_num = int(raw_rn) if raw_rn is not None else None
                if round_num is not None and round_num < 1:
                    raise ValueError("`round` must be >= 1.")
                mode = str(body.get("mode") or "review").strip().lower()
                if mode not in ("review", "vote"):
                    raise ValueError("`mode` must be 'review' or 'vote'.")
                raw_models = body.get("models")
                if isinstance(raw_models, list):
                    models_list = [str(m).strip() for m in raw_models if str(m).strip()]
                elif isinstance(raw_models, str) and raw_models.strip():
                    models_list = [m.strip() for m in raw_models.split(",") if m.strip()]
                else:
                    models_list = ["auto"]
                selected = runner.resolve_models(models_list, state=st)
                delta = str(body.get("delta") or "")
                timeout = int(body.get("timeout") or 210)
                if timeout < 5 or timeout > 1800:
                    raise ValueError("`timeout` must be between 5 and 1800 seconds.")
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            with self.server.round_lock:
                if self.server.round_running or _has_active_live_seats(st):
                    self._send_json(HTTPStatus.CONFLICT, {"error": "A round is already running."})
                    return
                self.server.round_running = True
                self.server.last_error = ""

            def _bg_round() -> None:
                try:
                    runner.run_round(
                        self.server.board_dir,
                        round_num=round_num,
                        mode=mode,
                        models=selected,
                        delta=delta,
                        timeout=timeout,
                    )
                except Exception as exc:
                    self.server.last_error = str(exc)
                finally:
                    with self.server.round_lock:
                        self.server.round_running = False

            threading.Thread(target=_bg_round, daemon=True).start()
            self._send_json(HTTPStatus.ACCEPTED, {"ok": True, "round": round_num, "mode": mode, "models": selected})
            return

        if path == "/api/retry":
            try:
                st = board.load_state(self.server.board_dir)
                board.require_open(st)
                seat = str(body.get("seat") or "").strip().lower()
                if not seat:
                    raise ValueError("Field `seat` is required.")
                adapters.get_spec(seat)
                raw_rn = body.get("round")
                rn = int(raw_rn) if raw_rn is not None else None
                timeout = int(body.get("timeout") or 210)
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return

            with self.server.round_lock:
                if self.server.round_running or _has_active_live_seats(st):
                    self._send_json(HTTPStatus.CONFLICT, {"error": "A task is already running."})
                    return
                self.server.round_running = True
                self.server.last_error = ""

            def _bg_retry() -> None:
                try:
                    runner.retry_seat(self.server.board_dir, seat, round_num=rn, timeout=timeout)
                except Exception as exc:
                    self.server.last_error = str(exc)
                finally:
                    with self.server.round_lock:
                        self.server.round_running = False

            threading.Thread(target=_bg_retry, daemon=True).start()
            self._send_json(HTTPStatus.ACCEPTED, {"ok": True, "seat": seat, "round": rn})
            return

        if path == "/api/lock":
            if self.server.round_running:
                self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": "Cannot lock while a round is running."})
                return
            try:
                res_text = str(body.get("resolution") or "")
                consensus = board.lock_board(self.server.board_dir, resolution_text=res_text)
                self._send_json(HTTPStatus.OK, {"ok": True, "status": "LOCKED", "consensus": consensus})
            except ValueError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
            return

        if path == "/api/finalize":
            if self.server.round_running:
                self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": "Cannot finalize while a round is running."})
                return
            try:
                card = runner.build_decision_card(self.server.board_dir)
                consensus = board.finalize_board(self.server.board_dir, card)
                st = board.load_state(self.server.board_dir)
                self._send_json(HTTPStatus.OK, {"ok": True, "status": st.get("status"), "decision_card": card, "consensus": consensus})
            except ValueError as exc:
                self._send_json(HTTPStatus.CONFLICT, {"ok": False, "error": str(exc)})
            return

        self.send_error(HTTPStatus.NOT_FOUND)


def create_server(
    board_dir: Path | str,
    port: int = 8765,
    *,
    auth_token: Optional[str] = None,
    read_only: bool = False,
    port_retries: int = 20,
) -> WayAgreeServer:
    bdir = Path(board_dir).expanduser().resolve()
    if not board.state_path(bdir).exists():
        raise FileNotFoundError(f"Board not initialized: missing {board.state_path(bdir)}")
    if port == 0:
        return WayAgreeServer(("127.0.0.1", 0), bdir, auth_token=auth_token, read_only=read_only)
    last_err: Optional[OSError] = None
    for candidate in range(port, port + max(1, port_retries)):
        try:
            return WayAgreeServer(("127.0.0.1", candidate), bdir, auth_token=auth_token, read_only=read_only)
        except OSError as exc:
            if exc.errno in (errno.EADDRINUSE, getattr(errno, "WSAEADDRINUSE", 10048)):
                last_err = exc
                continue
            raise
    raise OSError(f"No free loopback port found in {port}-{port + max(1, port_retries) - 1}: {last_err}")


def start_server_background(
    board_dir: Path | str,
    port: int = 8765,
    *,
    open_browser: bool = False,
    read_only: bool = False,
) -> tuple[WayAgreeServer, str]:
    srv = create_server(board_dir, port=port, read_only=read_only)
    host, actual_port = srv.server_address[:2]
    url = f"http://{host}:{actual_port}/?token={srv.auth_token}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    if open_browser:
        webbrowser.open(url)
    return srv, url


def serve_board(
    board_dir: Path | str,
    port: int = 8765,
    *,
    open_browser: bool = False,
    read_only: bool = False,
) -> None:
    srv, url = start_server_background(board_dir, port=port, open_browser=open_browser, read_only=read_only)
    print(f"WayAgree live at {url}")
    print(f"Board   : {board.board_path(srv.board_dir)}")
    print(f"Mode    : {'read-only viewer' if read_only else 'interactive (token-protected)'}")
    print("Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        adapters.terminate_active_subprocesses()
        srv.shutdown()
        srv.server_close()
