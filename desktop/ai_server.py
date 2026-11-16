"""本机 AI 接口：随软件一起启动/关闭，失败自动换端口重试。

设计要点：
  - 应用启动即监听，不需要用户点按钮；关闭窗口时一起停
  - 端口被占用 / 无权限绑定时，自动依次尝试备用端口（也可用 ICPLATO_PORT 指定）
  - 启动过程与失败原因写 logs/ai_server.log，界面顶部实时显示真实状态
  - 状态以"端口是否真的在监听"为准，不谎报
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .data_paths import resolve_data_root


def _home() -> Path:
    return resolve_data_root(Path(sys.executable).resolve().parent)


LOG_FILE = _home() / "logs" / "ai_server.log"


def log(msg: str) -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 256 * 1024:
            LOG_FILE.write_text("", encoding="utf-8")
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    except OSError:
        pass


def port_open(host: str, port: int, timeout: float = 0.4) -> bool:
    s = socket.socket()
    s.settimeout(timeout)
    try:
        return s.connect_ex((host, port)) == 0
    except OSError:
        return False
    finally:
        s.close()


def can_bind(host: str, port: int) -> bool:
    s = socket.socket()
    try:
        # 不要设 SO_REUSEADDR：Windows 上它允许"抢占"已被监听的端口，
        # 会误判为可用，结果 uvicorn 真绑定时报 10048。
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


class AiServer:
    def __init__(self) -> None:
        self.host = os.environ.get("ICPLATO_HOST", "127.0.0.1")
        self.port = int(os.environ.get("ICPLATO_PORT", "8017"))
        self.state = "off"          # off / starting / on / stopping / error
        self.error = ""
        self._server: Any = None
        self._thread: threading.Thread | None = None
        self._stop_requested = False
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    @property
    def bind_host(self) -> str:
        return "127.0.0.1" if self.host in ("0.0.0.0", "::") else self.host

    @property
    def url(self) -> str:
        return f"http://{self.bind_host}:{self.port}"

    @property
    def lan_url(self) -> str | None:
        if self.host in ("0.0.0.0", "::"):
            return f"http://{lan_ip()}:{self.port}"
        return None

    def _thread_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def status(self) -> dict[str, Any]:
        alive = self._thread_alive()
        opened = port_open(self.bind_host, self.port)
        if self.state == "starting":
            if opened:
                self.state = "on"
            elif not alive:
                self.state = "error"
                self.error = self.error or "启动失败（详见 logs/ai_server.log）"
        elif self.state == "on" and not opened:
            self.state = "error"
            self.error = self.error or "端口已不在监听（服务可能异常退出）"
        elif self.state == "stopping":
            if not opened and not alive:
                self.state = "off"
        return {"state": self.state, "url": self.url, "lan_url": self.lan_url,
                "error": self.error, "host": self.host, "port": self.port,
                "log": str(LOG_FILE)}

    # ------------------------------------------------------------------
    def _candidates(self) -> list[int]:
        first = self.port
        out = [first]
        for p in (18017, 28017, 38017):
            if p != first:
                out.append(p)
        out.append(0)      # 让系统分配
        return out

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._thread_alive():
                return self.status()
            if os.environ.get("ICPLATO_NO_HTTP") == "1":
                self.state = "error"
                self.error = "被环境变量 ICPLATO_NO_HTTP=1 禁用"
                log("skip: ICPLATO_NO_HTTP=1")
                return self.status()

            self.host = os.environ.get("ICPLATO_HOST", self.host)
            want = int(os.environ.get("ICPLATO_PORT", self.port))
            self.error = ""
            self._stop_requested = False
            self.state = "starting"
            self._thread = threading.Thread(target=self._run, args=(want,),
                                            name="ai-http", daemon=True)
            self._thread.start()
            log(f"start requested host={self.host} port={want}")
        return self.status()

    def _run(self, want: int) -> None:
        try:
            import uvicorn

            from app.main import app as fastapi_app

            host = self.host
            chosen = None
            for p in [want] + [x for x in self._candidates() if x != want]:
                if p == 0 or can_bind(host, p):
                    chosen = p
                    break
            if chosen is None:
                raise OSError(f"没有可用端口（尝试过 {self._candidates()}）")
            self.port = chosen
            log(f"bind host={host} port={chosen}")

            # log_config=None：不要让 uvicorn 重配 logging。
            # 打包后 uvicorn.logging.DefaultFormatter 可能取不到，会直接抛
            # ValueError: Unable to configure formatter 'default'，服务起不来。
            cfg = uvicorn.Config(fastapi_app, host=host, port=chosen,
                                 log_config=None, access_log=False)
            server = uvicorn.Server(cfg)
            server.install_signal_handlers = lambda: None  # type: ignore[assignment]
            with self._lock:
                self._server = server
                if self._stop_requested:
                    server.should_exit = True
            server.run()

            with self._lock:
                if self._stop_requested:
                    self.state = "off"
                    log("stopped")
                else:
                    self.state = "error"
                    self.error = self.error or "服务已退出"
                    log("exited unexpectedly")
        except Exception as e:  # noqa: BLE001
            with self._lock:
                self.error = f"{type(e).__name__}: {e}"
                self.state = "error"
            log(f"FAILED {type(e).__name__}: {e}")
        finally:
            with self._lock:
                self._server = None

    def stop(self, wait: float = 6.0) -> dict[str, Any]:
        with self._lock:
            self._stop_requested = True
            self.state = "stopping"
            server = self._server
        if server is not None:
            server.should_exit = True
        th = self._thread
        if th is not None:
            th.join(timeout=wait)
        opened = port_open(self.bind_host, self.port)
        if opened:
            self.state = "stopping" if self._thread_alive() else "error"
            if not self._thread_alive():
                self.error = f"端口 {self.port} 仍在监听，可能被其它程序占用"
        else:
            self.state = "off"
            self._thread = None
            self._server = None
        log(f"stop -> {self.state}")
        return self.status()

    def toggle(self) -> dict[str, Any]:
        if self.state in ("on", "starting"):
            return self.stop()
        return self.start()

    # ------------------------------------------------------------------
    def selfcheck(self, timeout: float = 2.5) -> list[dict[str, Any]]:
        import json
        import urllib.error
        import urllib.request

        checks = [
            ("健康检查", "GET", "/api/health"),
            ("接口目录", "GET", "/api/ai/help"),
            ("当前电路", "GET", "/api/ai/circuit"),
        ]
        out = []
        for name, method, path in checks:
            t0 = time.perf_counter()
            detail = ""
            try:
                req = urllib.request.Request(self.url + path, method=method)
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    code = r.status
                    r.read(200)
            except urllib.error.HTTPError as e:
                code = e.code
                try:
                    d = json.loads(e.read().decode("utf-8")).get("detail", "")
                    detail = (d.get("message", "") if isinstance(d, dict) else str(d))[:200]
                except Exception:  # noqa: BLE001
                    detail = ""
            except Exception as e:  # noqa: BLE001
                code = 0
                detail = f"{type(e).__name__}: {e}"
            out.append({"name": name, "method": method, "path": path, "code": code,
                        "ms": round((time.perf_counter() - t0) * 1000, 1),
                        "detail": detail})
        return out
