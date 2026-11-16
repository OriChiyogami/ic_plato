"""AI / 脚本调用示例客户端。

人类界面用到的每个操作，这里都能以同样的方式调用——因为二者走同一个
/api/circuit/apply 操作层，不存在"AI 专用后门"。

用法：
    python examples/ai_client.py            # 跑一遍 RC 演示（需要后端已启动）
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

BASE = "http://127.0.0.1:8017"


class ApiError(RuntimeError):
    def __init__(self, status: int, detail: Any) -> None:
        super().__init__(f"HTTP {status}: {detail}")
        self.status = status
        self.detail = detail


class Client:
    def __init__(self, base: str = BASE) -> None:
        self.base = base.rstrip("/")

    # ---- 底层 ----
    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8"))
            except Exception:  # noqa: BLE001
                detail = e.reason
            raise ApiError(e.code, detail) from None

    # ---- 读 ----
    def health(self) -> dict:
        return self._call("GET", "/api/health")

    def circuit(self, with_view: bool = True) -> dict:
        return self._call("GET", f"/api/ai/circuit?include_view={str(with_view).lower()}")

    def devices(self) -> list[dict]:
        return self._call("GET", "/api/ai/query?kind=devices")["devices"]

    def nets(self) -> list[dict]:
        return self._call("GET", "/api/ai/query?kind=nets")["nets"]

    def pins(self) -> list[dict]:
        return self._call("GET", "/api/ai/query?kind=pins")["pins"]

    def diagnostics(self) -> list[dict]:
        return self._call("GET", "/api/ai/query?kind=diagnostics")["diagnostics"]

    def netlist(self, corner: str | None = None) -> dict:
        q = f"?corner={corner}" if corner else ""
        return self._call("GET", "/api/netlist" + q)

    def history(self) -> list[dict]:
        return self._call("GET", "/api/circuit/history")["history"]

    def diff(self, from_version: int, to_version: int | None = None) -> dict:
        q = f"?from_version={from_version}"
        if to_version is not None:
            q += f"&to_version={to_version}"
        return self._call("GET", "/api/ai/diff" + q)

    # ---- 改 ----
    def apply(self, ops: list[dict], *, base_version: int | None = None,
              dry_run: bool = False, strict: bool = False, note: str = "") -> dict:
        if base_version is None:
            base_version = self.circuit(with_view=False)["project"]["version"]
        return self._call("POST", "/api/ai/apply", {
            "base_version": base_version, "ops": ops,
            "dry_run": dry_run, "strict": strict, "note": note,
        })

    def apply_or_raise(self, ops: list[dict], **kw) -> dict:
        """自动处理"需人工审阅"的返回，方便演示。"""
        r = self.apply(ops, **kw)
        if r.get("status") == "pending_review":
            raise RuntimeError(f"该操作需要人工审阅（review_id={r['review_id']}）：{r.get('message')}")
        return r

    # ---- 仿真 ----
    def simulate(self, analysis: str = "tran", settings: dict | None = None) -> dict:
        return self._call("POST", "/api/ai/simulate", {
            "analysis": analysis, "settings": settings or {},
        })

    def run_status(self, run_id: str) -> dict:
        return self._call("GET", f"/api/sim/{run_id}")

    def wait(self, run_id: str, timeout: float = 180.0) -> dict:
        t0 = time.time()
        while time.time() - t0 < timeout:
            info = self.run_status(run_id)
            if info["status"] in ("done", "failed", "cancelled"):
                return info
            time.sleep(0.2)
        raise TimeoutError(f"仿真 {run_id} 超时未完成")

    def results(self, run_id: str) -> dict:
        return self._call("GET", f"/api/ai/results/{run_id}")

    def log(self, run_id: str) -> str:
        return self._call("GET", f"/api/sim/{run_id}/log")["log"]

    def cancel(self, run_id: str) -> dict:
        return self._call("POST", f"/api/sim/{run_id}/cancel")

    def new_project(self, name: str) -> dict:
        return self._call("POST", "/api/projects", {"name": name})

    # ---- 权限策略 / 审阅 ----
    def set_policy(self, **kw: str) -> dict:
        """kw: param/topology/meta = "auto" | "review" """
        return self._call("PUT", "/api/policy", kw)["policy"]

    def reviews(self) -> list[dict]:
        return self._call("GET", "/api/reviews")["reviews"]

    def approve(self, review_id: str, approve: bool = True) -> dict:
        return self._call("POST", f"/api/reviews/{review_id}", {"approve": approve})


# ---------------------------------------------------------------------------
# 演示：阶段 1 —— 电源-电阻-电容
# ---------------------------------------------------------------------------

def demo_rc(c: Client) -> None:
    print("=== 环境 ===")
    h = c.health()
    print("ngspice:", h["ngspice"]["version"], "|", h["ngspice"]["ngspice"])
    print("库:", [(l["name"], l["nature_label"]) for l in h["libraries"]])

    c.new_project("demo_rc")
    # 默认策略：AI 改参数自动应用、改拓扑需人工审阅。演示里我们显式放开拓扑权限。
    print("原策略:", c.circuit(with_view=False)["policy"])
    print("改为:", c.set_policy(topology="auto"))
    v0 = c.circuit(with_view=False)["project"]["version"]
    print("新工程版本:", v0)

    r = c.apply_or_raise([
        {"op": "add_device", "type": "V", "name": "V1",
         "params": {"waveform": "pulse", "v1": "0", "v2": "1", "td": "0",
                    "tr": "1p", "tf": "1p", "pw": "10u", "per": "20u"},
         "layout": {"x": 120, "y": 300}},
        {"op": "add_device", "type": "R", "name": "R1", "params": {"r": "1k"},
         "layout": {"x": 320, "y": 180}},
        {"op": "add_device", "type": "C", "name": "C1", "params": {"c": "1n"},
         "layout": {"x": 520, "y": 300}},
        {"op": "add_device", "type": "GND", "name": "GND1", "layout": {"x": 320, "y": 420}},
        {"op": "connect_pins", "from": {"device": "V1", "pin": "p"},
         "to": {"device": "R1", "pin": "1"}},
        {"op": "connect_pins", "from": {"device": "R1", "pin": "2"},
         "to": {"device": "C1", "pin": "1"}},
        {"op": "connect_pins", "from": {"device": "C1", "pin": "2"},
         "to": {"device": "GND1", "pin": "0"}},
        {"op": "connect_pins", "from": {"device": "V1", "pin": "n"},
         "to": {"device": "GND1", "pin": "0"}},
        {"op": "add_label", "text": "OUT", "x": 320, "y": 210},
        {"op": "set_sim", "analysis": "tran", "tran_step": "10n", "tran_stop": "20u",
         "corner": "tt"},
    ], note="搭建 RC 低通")
    print("应用结果:", r["status"], "版本", r["version"], "|", r["diff"]["summary"])

    print("\n=== 网表 ===")
    print(c.netlist()["text"])

    print("=== 仿真 ===")
    run = c.simulate("tran", {"tran_step": "10n", "tran_stop": "20u"})
    print("run_id:", run["run_id"], "状态:", run["status"])
    info = c.wait(run["run_id"])
    print("最终状态:", info["status"], "| 错误:", info["error"] or "无")

    res = c.results(run["run_id"])
    out = next(s for s in res["series"] if s["label"] == "V(OUT)")
    scale, vals = res["scale"], out["values"]
    k = min(range(len(scale)), key=lambda i: abs(scale[i] - 1e-6))
    print(f"τ 校验: t={scale[k]:.3e}s V(OUT)={vals[k]:.4f}V (理论 0.632)")
    print(f"数据点数: {len(scale)} | 绑定版本: v{res['doc_version']} | 是否当前电路: {res['is_current']}")


if __name__ == "__main__":
    client = Client()
    demo_rc(client)
