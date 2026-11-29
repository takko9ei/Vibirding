# Vibirding 开发状态与恢复记录

快照日期 2026-11-29。切片状态以 [architecture.md §10](../architecture.md#10-唯一权威实施计划) 为准，项目既有测试历史见 [STATUS.md](../STATUS.md)。保留历史结果的日期与覆盖范围。新任务更新本页的工作区事实、证据和恢复位置。

## 基线与工作区

| 字段 | 审计结果 |
| --- | --- |
| 仓库 | [takko9ei/Vibirding](https://github.com/takko9ei/Vibirding)，本机 `D:\Files\CodePlace\Vibirding` |
| 分支与提交 | `v2`，HEAD `3b1faa2`。本机的 `origin/v2` 指向同一 SHA，未刷新远端引用。 |
| 3.11 未提交差异 | 已修改 `DECISIONS.md`、`README.md`、`docs/STATUS.md`、`docs/architecture.md`、`frontend/src/pages/ObservationsPage.tsx`、`frontend/src/styles.css`。 |
| 3.11 未跟踪文件 | `frontend/src/components/` 下的 `ConfirmDialog.tsx`、`EditObservationDialog.tsx`、`ObservationDetail.tsx`、`ObservationFilters.tsx`、`ObservationList.tsx`，以及 `frontend/src/pages/ObservationsPage.test.tsx`。 |
| 本次产物 | `docs/handover/` 下六份交接文件。审计期间只编写交接文档，3.11 原差异保留。 |

上一个开发任务完成了 3.11 实现、离线自动测试和文档更新，停在 review。原临时 Vite 已停止。本地入口曾返回 HTTP 200，当时容器之外的 FastAPI 代理目标未监听 8000，页面进入真实数据流的结果仍待 3.12 验收。没有正在实现的后续产品切片。

## 完成度与证据

| 切片 | 当前状态 | 关键证据 |
| --- | --- | --- |
| 1 PostgreSQL 底座 | 已提交，有迁移与仓储自检历史 | `8844cd7`，`migrations/`、`vibirding/db/`。后续迁移增加物种、批次和照片。 |
| 2.1–2.5 批量领域流程 | 已提交，有独立离线回归 | `a010171`、`51700d8`、`c86e7c8`、`46a8907`、`f0877fd`。实现于 `vibirding/services/`，历史回归 156/156。 |
| 2.6 固定 v2 eval | 已提交 | `2c9f48f`，六条固定用例覆盖拆分、图文匹配、歧义和失败提示。 |
| 3.1–3.7 API | 已提交 | `818dfa5`、`951ce72`、`6b54f00`、`621ea1d`、`ecba456`、`f5d74c9`、`c2dca9d`。上传、解析、确认、读、改、删和名录查询。 |
| 3.8 API 总体验收 | 已提交，已验证 HTTP 生命周期 | `710b255`，真实 Uvicorn、隔离 DB 和媒体，固定模型/识别替身。历史全套回归 611/611。 |
| 3.9 React 底座 | 已提交 | `7a1ec5f`，双路由、共享样式、API client/代理与构建。 |
| 3.10 React 输入 | 已提交，组件交互有覆盖 | `3b1faa2`，`CapturePage.tsx` 和 7 条测试。三类输入、编辑与归属、确认、部分成功。输入页普通历史查询仍缺失。 |
| 3.11 React 管理 | 已实现，工作区待 review | `ObservationsPage.tsx` 及其组件与 8 条测试。覆盖筛选、详情、照片、编辑、名录联想和二次确认删除。真实浏览器联调待验。 |
| 3.12 / 第 4 步 | 尚未开始 | 前端总体验收、发布候选回归和 `v2.0` tag 仍待执行。 |

### 2026-11-29 复验

- 前端 `npm test` 15/15（输入页 7、管理页 8），`npm run typecheck`、`npm run lint`、`npm run build` 均通过。测试使用模拟 client 和 jsdom。
- 本机最初的 TCP 连接受沙箱限制，Docker Linux engine 与 PostgreSQL 容器处于停止状态。使用本地网络审批并启动原有容器后，`evals/run_evals.py` 13/13、`evals/run_v2_evals.py` 6/6、`scripts/check_v2_api_acceptance.py` 37/37。API 验收确认临时 Uvicorn、schema 和媒体目录已清理。
- v1 在线 11/13 是 [历史 S7 报告](../../evals/REPORT.md) 的结果。本次复验不调用真实供应商，不测当下线上模型表现。

## 缺口与需要复现的问题

| 分类 | 证据及处理方向 |
| --- | --- |
| 已确认的需求缺口 | 输入页普通自然语言查历史见需求 §4.2、架构 §8.3。当前 `CapturePage.tsx` 只走 parse。发布前须明确实现与验收归属。 |
| 静态发现，待专项复现 | `CapturePage.tsx` 的 `retryPhoto()` 可在预览时重试且未标记旧预览失效，`confirmWrite()` 直接使用最新媒体 ID。验证「上传失败 → 文本生成预览 → 重试上传 → 确认」是否用未经重新整理的媒体写入。 |
| 静态发现，待专项复现 | `ObservationsPage.tsx` 的 `loadList()` 会使 pending 详情失效，列表失败分支只更新列表错误。验证刷新失败且已有详情 pending 时，详情能否退出加载并恢复。 |
| 真实交互待验 | 管理页自定义对话框有 Escape 逻辑。无明确焦点约束与回归证据，需验证焦点进入、循环、回归、以及是否能通过背景交互改变编辑或删除目标。移动端详情和断点布局尚未实测。 |
| 已知约束 | 解析同步且无识别缓存。确认无幂等键，响应丢失后查数据库再决定重试。PATCH 行锁保护事务，版本冲突检测未实现。上传与 DB 跨存储故障可能残留文件。 |
| 领域边界 | 历史 v1 在线用例显示模糊数量留空、已指定鸟种可能跳过季节核验。近期 eBird 记录对任意历史日期和未出现物种的证明力有限。 |
| 发布/环境未知 | 未验证远端实际 tag、Muse 运行能力、生产托管、供应商实时配额及授权条件。 |

## 交接后的唯一活动项

- **任务 ID** `3.11-review`。状态 `review`。基线 `v2 @ 3b1faa2`。实现位于上面的本地工作区。
- **恢复点** 已具备原差异和前端证据。首先核对当前 Git 状态，并针对管理页的恢复与修改目标做 review。按现行规则取得用户 review 结论，或确认已授权 Muse 作常规 review，然后单独提交 3.11。若发现问题，锁定当前切片并复现。
- **下一可开发切片** 3.12，依赖 3.11 review 与提交。第 4 步依赖 3.12 审核。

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
