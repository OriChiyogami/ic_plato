> 2026-11-19：最新的结果注册、参考眼高、配方、PAM/DAC/PLL/Pnoise、UI 命令契约
> 以 `/api/ai/help`（`results`、`postproc`、`paper`、`measure`、`actions`）和
> `docs/PAPER_SIM_MATRIX.md` 为准；本文件中的旧示例仅作客户端写法参考。

# AI / 脚本接口

界面上的每一个动作，都是通过下面这套接口完成的；AI 走的是**同一套操作层与校验逻辑**，
不存在「AI 专用后门」，也不允许绕过数据层直接改网表。

- Base URL：`http://127.0.0.1:8017`
- 全 JSON；无鉴权（本机单用户），但**所有写操作都要带 `base_version`**（乐观锁）。

可直接运行的客户端：`examples/ai_client.py`（`python examples/ai_client.py` 会跑一遍 RC 演示）。

---

## 1. 读取

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | ngspice 路径/版本、已注册库及其性质 |
| GET | `/api/symbols` | 符号定义（引脚坐标、图形、参数规格） |
| GET | `/api/libraries` | 工艺库 + 库描述（器件条目、工艺角） |
| GET | `/api/ai/circuit?include_view=true` | 电路全文 + 派生网络 + 诊断 + 策略 |
| GET | `/api/ai/query?kind=devices` | 器件列表（含每个引脚所在网络） |
| GET | `/api/ai/query?kind=nets` | 网络列表（SPICE 名、引脚、导线、标签） |
| GET | `/api/ai/query?kind=pins` | 所有引脚的绝对坐标与所属网络 |
| GET | `/api/ai/query?kind=diagnostics` | 悬空引脚、短路、缺模型等问题 |
| GET | `/api/ai/query?kind=device&name=MN` | 单个器件 + 其引脚连接 |
| GET | `/api/netlist?corner=tt` | 当前网表（含 `.control`，即真正要仿真的 deck） |
| GET | `/api/ai/diff?from_version=1&to_version=3` | 两个版本的差异 |
| GET | `/api/circuit/history` | 修改历史（作者/摘要/操作） |

`/api/ai/circuit` 返回示例（截断）：

```json
{
  "project": {"id": "proj_x", "name": "02_cmos_inverter", "version": 3},
  "doc": {"devices": [{"id": "dev_ab12", "type": "NMOS", "name": "MN",
                       "params": {"w": "1u", "l": "30n"},
                       "model": {"library_id": "lib_predictive28", "model": "nch28"},
                       "layout": {"x": 520, "y": 420, "rot": 0, "mirror": false}}],
          "wires": [{"id": "wire_1", "points": [[520, 280], [520, 380]]}],
          "labels": [{"id": "lbl_1", "text": "OUT", "x": 520, "y": 330}]},
  "view": {"nets": [{"id": "net:pin:dev_x:D", "name": "OUT", "spice_name": "OUT",
                     "pins": [{"device_name": "MN", "pin": "D", "x": 520, "y": 380}]}],
           "pin_net": {"dev_x:D": "net:pin:dev_x:D"},
           "junctions": [[520, 330]],
           "diagnostics": []},
  "electrical_hash": "…", "policy": {"param": "auto", "topology": "review", "meta": "auto"}
}
```

## 2. 修改：显式操作列表

`POST /api/ai/apply`

```json
{
  "base_version": 3,
  "ops": [ … ],
  "author": "ai",
  "dry_run": false,
  "strict": false,
  "note": "调输入管宽度"
}
```

- 整批**要么全成、要么全不成**；任何一个操作失败会返回 422 并指出第几个操作。
- `dry_run=true`：只校验并返回预测差异，不落盘。
- `strict=true`：如果本次修改会引入新的 error 级诊断，直接拒绝（默认允许中间状态）。
- `base_version` 与当前版本不符 → **409 `version_conflict`**，返回当前版本，
  请重新读取后重提。

返回：

```json
{"status": "applied", "version": 4,
 "diff": {"summary": "改 2 器件参数", "devices": {"changed": [ … ]}},
 "created": {"dev_new1": "R9"},
 "payload": { …完整工程载荷，与 /api/project 相同… }}
```

`status` 还可能是 `pending_review`（AI 改拓扑且策略为「审阅」）或 `dry_run`。

### 支持的操作

