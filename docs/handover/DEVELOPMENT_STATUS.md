# Vibirding 开发状态与发布候选报告

第 4 步复验于 2026-11-29 UTC 完成，候选文档待 Muse 审查。切片状态以
[架构 §10](../architecture.md#10-唯一权威实施计划) 为准，既有测试历史见 [STATUS.md](../STATUS.md)。

## 发布基线与拟标记提交

| 字段 | 结果 |
| --- | --- |
| 工作区 | `/home/hatch/workspace/Vibirding`，分支 `codex/3.12-frontend-acceptance` |
| 已验证的代码提交与当前 HEAD | `622401dde6dd6813b6e88c42698d498cfc3af29c`，PR #1 合并提交。与 `origin/v2` 和远端 `refs/heads/v2` 一致。 |
| 本地 `v2` | 仍在 `c5d3dbc`，比 `origin/v2` 落后 2 个提交。按工单在已对齐远端的当前工作分支执行。 |
| 最终提交 / 拟标记 `v2.0` | 拟标记包含本报告及候选文档的最终提交，代码基线为上述 SHA。文档仅在工作区，最终 SHA 待 Muse 审查提交后记录，由用户确认目标及发布动作。 |
| 交付范围 | 候选文档变更。3.12 线上冒烟已由 Muse 在上一切片完成（工单记录），本轮只使用离线替身与固定样例。 |

3.12 实现提交为 `3f3d17c`，PR #1 合并提交的另一父提交为 3.11 的 `c5d3dbc`。

## 文档同步

| 文件 | 本轮同步 |
| --- | --- |
| [README.md](../../README.md) | 更新 Web 批量记账、管理、最近记录查询和本地启动方式，标明 CLI 单条能力、离线验收命令和历史在线成绩。 |
| [docs/STATUS.md](../STATUS.md) | 刷新分支与合并基线，记录第 4 步复验，保留既有切片与历史开发库证据。 |
| [docs/architecture.md](../architecture.md) | 同步当前阶段、迁移 head、已合并切片及发布闸口，修正需求文档的实际文件名。 |
| [DECISIONS.md](../../DECISIONS.md) | 记录离线发布基线和 3.12 最近记录查询的取舍，明确 session 由确认写入创建，标识 v1 JSONL 及在线 eval 的历史语境。 |
| [docs/handover/ROADMAP.md](ROADMAP.md) | 收口 P0、P1 的旧状态，保留原验收范围并链接当前报告。 |
| [docs/v2-requirements.md](../v2-requirements.md) | 更正 v1 已打 tag 的旧陈述，以 S8 收尾和历史快照提交标识 v1。 |
| [docs/handover/DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md) | 记录本次命令、结果、发布卫生和待审处置。 |

## 全量回归命令与结果

在仓库根目录使用 `.venv/bin/python`（Python 3.12.3）。PostgreSQL 为 16.15，`DATABASE_URL`
由环境注入。前端命令在 `frontend/` 下运行，使用 Node.js 24.22.1、npm 10.9.4 和
现有 lockfile 对应的依赖。浏览器使用 Playwright 1.65.2 的本地 Chromium 及 Pillow 13.0.0。
需要准备浏览器时，可运行 `python -m pip install playwright pillow` 和
`python -m playwright install chromium --only-shell`。两项 HTTP/浏览器验收的代理排除配置
只作用于该进程。

以下表格中的 `python` 指 `.venv/bin/python`。`$RC_EVIDENCE` 是本机临时证据目录
`/tmp/vibirding-rc.T2EfFRpo`，含日志及补充验收用的临时脚本。

| 验收 | 命令 | 结果 |
| --- | --- | --- |
| 依赖一致性 | `python -m pip check` | 通过，无缺失或版本冲突。 |
| 开发库迁移版本 | `python -m alembic current`、`python -m alembic heads` | 均为 `0003 (head)`。 |
| 独立空库迁移往返 | `python "$RC_EVIDENCE/check_empty_db.py"`，顺次执行 `alembic heads`、`upgrade head`、`current`、`downgrade base`、`current`、`upgrade head`、`current` | 通过。以 `template0` 创建一次性空库，原应用角色执行迁移。空库无表，两次升级均到 `0003`，回退清除全部业务表，重升后四张业务表均为空。一次性空库已删除。 |
| 迁移与 ORM | `python scripts/check_v2_db.py` | 24/24，验证列、约束、UUID/JSONB、外键和回退。 |
| v1 S1 | `python scripts/check_s1.py` | 28/28。 |
| v1 S3 | `python scripts/check_s3.py` | 19/19。 |
| v1 S4 | `python scripts/check_s4.py`，再以 `HHO_API_KEY=offline-test-key python scripts/check_s4.py` 复跑 | 首跑 21/30，9 项在缺少凭证的前置校验退出。占位值复跑 30/30，所有 HTTP 仍由脚本内桩接管。 |
| v1 S5 | `python scripts/check_s5.py` | 38/38，PostgreSQL Log 兼容性。 |
| v1 S6 | `python scripts/check_s6.py` | 24/24。 |
| 2.1 文本拆分 | `python scripts/check_v2_text_split.py` | 29/29。 |
| 2.2 照片预处理 | `python scripts/check_v2_photo_preprocess.py` | 26/26。 |
| 2.3 名录及匹配 | `python scripts/check_v2_taxonomy_matching.py` | 36/36，eBird HTTP 桩、样例导入、稳定 ID、歧义、配对 dry-run 和输入不变性。 |
| 名录导入入口 | `PYTHONPATH=. python "$RC_EVIDENCE/check_taxonomy_import.py"` | 通过。调用现有导入脚本的 `main()`，用本地 eBird 响应样例及临时 schema 连续导入两次。只写一条 species，UUID 不变，其余业务表无写入。 |
| 2.4 批量确认 | `python scripts/check_v2_batch_write.py` | 35/35。 |
| 2.5 未匹配照片 | `python scripts/check_v2_unmatched_photos.py` | 30/30。 |
| 3.1 媒体 API | `python scripts/check_v2_media_api.py` | 33/33，含本地媒体校验、去重与失败路径的临时文件清理。 |
| 3.2 解析 API | `python scripts/check_v2_parse_api.py` | 38/38。 |
| 3.3 写入 API | `python scripts/check_v2_observations_api.py` | 50/50。 |
| 3.4 读取 API | `python scripts/check_v2_observation_reads_api.py` | 42/42。 |
| 3.5 编辑 API | `python scripts/check_v2_observation_edit_api.py` | 30/30。 |
| 3.6 删除 API | `python scripts/check_v2_observation_delete_api.py` | 28/28，删除记录后保留批次和媒体。 |
| 3.7 物种查询 API | `python scripts/check_v2_species_api.py` | 21/21。 |
| 3.8 API 生命周期 | `NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost python scripts/check_v2_api_acceptance.py` | 37/37，真实 Uvicorn HTTP、OpenAPI 八项方法/路径、上传到删除及清理。 |
| 3.12 浏览器验收 | `NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost python scripts/check_v2_frontend_acceptance.py` | Chromium 1024、736、360px 均通过，见下表。 |
| 确认重复点击与断开响应 | `NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost PYTHONPATH=. python "$RC_EVIDENCE/check_confirm_response.py"` | 360px 真浏览器，首笔真实 POST 提交后暂扣响应。pending 重复点击及随后断开响应均保持 1 次 POST、1 条观测和 1 个批次，页面有错误提示。再次手动确认使三项各增至 2，复现 P2 已知限制。 |
| v1 固定离线 eval | `python evals/run_evals.py` | 13/13（100%）。用独立 `TMPDIR` 复跑同为 13/13，退出后目录为空。 |
| v2 固定离线 eval | `python evals/run_v2_evals.py` | 6/6，开发库和临时 schema 清理检查通过。 |
| 前端测试 | `npm run test` | 25/25，2 个测试文件。 |
| 前端类型检查 | `npm run typecheck` | 通过。 |
| 前端 lint | `npm run lint` | 通过。 |
| 前端构建 | `npm run build` | 通过，Vite 8.2.2 生成 `frontend/dist/`。 |

## 3.12 验收命令与结果

浏览器每档使用真实 Chromium、Vite 代理、Uvicorn、独立 PostgreSQL schema 和媒体目录。
两页均覆盖关键控件可达、可见焦点和无页面级横向溢出。

| 视口 | 记一笔 | 观察记录 | 隔离资源清理 |
| --- | --- | --- | --- |
| 1024 × 900 | 通过 | 通过 | 通过 |
| 736 × 900 | 通过 | 通过 | 通过 |
| 360 × 900 | 通过 | 通过，含触控详情开关 | 通过 |

- 输入页覆盖纯文本、纯照片、图文混合、上传失败重试、预览编辑、照片改派、确认前后数据库行数、部分成功和最近记录的只读 GET。
- 管理页覆盖记录读回、筛选、原图、名录联想编辑和二次确认删除。检查 Tab、Shift+Tab、Escape、弹层初始焦点及关闭后焦点回归，确认删除后媒体和批次保留。
- 前端组件回归覆盖上传重试使旧预览失效、详情加载期间列表刷新失败可恢复、编辑与删除固定绑定打开时的记录，以及 pending 时重复点击只发一次请求。

3.12 的历史复现基线为 4 failed / 15 passed，四项失败分别对应上传重试旧预览、列表刷新失败下的
详情加载、编辑目标和删除目标。实现提交修复后为 25/25，本轮在合并提交重现了通过结果。

## 发布卫生与 v1 血缘

| 检查 | 命令与结果 |
| --- | --- |
| 本地与远端 | `git rev-parse HEAD origin/v2` 与 `git ls-remote origin refs/heads/v2 'refs/tags/*'` 均确认远端 v2 为 `622401d`。 |
| 前一版 tag | `git tag --list` 为空，`git ls-remote` 也未返回 tags。当前没有 `v1.0` 引用。 |
| v1 发布提交 | [v1 快照](../SNAPSHOT-v1.md) 对应 `333efef40b217c2e6c51b3a09cfa34983dad9ee0`。功能收尾为 `1451830648ba103a102e6790fa29ac5f005626fa`。`git show --stat 333efef` 显示快照提交只修改 README。两次 `git merge-base --is-ancestor` 确认 `1451830 → 333efef → 622401d`。 |
| 历史路径与内容 | 用 `git log --all --full-history` 查敏感路径及媒体、trace、数据库常见扩展。`python "$RC_EVIDENCE/audit_secrets.py"` 扫描 `git rev-list --objects --all` 的 372 个可达 blob，检查令牌格式、密钥赋值、私钥、带凭证 URL 和常见媒体/数据库文件头。命中均核实为本地 Compose 默认连接样例或测试占位值。仅两个 `.env.example` 有配置模板路径，未发现真实密钥、媒体、trace 或数据目录。 |
| 工作区与索引 | `git status --short --ignored`、`git ls-files --cached -i --exclude-standard` 与工作区路径检查无本地 `.env`、敏感文件、媒体、trace 或数据目录。构建产物、依赖与缓存均已忽略。内容扫描覆盖跟踪及未忽略文件和前端构建产物。 |
| ignore 规则 | `git check-ignore -v --no-index` 验证根目录及前端的 `.env`、环境覆盖文件、`data/traces/`、`media/`、`testmat/`、`*.log` 被屏蔽，两个模板被保留。独立于这些目录的图片、`traces/`、`standalone.pem` 和 `credentials.json` 无通用规则，本轮未发现此类文件。 |
| 变更检查 | `git diff --check` 通过，工作区仅有上表所列文档改动，索引为空。 |

## 未覆盖要求与遗留项

下表的“延后”是候选处置，供 Muse 和用户决定发布取舍。

| 条目 | 处置 | 证据与理由 |
| --- | --- | --- |
| 输入页普通历史查询 | 完成架构 §8.3 的明确句式。其余自由措辞本版不做。 | 浏览器验证“最近 2 条记录”只发一次列表 GET；组件测试覆盖错误恢复、边界和非匹配输入。v2 需求示例中的长句不在当前匹配范围内。 |
| 顶部品牌标识与帮助入口（架构 §8.2） | 建议延后，待 Muse 确认规格差异。 | 实现使用 `V.` 标识和静态版本徽标；规格写有鸟形标识和轻量帮助/项目信息入口。双页导航已通过本轮验收。 |
| 视觉规格逐项验收（架构 §8.1、§8.5、§8.7） | 建议延后逐项视觉验收。 | 三视口已验证布局、关键控件与焦点。各字号、点击尺寸、长文本遮挡、品牌形态和设计 token 未逐项测量，也未在其他浏览器或物理设备上复验。 |
| 确认请求响应丢失、超时与重试幂等 | 已验证 pending 防重和断开响应后不自动重试。幂等设计留在 P2。 | 360px 补测复现手动重试新增第二条纯文本记录及批次。客户端会提示，响应丢失后应先查记录。此次用断开响应模拟传输失败。PATCH 行锁已验证，跨编辑版本冲突检测本版未实现。 |
| 名录导入 dry-run 选项 | 现有导入入口的离线路径已验收。CLI dry-run 本版不做。 | 脚本只有在线导入入口，本轮把外部响应替换为样例并限定写入临时 schema。配对 dry-run 有独立离线测试。 |
| 孤儿媒体清理 dry-run | 建议延后至 P2 的运行数据维护。 | 仓库无独立清理脚本。上传失败的临时文件清理与删除后的引用保护均已验证。跨存储中断留下的孤儿文件仍可能需要维护。 |
| S4 零环境变量自检 | 建议后续修正测试夹具。 | 空凭证首跑 21/30，临时占位值复跑 30/30。自检声明无需 API key，当前脚本仍会走非空凭证校验。 |
| Git 忽略范围 | 项目标准运行路径完成核查。独立路径的补充规则由 Muse 决定。 | 保留现有 ignore 规则。路径约定外的媒体、凭据或 trace 仍需审查。 |
| 真实 provider、领域质量与环境 | 复跑本轮不做。 | 3.12 的在线冒烟据工单已由 Muse 完成。本轮开发库起始无真实名录，离线名录由样例覆盖。历史 v1 在线 11/13 仅见 S7 记录。v2 Web 的季节分布核验、识别缓存、真实识别准确率评估按 P2 候选另议。 |
| Docker 启动与交付环境 | Compose 启动、跨机安装复验和生产部署留待相应环境与授权。 | 本轮连接现成的本地 PostgreSQL 16.15。Compose 的本地默认配置已核对，验收覆盖 FastAPI 与 Vite 的本地链路。 |
| 已定范围外能力 | 本版不做。 | 旧 JSONL 数据迁移、认证与多用户、跨提交上下文、异步/取消/流式、物种统计和按种浏览照片均在既定范围外。 |

## 清理与下一行动

开发库的 observations、species、sessions、photos 在复验前后均为 0，保留 `0003`。
验收创建的 schema、空库、媒体目录、trace 和服务进程均已清理。S1 自检删除了其 trace 文件，
随后用 `rmdir data/traces data` 清掉本轮创建的空目录。系统 `/tmp` 有 7 个早于本轮的历史
eval 目录，保留原状。证据日志留在独立临时目录，项目工作区只保留文档差异。

Muse 审查工作区和遗留项，决定是否需要单独修复切片，并统一提交已审核的候选文档。
由用户确认最终提交 SHA 和 `v2.0` tag 及后续发布动作。
