# ic_plato 交接入口

这是给下一位旗舰模型/工程师的重构入口。先按顺序读：

1. `docs/HANDOFF_REQUIREMENTS.md` — 从所有对话回收的完整需求与不可破坏约束；
2. `docs/FEATURE_MATRIX.md` — 当前功能真实状态（含未完成/未实测）；
3. `docs/CODE_STRUCTURE.md` — 代码地图、数据流、风险热点；
4. `docs/API_CONTRACT.md` — 当前 API 契约；
5. `docs/KNOWN_ISSUES.md` — 已知 bug/架构债；
6. `docs/REFACTOR_PLAN.md` — 建议的重构顺序与回归清单；
7. `docs/ARCHITECTURE_V2.md` — Worktree/封装/Check 的设计；
8. `docs/CODE_ANNOTATIONS.md` — 关键函数注释索引。

## 最少验证命令

```bash
cd backend && python -m unittest discover -s tests
cd .. && python -m unittest discover -s desktop/tests
python tools/build_exe.py
```

## 当前基线

- 后端：54 tests
- 桌面：9 tests
- 最新 EXE：`dist_win/ic_plato/ic_plato.exe`
- 可回滚分支：`backup-before-worktree`（4cd2faf）

## 重构红线

- 不要静默改历史 `projects/`、`runs/`、`revisions/`、`results/`；
- 不要为了通过测试改实际 TX/PLL 拓扑；
- 不要把“未验证/需外部引擎”的测量值写成论文结果；
- 所有写 API 必须 `project_id + base_version`；
- 桌面/API 必须共用同一 `ops/store/postproc`。