| op | 关键字段 | 类别 |
|---|---|---|
| `add_device` | `type`, `name?`, `params`, `model?`, `layout{x,y,rot,mirror}` | 拓扑 |
| `delete_device` | `device_id` | 拓扑 |
| `update_device` | `device_id`, `name?`, `params?`, `model?`, `locked?` | 参数 |
| `move_device` | `device_id`, `x?`, `y?`, `rot?`, `mirror?` | 参数 |
| `add_wire` | `points: [[x,y], …]` | 拓扑 |
| `update_wire` | `wire_id`, `points` | 拓扑 |
| `delete_wire` | `wire_id` | 拓扑 |
| `connect_pins` | `from{device,pin}`, `to{device,pin}`, `waypoints?` | 拓扑 |
| `add_label` | `text`, `x`, `y` | 拓扑 |
| `update_label` | `label_id`, `text?`, `x?`, `y?` | 拓扑 |
| `delete_label` | `label_id` | 拓扑 |
| `delete_selection` | `device_ids`, `wire_ids`, `label_ids` | 拓扑 |
| `set_param_batch` | `items: [{device, params}]` | 参数 |
| `set_sim` | `analysis`, `tran_step`, `tran_stop`, `ac_fstart`, `ac_fstop`, `corner`, `temperature` | 元信息 |
| `set_name` | `name` | 元信息 |

`type` 取值：`R` `C` `L` `V` `I` `NMOS` `PMOS` `GND`。
MOS 的引脚名固定为 `D/G/S/B`，网表顺序即 D G S B；两端器件为 `1/2`，源为 `p/n`。

### 例子：改一个管子的 W

```bash
curl -X POST http://127.0.0.1:8017/api/ai/apply \
  -H "Content-Type: application/json" \
  -d '{"base_version": 3,
       "author": "ai",
       "ops": [{"op":"update_device","device_id":"dev_ab12","params":{"w":"2u"}}],
       "note":"加宽 NMOS"}'
```

### 例子：连接两个引脚

```json
[{"op":"connect_pins",
  "from":{"device":"MP","pin":"D"},
  "to":{"device":"MN","pin":"D"},
  "waypoints":[[520,330]]}]
```

自动布线走正交折线，会避开器件本体、避免与其他导线重叠；若接到已有导线则止于 T 型接点，
并**先用一次试算确认两个引脚确实并到同一网络**，否则退回完整走线。

### 例子：批量调参（一次性校验）

```json
[{"op":"set_param_batch","items":[
   {"device":"MN","params":{"w":"4u"}},
   {"device":"MP","params":{"w":"8u"}}]}]
```

## 3. 仿真

`POST /api/ai/simulate`

```json
{"analysis": "tran", "settings": {"tran_step": "2p", "tran_stop": "4n", "corner": "tt"}}
```

返回 `{"run_id": "run_…", "status": "queued", "snapshot": {…}}`。

- `GET /api/sim/{run_id}` → 状态 `queued|running|done|failed|cancelled`、错误摘要、快照信息
- `POST /api/sim/{run_id}/cancel` → 终止（杀掉 ngspice 进程）
- `GET /api/sim/{run_id}/log` → 完整 ngspice 日志
- `GET /api/sim/{run_id}/netlist` → 该次运行固化的网表
- `GET /api/ai/results/{run_id}` → 结果

结果结构：

```json
{"analysis": "tran", "mode": "real",
 "scale": [0.0, 1e-11, …],
 "series": [{"expr": "v(OUT)", "label": "V(OUT)", "kind": "voltage",
             "net_id": "net:…", "complex": false, "values": [ … ]}],
 "op": {"nodes": {"net:…": {"name": "V(OUT)", "v": 0.9999}},
        "devices": {"dev_x": {"name": "Id(MN)", "i": 1.5e-07,
                              "vgs": 0.0, "vds": 1.0, "vth": 0.300, "gm": 4.9e-06}}},
 "doc_version": 3, "electrical_hash": "…", "is_current": true,
 "corner": "tt", "temperature": 27.0}
```

`is_current=false` 表示电路已改动，这份结果不再代表当前电路（界面也会显著标出）。

**快照**写在 `projects/<id>/runs/<run_id>/snapshot.json`，包含：电路 JSON、版本、
内容哈希/电气哈希、模型文件 sha256 与性质、工艺角、温度、分析设置、网表哈希、
ngspice 版本。该文件写一次不再修改，任何波形都能追溯到当时的电路。

