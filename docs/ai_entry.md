# 让别的 AI 接入 ic_plato

## 1. 接口默认就是开的

桌面版启动时会自动监听 **只限本机** 的 `http://127.0.0.1:8017`，不用手动点。
右侧「AI」页有实时状态（运行中 / 启动中 / 异常）和「自检」按钮。

- 不想开：启动前设 `ICPLATO_NO_HTTP=1`
- 指定端口：`ICPLATO_PORT=9000`；被占用时会自动退到 18017 / 28017 / 38017 或系统分配，
  界面顶部会显示**实际**地址
- 启动失败会写 `logs/ai_server.log`（绑定端口、异常原因都在里面）
- 允许**局域网/另一台机器**访问：`ICPLATO_HOST=0.0.0.0`，界面会显示"局域网"地址；
  注意这会暴露到局域网，请自行确认网络环境。

验证：浏览器打开 <http://127.0.0.1:8017/api/health>，返回 `{"ok": true}` 即通。

## 2. 把下面这段整段复制给那个 AI

不需要再附任何文档——它会先访问 `/api/ai/help`，按主题自己取细节；
以后平台加了新功能，它重新查一次就够。

```text
你现在接入了 ic_plato —— 一个本机运行的晶体管级原理图与 SPICE 仿真平台。
接口地址：http://127.0.0.1:8017

【先自检，再干活】
  GET http://127.0.0.1:8017/api/health
返回 {"ok": true} 就说明通了。如果这里是"连接被拒绝"：
  1) 让操作者在桌面版右侧「AI」页确认按钮显示「关闭 AI 接口」（即接口在运行）；
     点「自检」可以看到 health / help / circuit 三项的真实状态码。
  2) 127.0.0.1 只对"同一台电脑上的进程"有效。如果你跑在云端或另一台机器，
     这个地址是你自己的本机，不是他的；需要他开启局域网监听（ICPLATO_HOST=0.0.0.0），
     再用他界面里显示的"局域网"地址。
  3) 端口默认 8017，可用 ICPLATO_PORT 改；被占用时界面会直接报"端口已被占用"。

【第一步】取接口目录（不要让我贴文档）：
  GET http://127.0.0.1:8017/api/ai/help
它返回主题列表（overview / endpoints / ops / schema / sim / results / postproc /
policy / errors / flow / changelog），内容是从运行中的代码现场生成。

【按需取细节】
  GET http://127.0.0.1:8017/api/ai/help?topic=ops        提交操作的全部字段
  GET http://127.0.0.1:8017/api/ai/help?topic=schema     器件类型/参数/引脚/模型
  GET http://127.0.0.1:8017/api/ai/help?topic=sim        分析类型、.meas、extra_control
  GET http://127.0.0.1:8017/api/ai/help?q=eye            关键词搜索（命中会返回所在主题片段）

【常用调用】
  GET  http://127.0.0.1:8017/api/ai/circuit?include_view=true   当前电路 + 连接性 + 版本号
  POST http://127.0.0.1:8017/api/ai/apply                       ops 列表 + base_version + note
  POST http://127.0.0.1:8017/api/ai/simulate                    analysis + settings（瞬态步长/终止、工艺角等）
  GET  http://127.0.0.1:8017/api/ai/results/RUN_ID              波形 / 工作点 / .meas
  POST http://127.0.0.1:8017/api/ai/process                     run_id + expr + kind=eye|fft|stats|hist
  GET  http://127.0.0.1:8017/api/ai/diff?from_version=N         两个版本之间的差异
具体请求体字段以 help?topic=ops / topic=sim 为准。

【规则】
- 所有修改都必须走 /api/ai/apply，带 base_version 做乐观锁；返回 409 表示版本已过期，
  重新 GET /api/ai/circuit 取新版本再提交，不要重试同一个 base_version。
- 拓扑改动可能进入人工审阅（返回 status=pending_review），这不是连接失败；
  等操作者在「AI」页通过后即可。
- 仿真结果绑定电路哈希；改过电路后旧结果标记 is_current=false，不能当新结果用。
- 每次请求和状态码都会记录在 logs/ai_requests.log，出问题可以让操作者贴这几行。
```

## 3. 为什么这样能让它自己找到入口

`/api/ai/help` 的内容不是手写文档，而是**从运行中的代码现场生成**：

| 部分 | 来源 |
|---|---|
| 端点表 | FastAPI 当前注册的路由 |
| 器件参数、引脚 | `app/symbols.py` 的符号定义 |
| 模型与工艺角 | 已注册的库描述文件 |
| 操作字段 | `app/ops.py` 的分发表 |
| 后处理 | `app/postproc.py` 的实际函数 |

所以新增一个操作、加一个器件类型，AI 下次查 help 就能看到，不需要人肉同步。

## 4. 连不上怎么查

| 现象 | 原因 / 处理 |
|---|---|
| `Connection refused` 且本机浏览器也打不开 | 接口没在运行。看「AI」页状态；异常时点「自检」 |
| 本机能打开，别的 AI 打不开 | 对方不在同一台机器。`127.0.0.1` 是它自己的本机；改用局域网 IP（见上） |
| 409 Conflict | 不是连不上，是版本过期：重新读 `/api/ai/circuit` 再提交 |
| `status=pending_review` | 不是拒绝，是等人工审阅；在「AI」页通过即可 |
| 端口被占用 | 设置 `ICPLATO_PORT` 换端口，或关掉占用的程序 |

每次 AI 请求都会写进 `logs/ai_requests.log`（方法、路径、状态码、耗时），
「AI」页底部也会显示最近几条，排查时直接看这里。

## 5. 也可以用命令行取这份说明

```bash
curl http://127.0.0.1:8017/api/ai/entry
```

返回里的 `prompt` 字段就是上面那段文字，可直接粘给别的 AI。
