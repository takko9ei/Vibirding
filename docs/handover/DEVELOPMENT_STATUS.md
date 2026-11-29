# Vibirding 开发状态与发布候选报告

v2 遗留项收尾复验于 2026-11-29 UTC 完成，工作区待 Muse 审查和提交。切片状态以
[架构 §10](../architecture.md#10-唯一权威实施计划) 为准，既有测试历史见 [STATUS.md](../STATUS.md)。

## 发布基线

| 字段 | 结果 |
| --- | --- |
| 工作区 | `/home/hatch/workspace/Vibirding`，分支 `codex/v2-wrapup`。 |
| 当前 HEAD 与标记 | `5ac62b3`（`v2.0`），基于 PR #1 合并提交 `622401d`。 |
| 交付范围 | W1–W7 实现、回归与文档。Web 验收使用真实本地 PostgreSQL、Uvicorn、Vite 和 Chromium，外部 provider 使用离线替身和样例。 |
| 审查 | 所有改动保存在工作区，由 Muse 审查和提交。 |

3.12 实现提交为 `3f3d17c`，PR #1 合并提交的另一父提交为 3.11 的 `c5d3dbc`。

## 第 4 步历史文档同步

| 文件 | 第 4 步同步 |
| --- | --- |
| [README.md](../../README.md) | 更新 Web 批量记账、管理、最近记录查询和本地启动方式，标明 CLI 单条能力、离线验收命令和历史在线成绩。 |
| [docs/STATUS.md](../STATUS.md) | 刷新分支与合并基线，记录第 4 步复验，保留既有切片与历史开发库证据。 |
| [docs/architecture.md](../architecture.md) | 同步当前阶段、迁移 head、已合并切片及发布闸口，修正需求文档的实际文件名。 |
| [DECISIONS.md](../../DECISIONS.md) | 记录离线发布基线和 3.12 最近记录查询的取舍，明确 session 由确认写入创建，标识 v1 JSONL 及在线 eval 的历史语境。 |
| [docs/handover/ROADMAP.md](ROADMAP.md) | 收口 P0、P1 的旧状态，保留原验收范围并链接当前报告。 |
| [docs/v2-requirements.md](../v2-requirements.md) | 更正 v1 已打 tag 的旧陈述，以 S8 收尾和历史快照提交标识 v1。 |
| [docs/handover/DEVELOPMENT_STATUS.md](DEVELOPMENT_STATUS.md) | 记录本次命令、结果、发布卫生和待审处置。 |

## 全量回归命令与结果

本轮使用 Python 3.12.3、PostgreSQL 16.15、Node.js 24.22.1、npm 10.9.4 和 Playwright
1.65.2 的本地 Chromium。以下 `python` 指仓库内 `.venv/bin/python`。前端 npm 命令在
`frontend/` 运行。两项本地服务验收均设置
`NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost`。浏览器环境可通过
`python -m pip install playwright pillow` 和 `python -m playwright install chromium --only-shell` 准备。

| 验收 | 复跑命令 | 本轮结果 |
| --- | --- | --- |
| 迁移、数据与 ORM | `python scripts/check_v2_db.py` | **31/31**。隔离 schema 覆盖带旧数据的 `0003 → 0004 → 0003 → 0004`，以及回退 base 后从空 schema 升到 head。 |
| API 总体 | `python scripts/check_v2_api_acceptance.py` | **47/47**。覆盖 OpenAPI、确认重放与并发、载荷冲突、部分成功、事务失败、编辑冲突和完整生命周期。 |
| 浏览器 | `python scripts/check_v2_frontend_acceptance.py` | **1024 / 736 / 360px 全通过**。每档含真实请求断开后重试和另一客户端更新引发的版本冲突。另测 851/850px、561/560px 的布局断点。 |
| React | `npm run test`、`npm run typecheck`、`npm run lint`、`npm run build` | **28/28**，3 个测试文件，类型检查、lint 和构建通过。 |
| 固定离线 eval | `python evals/run_evals.py`、`python evals/run_v2_evals.py` | **v1 13/13、v2 6/6**。v1 的开发库防污染检查直接查询行数，隔离用例继续用真实 Log 写入与读回。 |
| v1 自检 | `check_s1.py`、`check_s3.py`、`check_s4.py`、`check_s5.py`、`check_s6.py` | **139/139**（28、19、30、38、24）。S4 命令为 `env -i "$PWD/.venv/bin/python" "$PWD/scripts/check_s4.py"`。 |
| v2 领域 2.1–2.5 | `check_v2_text_split.py`、`check_v2_photo_preprocess.py`、`check_v2_taxonomy_matching.py`、`check_v2_batch_write.py`、`check_v2_unmatched_photos.py` | **163/163**（29、26、43、35、30），基线 156/156。 |
| API 分项 3.1–3.7 | `check_v2_media_api.py`、`check_v2_parse_api.py`、`check_v2_observations_api.py`、`check_v2_observation_reads_api.py`、`check_v2_observation_edit_api.py`、`check_v2_observation_delete_api.py`、`check_v2_species_api.py` | **245/245**（33、38、50、42、33、28、21），基线 242/242。 |
| 媒体清理 | `python scripts/check_v2_orphan_media.py` | **13/13**。文件系统与 PostgreSQL 均使用隔离夹具。 |
| Python 依赖 | `python -m pip check` | 通过。 |

上表仅列文件名的自检位于 `scripts/`，用 `python scripts/<文件名>` 运行。失败复现和最终
回归日志保存在本机 `/tmp/vibirding-wrapup.kGsbZp`。

## 视觉规格逐项对照

浏览器在输入、上传失败、混合草稿、部分成功、记录列表、详情、编辑、编辑冲突和删除弹层
等实际页面状态中测量。360px 启用 Chromium 触控模拟。

| 架构条款 | 可复跑断言 | 复现与处置 | 结果 |
| --- | --- | --- | --- |
| §8.1、§8.7 正文和输入 | 计算样式均至少 16 CSS px。 | 保留 16px 基础字号和继承，展示标题使用共享字体并提高字重。 | 三档通过 |
| §8.7 常用标签 | 导航、表单标签、步骤、照片状态、文件名、来源和结果标记等至少 14 CSS px。 | 步骤、来源和详情标记原为 12px，上传说明约 13.33px，多个状态和按钮为 12.8px。均提高到至少 14px。 | 三档通过 |
| §8.1 移动点击区域 | 可见按钮、链接和输入的宽、高均至少 44 CSS px。 | 品牌链接原高 40px，照片重试和移除高 36px，草稿输入和照片归属约 42.38px。统一放大。 | 360px、560px 断点通过 |
| §8.1 边框、圆角和硬阴影 | 主要容器和按钮边框 2–3px，圆角 10–16px，无模糊右下阴影。 | 宽屏大容器原圆角 18px，调整到 16px。 | 三档通过 |
| §8.1、§8.7 语义色与 token | CSSOM 检查颜色、边框、圆角、阴影、间距、字体、焦点环和容器宽度引用共享变量。 | 主操作由珊瑚红调为黄色，记录选中态使用青绿并保留边框与文字。背景、提示和遮罩颜色集中到共享变量。 | 三档通过 |
| §8.2、§8.5 响应式 | 宽屏输入 40/60、记录 65/35（±2 个百分点），平板堆叠与筛选两列，窄屏一列、全宽详情与底部操作，顶部换行。 | 851px 时记录区原为约 61/39，去掉详情列的固定下限。 | 三档及断点通过 |
| §8.5 长文本与可达性 | 长中文和无空格字符串的文字矩形在所属容器内，检查草稿来源避免重叠；页面无横向溢出，关键操作可点可聚焦。 | 长物种名、地点和文件名原会截断或撑出容器，改为容器内换行。覆盖草稿、媒体卡片、列表、详情备注和删除弹层。 | 三档通过 |
| §8.1、§8.5 键盘与触控 | Tab、Shift+Tab、Escape、可见焦点、关闭后焦点回归，以及触控打开详情和帮助。 | 用现有真实流程验收并加入帮助与冲突弹层覆盖。 | 三档通过，360px 触控模拟通过 |

其他浏览器与物理设备本机未覆盖。

## 第 4 步历史回归命令与结果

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

以下为 `v2.0` 发布前的历史验收记录。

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

以下为第 4 步打标前的历史检查。其分支和 tag 状态以当时为准。

| 检查 | 命令与结果 |
| --- | --- |
| 本地与远端 | `git rev-parse HEAD origin/v2` 与 `git ls-remote origin refs/heads/v2 'refs/tags/*'` 均确认远端 v2 为 `622401d`。 |
| 前一版 tag | `git tag --list` 为空，`git ls-remote` 也未返回 tags。当前没有 `v1.0` 引用。 |
| v1 发布提交 | [v1 快照](../SNAPSHOT-v1.md) 对应 `333efef40b217c2e6c51b3a09cfa34983dad9ee0`。功能收尾为 `1451830648ba103a102e6790fa29ac5f005626fa`。`git show --stat 333efef` 显示快照提交只修改 README。两次 `git merge-base --is-ancestor` 确认 `1451830 → 333efef → 622401d`。 |
| 历史路径与内容 | 用 `git log --all --full-history` 查敏感路径及媒体、trace、数据库常见扩展。`python "$RC_EVIDENCE/audit_secrets.py"` 扫描 `git rev-list --objects --all` 的 372 个可达 blob，检查令牌格式、密钥赋值、私钥、带凭证 URL 和常见媒体/数据库文件头。命中均核实为本地 Compose 默认连接样例或测试占位值。仅两个 `.env.example` 有配置模板路径，未发现真实密钥、媒体、trace 或数据目录。 |
| 工作区与索引 | `git status --short --ignored`、`git ls-files --cached -i --exclude-standard` 与工作区路径检查无本地 `.env`、敏感文件、媒体、trace 或数据目录。构建产物、依赖与缓存均已忽略。内容扫描覆盖跟踪及未忽略文件和前端构建产物。 |
| ignore 规则 | `git check-ignore -v --no-index` 验证根目录及前端的 `.env`、环境覆盖文件、`data/traces/`、`media/`、`testmat/`、`*.log` 被屏蔽，两个模板被保留。基线已有 `traces/` 和 `*.pem` 规则，独立于运行目录的图片和 `credentials.json` 当时没有专门规则。 |
| 变更检查 | `git diff --check` 通过，工作区仅有上表所列文档改动，索引为空。 |

## 未覆盖要求与遗留项

下表记录 W1–W7 本轮处置，其余条目保留原发布范围和性质。

| 条目 | 处置 | 证据与理由 |
| --- | --- | --- |
| 输入页普通历史查询 | 完成架构 §8.3 的明确句式。其余自由措辞本版不做。 | 浏览器验证“最近 2 条记录”只发一次列表 GET；组件测试覆盖错误恢复、边界和非匹配输入。v2 需求示例中的长句不在当前匹配范围内。 |
| W1 顶部品牌标识与帮助入口（§8.2） | 已处置。鸟形标识为内联 SVG，「帮助」打开共享 Modal。 | 组件和浏览器先复现旧标识无 SVG，后在三档验证两页导航、项目简介、版本、存储与外部解析说明、关闭及焦点回归。 |
| W2 视觉规格逐项验收（§8.1、§8.5、§8.7） | 已处置。可复跑浏览器检查及发现项见上表。 | 三档 Chromium 通过。其他浏览器和物理设备属于本机未覆盖的复验环境。 |
| W3 确认请求响应丢失、超时与重试幂等 | 已处置。UUID 令牌与原结果随批次保存，重试复用请求快照。 | 旧 API 拒绝令牌。真实 Chromium 在提交后丢弃首个响应，再发同令牌仍只有 1 条观测和 1 个批次。API 验证不同令牌正常写入、同令牌不同载荷 409、并发与回滚。 |
| W3 编辑版本冲突 | 已处置。详情返回版本，PATCH 必填版本，并在行锁内核对和递增。 | 旧 API 拒绝版本字段。组件、真实 HTTP 及三档 Chromium 验证旧版本 409、保留已提交更新、提示「记录已更新，请刷新」和刷新后可重新编辑。 |
| W4 名录导入 dry-run 选项 | 已处置。增加 `--dry-run`，共用解析、校验和清理，只读计数。 | 旧入口忽略参数并写库。新入口在空临时 schema 报新增 2 且行数为 0，混合样例分别报新增、更新、跳过各 1，重复正式导入保持 UUID。 |
| W5 孤儿媒体清理 dry-run | 已处置。新增默认只读的清理入口，显式 `--apply` 删除。 | 原入口缺失。隔离测试确认 24 小时宽限期、引用保护、根目录边界、符号链接和特殊文件跳过、上传与清理互斥及重复执行。 |
| W6 S4 零环境变量自检 | 已处置。凭证占位只在 HTTP 桩作用域使用，运行时凭证校验路径保留。 | `env -i` 初跑 21/30，修复后 30/30。缺凭证用例仍断言网络前拒绝。 |
| W7 Git 忽略范围 | 已处置。增加任意层级的 `credentials.json` 和 `credentials-*.json` 规则。 | 旧规则没有命中。新规则命中根目录和嵌套路径，`credentials.json.example` 等反例仍可跟踪，`git ls-files --cached -i --exclude-standard` 为空。路径约定外的媒体、凭据或 trace 仍需审查。 |
| 真实 provider、领域质量与环境 | 复跑本轮不做。 | 3.12 的在线冒烟据工单已由 Muse 完成。本轮开发库起始无真实名录，离线名录由样例覆盖。历史 v1 在线 11/13 仅见 S7 记录。v2 Web 的季节分布核验、识别缓存、真实识别准确率评估按 P2 候选另议。 |
| Docker 启动与交付环境 | Compose 启动、跨机安装复验和生产部署留待相应环境与授权。 | 本轮连接现成的本地 PostgreSQL 16.15。Compose 的本地默认配置已核对，验收覆盖 FastAPI 与 Vite 的本地链路。 |
| 已定范围外能力 | 本版不做。 | 旧 JSONL 数据迁移、认证与多用户、跨提交上下文、异步/取消/流式、物种统计和按种浏览照片均在既定范围外。 |

## 迁移与清理

`0004` 为旧观测初始化版本 1，给批次增加可空的唯一令牌、请求摘要和结果快照。回退
`0003` 会移除这些元数据，业务行及关联保留。启动本轮代码前运行 `python -m alembic upgrade head`。
开发库复验前后为 `0003`，四张业务表行数均为 0。迁移及写入验收使用隔离 schema。

验收的 schema、媒体目录、trace 和本地服务进程已清理，证据日志留在本机临时目录。Muse
审查工作区变更和离线复验证据后提交。