## 4. 权限策略

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/policy` | 当前策略 |
| PUT | `/api/policy` | `{"param":"auto","topology":"review","meta":"auto"}` |
| GET | `/api/reviews` | 待审阅列表 |
| POST | `/api/reviews/{id}` | `{"approve": true/false}` |

策略为 `review` 时，`author="ai"` 的对应类别操作不会落盘，而是返回
`{"status":"pending_review","review_id":…}`。人工通过后才提交，且提交前会再次校验版本。

## 5. 错误码

| HTTP | code | 含义 |
|---|---|---|
| 409 | `version_conflict` | `base_version` 过期，重新读取再提交 |
| 422 | `op_failed` | 某个操作非法（含 `index`/`op`），整批未生效 |
| 422 | `netlist_invalid` | 电路有错误（悬空、短路、缺模型等），拒绝仿真 |
| 422 | `import_unsupported` | 导入了不支持的 SPICE 语法 |
| 404 | — | 工程/运行/结果不存在 |

## 6. 最小 Python 客户端

```python
import json, time, urllib.request

BASE = "http://127.0.0.1:8017"

def call(method, path, body=None):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode())

cur = call("GET", "/api/ai/circuit?include_view=false")
ver = cur["project"]["version"]
mn = next(d for d in cur["doc"]["devices"] if d["name"] == "MN")

call("POST", "/api/ai/apply", {
    "base_version": ver, "author": "ai",
    "ops": [{"op": "update_device", "device_id": mn["id"], "params": {"w": "2u"}}],
    "note": "AI 调宽"})

run = call("POST", "/api/ai/simulate", {"analysis": "op", "settings": {}})
while True:
    info = call("GET", f"/api/sim/{run['run_id']}")
    if info["status"] in ("done", "failed", "cancelled"):
        break
    time.sleep(0.3)

res = call("GET", f"/api/ai/results/{run['run_id']}")
print(res["op"]["nodes"])
```

## 7. 封装优先示例

```python
# 先读层次，不要直接拉全部器件
h = call("GET", "/api/ai/hierarchy")
print(h["counts"], h["instances"], h["module_library"])

# 把一组器件封装成模块
pkg = call("POST", "/api/modules/package", {
    "name": "TX_DRIVER",
    "device_ids": ["dev_a", "dev_b"],
    "port_names": ["DIN", "DOUT", "VDD", "VSS"],
    "base_version": h["project"]["version"],
    "author": "ai", "ai_name": "我的名字",
})

# 用 module_id 放实例，不必内联整个 subckt
call("POST", "/api/ai/apply", {
    "base_version": h["project"]["version"],
    "author": "ai",
    "ops": [{"op": "add_block", "module_id": pkg["summary"]["id"],
             "name": "X1", "layout": {"x": 400, "y": 0}}],
})
```

完整规范见 `skills/ic-plato-circuit-design/SKILL.md`。

## 8. 自定义仿真脚本

```python
script = {
  "name": "eye_scan", "title": "眼图扫描",
  "analysis": "tran",
  "settings": {"tran_step": "5p", "tran_stop": "2n"},
  "vectors": [{"expr": "v(OUT)", "label": "VOUT", "kind": "voltage"}],
  "measures": ["meas tran vmax MAX v(OUT)"],
  "control": [],
  "plots": [{"kind": "wave", "title": "输出", "y": ["VOUT"]}],
}
call("PUT", "/api/sim/scripts/eye_scan", script)
run = call("POST", "/api/sim/scripts/eye_scan/run", {"base_version": 12})
while True:
    info = call("GET", f"/api/sim/{run['run_id']}")
    if info["status"] in ("done", "failed", "cancelled"):
        break
    time.sleep(0.2)
res = call("GET", f"/api/ai/results/{run['run_id']}")
print(res["series"], res["measures"])
```

`vectors` 支持 `v(out)`、`@m1[id]`、`i(v1)` 等 ngspice 表达式；脚本保存在
工程 `simulations/<name>.json`，下次可直接 `POST /api/sim/scripts/{name}/run`。

## 9. 尚未提供

- MCP server（按需求，先把本地 REST 闭环跑通；接口已按 MCP 工具的粒度设计，后续包装成本低）
- 流式波形（当前一次性返回数组；大瞬态可后续改分块读取）
- 任意 SPICE 网表导入（只支持明确列出的 `.subckt` 子集，其余显式报错）
