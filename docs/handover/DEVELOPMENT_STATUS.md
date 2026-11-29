# Vibirding 开发状态与恢复记录

快照日期 2026-11-29。切片状态以 [architecture.md §10](../architecture.md#10-唯一权威实施计划) 为准，项目既有测试历史见 [STATUS.md](../STATUS.md)。保留历史结果的日期与覆盖范围。新任务更新本页的工作区事实、证据和恢复位置。

## 基线与工作区

| 字段 | 审计结果 |
| --- | --- |
| 仓库及工作区 | [takko9ei/Vibirding](https://github.com/takko9ei/Vibirding)，`/home/hatch/workspace/Vibirding` |
| 任务及状态 | `3.12-frontend-acceptance`，切片 3.12，验收通过待 Muse review。2026-11-29 UTC |
| 基线、分支与 HEAD | `v2 @ c5d3dbc`，`codex/3.12-frontend-acceptance`，HEAD `c5d3dbc9c9d4ec040cd30ad74696a04ba3956954` |
| 已修改文档 | `docs/architecture.md`、`docs/STATUS.md`、`docs/handover/DEVELOPMENT_STATUS.md` |
| 已修改前端 | `frontend/src/pages/{CapturePage,ObservationsPage}.tsx` 及同名 `.test.tsx`，`frontend/src/styles.css`，`frontend/src/components/{ConfirmDialog,EditObservationDialog,ObservationDetail,PhotoGrid}.tsx` |
| 未跟踪文件 | `frontend/src/components/Modal.tsx`、`scripts/check_v2_frontend_acceptance.py` |
| Git 交付 | 待审工作区差异；未暂存、提交、推送或合并。 |

## 完成度与证据

| 切片 | 当前状态 | 关键证据 |
| --- | --- | --- |
| 1 PostgreSQL 底座 | 已提交，有迁移与仓储自检历史 | `8844cd7`，`migrations/`、`vibirding/db/`。后续迁移增加物种、批次和照片。 |
| 2.1–2.5 批量领域流程 | 已提交，有独立离线回归 | `a010171`、`51700d8`、`c86e7c8`、`46a8907`、`f0877fd`。实现于 `vibirding/services/`，历史回归 156/156。 |
| 2.6 固定 v2 eval | 已提交 | `2c9f48f`，六条固定用例覆盖拆分、图文匹配、歧义和失败提示。 |
| 3.1–3.7 API | 已提交 | `818dfa5`、`951ce72`、`6b54f00`、`621ea1d`、`ecba456`、`f5d74c9`、`c2dca9d`。上传、解析、确认、读、改、删和名录查询。 |
| 3.8 API 总体验收 | 已提交，已验证 HTTP 生命周期 | `710b255`，真实 Uvicorn、隔离 DB 和媒体，固定模型/识别替身。历史全套回归 611/611。 |
| 3.9 React 底座 | 已提交 | `7a1ec5f`，双路由、共享样式、API client/代理与构建。 |
| 3.10 React 输入 | 已提交，组件交互有覆盖 | `3b1faa2`，`CapturePage.tsx` 和 7 条测试。三类输入、编辑与归属、确认、部分成功。 |
| 3.11 React 管理 | 已提交 | `c5d3dbc`。覆盖筛选、详情、照片、编辑、名录联想和二次确认删除。 |
| 3.12 前端总体验收 | 验收通过，待 Muse review | 两页真实闭环，状态一致性回归，最近 N 条只读查询，1024 / 736 / 360px 响应式与弹层焦点检查。 |
| 第 4 步 | 待做 | 发布候选回归和 `v2.0` tag。 |

### 2026-11-29 交接时的历史复验

- 前端 `npm test` 15/15（输入页 7、管理页 8），`npm run typecheck`、`npm run lint`、`npm run build` 均通过。测试使用模拟 client 和 jsdom。
- 本机最初的 TCP 连接受沙箱限制，Docker Linux engine 与 PostgreSQL 容器处于停止状态。使用本地网络审批并启动原有容器后，`evals/run_evals.py` 13/13、`evals/run_v2_evals.py` 6/6、`scripts/check_v2_api_acceptance.py` 37/37。API 验收确认临时 Uvicorn、schema 和媒体目录已清理。
- v1 在线 11/13 是 [历史 S7 报告](../../evals/REPORT.md) 的结果。本次复验不调用真实供应商，不测当下线上模型表现。

## 3.12 验收命令与结果

浏览器复跑需要已安装的前端依赖、可连接的 PostgreSQL、Python Playwright 和 Pillow。
在仓库根目录可用 `.venv/bin/python -m pip install playwright pillow` 和
`.venv/bin/python -m playwright install chromium --only-shell` 准备测试环境。运行脚本会启动
临时 Vite 与 Uvicorn，每档创建独立 schema 和媒体目录，并在退出时清理。上传失败通过浏览器
拦下一次请求来模拟，重试走实际代理和后端。部分成功通过在预览后移除临时名录中的一条物种
制造过期引用，由正式批量写入服务返回逐条结果。

| 命令 | 本轮结果 |
| --- | --- |
| `npm test`（`frontend/`） | 25/25，含 4 个状态一致性回归与 6 个只读查询用例 |
| `npm run typecheck`（`frontend/`） | 通过 |
| `npm run lint`（`frontend/`） | 通过 |
| `npm run build`（`frontend/`） | 通过 |
| `.venv/bin/python scripts/check_v2_frontend_acceptance.py` | Chromium 1024 / 736 / 360px，两页业务、可操作性及清理均通过 |
| `.venv/bin/python evals/run_evals.py` | 13/13（离线） |
| `.venv/bin/python evals/run_v2_evals.py` | 6/6（离线） |
| `.venv/bin/python scripts/check_v2_api_acceptance.py` | 首跑受本机代理排除值中的 IPv6 格式影响。用 `NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost` 仅覆盖该进程后，37/37 |
| `git diff --check` | 通过 |

组件复现基线为 4 failed / 15 passed。依次复现上传失败后生成文字草稿并重试、详情请求未返回时
刷新失败、打开编辑/删除后让列表刷新切换选择。修复后分别验证旧草稿禁用直至重新整理、
详情可重试且忽略旧响应、PATCH/DELETE 继续使用打开时的记录 ID。

清理复核确认临时 schema 剩余 0，临时媒体目录和离线 trace 目录已删除，验收启动的
Vite、Uvicorn 和 Chromium 已关闭。本机 PostgreSQL 继续运行。开发测试未调用真实外部 provider。

## 已知边界

| 分类 | 证据及处理方向 |
| --- | --- |
| 已知约束 | 解析同步且无识别缓存。确认无幂等键，响应丢失后查数据库再决定重试。PATCH 行锁保护事务，版本冲突检测未实现。上传与 DB 跨存储故障可能残留文件。 |
| 领域边界 | 历史 v1 在线用例显示模糊数量留空、已指定鸟种可能跳过季节核验。近期 eBird 记录对任意历史日期和未出现物种的证明力有限。 |
| 发布/环境未知 | 未验证远端实际 tag、Muse 运行能力、生产托管、供应商实时配额及授权条件。 |

## 交接后的唯一活动项

- **任务 ID** `3.12-frontend-acceptance`，状态 `review`。工单授权两页真实闭环、状态一致性、
  布局与焦点检查、§8.3 的最小只读查询及文档收口。本轮要求内的验证无待补跑项。
- **下一行动** Muse 审查当前工作区差异和验收记录，通过后统一提交 3.12。第 4 步随后调度。

### 后续任务记录模板

```text
任务 ID / 架构切片 / 状态 / 更新时间与时区
仓库 / 工作区 / 基线 SHA / 当前 SHA / 分支
目标与范围 / 已完成检查点 / 待完成
已修改、暂存及未跟踪文件 / 提交或 PR
测试命令 / 结果与覆盖边界 / 清理与副作用
最后失败类别 / 脱敏错误 / 尝试次数 / 下一触发条件
审查人、批准范围与结论 / 下一条最小行动
```
