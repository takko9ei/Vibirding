# Vibirding v3 工程审计与切片计划

工单 A · 2026-11-29 UTC · 执行 Codex · 审查与提交 Muse

审计对象为 `codex/v3-audit` 的 `22253605ae8a1fb554a5e61914d95b0270c36835`，本地 `v2.0.1` 注解 tag 解引用到同一提交。本文件提出 B–E 的实施顺序和验收门槛。Muse 审定后，开工切片先进入 [架构实施表](../architecture.md#10-唯一权威实施计划)。代码行号以该提交为准。已阅读根 `AGENTS.md`、架构、v2 需求、既有交接目录的六份文档及相关状态与历史记录。

## 1. 基线复现

### 1.1 环境与隔离

- 检查起点的 `git status --short --branch` 为干净的 `codex/v3-audit`。`git rev-parse 'v2.0.1^{commit}'` 与 HEAD 相同。`git show --stat 2225360` 显示 W1–W7 的既有改动，`origin/v2` 本地跟踪引用同 SHA。
- Ubuntu 24.04.5 LTS，仓库虚拟环境 Python 3.12.3，Node 24.22.1，npm 10.9.4；Playwright 1.65.2 实际启动 Chromium 159.0.8154.6，Pillow 13.0.0。Python `requirements.txt:1–13` 多为无约束或区间，未锁定解析结果。实跑 Pydantic 2.14.4、SQLAlchemy 2.1.9、Alembic 1.20.1、psycopg 3.3.9、FastAPI 0.165.0、Uvicorn 0.55.0、OpenAI SDK 3.60.0、httpx 0.29.0、httpx2 2.16.2。
- 前端有 npm lockfile v3（`frontend/package-lock.json:4`）。测试复用当前 checkout 的已装依赖，`npm ls --depth=0` 退出 0，主要版本为 React 19.2.8、Vite 8.2.2、Vitest 5.0.0、TS 6.0.3、oxlint 1.81.0。用 `git archive HEAD` 的同内容副本和依赖副本运行 npm 与浏览器，避免在原 checkout 写入构建产物和缓存。此次未做跨机或干净依赖安装。
- `DATABASE_URL` 确有注入，首探针在当前执行环境收到本地端口 `127.0.0.1:5432` 拒绝，`ss -lnt` 无监听。为完成离线复跑，从 Ubuntu 已签名软件仓库下载 PG 16.15 包和所需库，仅解包到 `/var/tmp/vibirding-v3-pg.tVXXu4`，用一次性数据目录及仅监听 loopback 的 `55436` 端口完成测试。原注入连接的数据库状态未能直接核实；以下 current、业务计数和清理证据均属于这次一次性实例。
- 测试进程取消 DeepSeek、Gemini、懂鸟、eBird 密钥注入，根与前端均无实际 `.env`。HTTP/浏览器脚本设置 `NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost`。使用脚本内 `MockClient`、识别/名录桩、隔离 schema 与合成图片。证据目录为 `/tmp/vibirding-v3-audit.47XjKg`，每个脚本以不含扩展名的同名日志记录实际 stdout/stderr。浏览器拦截非测试同源请求。

### 1.2 实跑命令与结果

以下 `python` 指原 checkout 的 `.venv/bin/python`。后两列的旧值取自 [W1–W7 收尾报告](DEVELOPMENT_STATUS.md#全量回归命令与结果) 第 39–48 行。每条已列命令退出 0，包括分项脚本。S4 的命令使用仓库根的绝对解释器及脚本路径。

| 范围 | 命令 | 本轮结果 / 输出摘要 | 交接基线 |
| --- | --- | --- | --- |
| v1 固定 eval | `python evals/run_evals.py` | **13/13 (100.0%)** | 13/13 |
| v2 固定 eval | `python evals/run_v2_evals.py` | **6/6**，开发库与临时 schema 清理 PASS | 6/6 |
| DB 依赖 | `python -m pip check` | `No broken requirements found.` | 通过 |
| 迁移目标 | `python -m alembic heads` | `0004 (head)` | 0004，见报告 172–174 行 |
| 一次性实例初始化 | `python -m alembic upgrade head` | 空库依次执行 0001、0002、0003、0004 | 收尾说明要求 0004 |
| 一次性实例迁移版本 | `python -m alembic current` | `0004 (head)` | 旧开发库记为 0003 |
| ORM 和迁移 | `python scripts/check_v2_db.py` | **31/31**，实测旧数据 `0003 → 0004 → 0003 → 0004`，回退 base 后可再升 | 31/31 |
| 独立空库往返 | `createdb -T template0 <隔离库>`，依次 `python -m alembic upgrade head`、`python -m alembic current`、`python -m alembic downgrade base`、`python -m alembic current`、`python -m alembic upgrade head`、`python -m alembic current`，最后 `dropdb <隔离库>` | 两次到 **0004**，业务表数 **4 → 0 → 4**，四表重升后行数全 0，测试库已删除。日志 `empty-db-roundtrip.log`。 | 第 4 步历史往返目标 0003 |
| API 总验收 | `NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost python scripts/check_v2_api_acceptance.py` | **47/47**，真实 Uvicorn、OpenAPI、令牌重放/并发、部分成功和编辑冲突，验收进程及数据夹具已清理 | 47/47 |
| API 3.1 | `python scripts/check_v2_media_api.py` | **33/33** | 33/33 |
| API 3.2 | `python scripts/check_v2_parse_api.py` | **38/38** | 38/38 |
| API 3.3 | `python scripts/check_v2_observations_api.py` | **50/50** | 50/50 |
| API 3.4 | `python scripts/check_v2_observation_reads_api.py` | **42/42** | 42/42 |
| API 3.5 | `python scripts/check_v2_observation_edit_api.py` | **33/33** | 33/33 |
| API 3.6 | `python scripts/check_v2_observation_delete_api.py` | **28/28** | 28/28 |
| API 3.7 | `python scripts/check_v2_species_api.py` | **21/21** | 21/21 |
| React 测试 | `cd frontend && npm run test` | **28/28**，3 个文件 | 28/28，3 个文件 |
| TypeScript | `cd frontend && npm run typecheck` | `tsc -b` 通过 | 通过 |
| JS lint | `cd frontend && npm run lint` | `oxlint` 通过 | 通过 |
| 前端构建 | `cd frontend && npm run build` | `tsc -b` 与 Vite 8.2.2 通过，38 个模块转换，生成 `dist/index.html` 与 CSS/JS | 通过 |
| 浏览器 | `NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost python scripts/check_v2_frontend_acceptance.py` | **1024、736、360px 各 5 条 PASS 输出**，含帮助、两页、视觉规格和清理。各档含断开确认响应后重试和并发编辑，360px 触控模拟，按脚本第 314–322 行校验 851/850、561/560px 布局断点。 | 三档及断点通过 |
| 领域 2.1 | `python scripts/check_v2_text_split.py` | **29/29** | 29/29 |
| 领域 2.2 | `python scripts/check_v2_photo_preprocess.py` | **26/26** | 26/26 |
| 领域 2.3 | `python scripts/check_v2_taxonomy_matching.py` | **43/43**，有本地桩的名录进口/预演与稳定 ID | 43/43 |
| 领域 2.4 | `python scripts/check_v2_batch_write.py` | **35/35** | 35/35 |
| 领域 2.5 | `python scripts/check_v2_unmatched_photos.py` | **30/30** | 30/30 |
| v1 S1 | `python scripts/check_s1.py` | **28/28** | 28/28 |
| v1 S3 | `python scripts/check_s3.py` | **19/19** | 19/19 |
| v1 S4 | `env -i "$PWD/.venv/bin/python" "$PWD/scripts/check_s4.py"` | **30/30**，含缺密钥前置失败 | 30/30 |
| v1 S5 | `python scripts/check_s5.py` | **38/38** | 38/38 |
| v1 S6 | `python scripts/check_s6.py` | **24/24** | 24/24 |
| W5 媒体清理 | `python scripts/check_v2_orphan_media.py` | **13 个 PASS**，隔离文件与 DB，预演、互斥和重复执行通过 | 13/13 |
| W7 Git 忽略 | `git check-ignore -v --no-index .env frontend/.env media/check.jpg data/traces/check.jsonl credentials.json nested/credentials-test.json`、`git ls-files --cached -i --exclude-standard` | 六条预期规则命中，跟踪且忽略的清单为空 | 一致 |

分项合计为 API **245/245**、领域 **163/163**、v1 自检 **139/139**。测试前后分别读取一次性实例的服务端版本、`alembic_version`、四张表的计数、非系统 schema 清单，两份输出完全一致。观测、批次、照片、物种各 **0**，非系统且非 public 的 schema 为 **0**。测试临时目录只剩 Node 编译缓存，数据库验收和浏览器各自的清理断言通过。名录导入命令由领域脚本在本地替身下调用，媒体清理命令由专项脚本在隔离数据下调用。真实客户端手动冒烟、真实部署和物理手机属于另行验收范围。

### 1.3 文档差异

| 编号 | 文档记载 | 当前证据与处理 |
| --- | --- | --- |
| Δ1 | `PROJECT_HANDOVER.md:26`、`MUSE_BOOTSTRAP.md:7–10`、`ENVIRONMENT.md:3` 以 Windows 和 `3b1faa2` 为基线，称 3.11 待提交；`AGENT_WORKFLOW.md:14` 仍有接手 3.11 工作区的具体句子。 | 当前分支基于 `2225360`，3.11 `c5d3dbc` 已在历史中，3.12 `3f3d17c` 已随 `622401d` 合并。协作规则仍有效，这些任务指向旧阶段。 |
| Δ2 | `DEVELOPMENT_STATUS.md:3,8–17,176–177`、`docs/STATUS.md:8–11`、`architecture.md:18–22,1059–1088` 记 W1–W7 待 Muse 审查提交。 | `git show 2225360` 和解引用 tag 证明收尾已提交并标为 `v2.0.1`；本轮脚本实跑复现收尾数字。 |
| Δ3 | `ROADMAP.md:31–34` 仍保留 v2.0 候选及待打标说法。 | `git tag --list` 有 `v2.0`、`v2.0.1`，分别落在 `5ac62b3`、`2225360`。本地没有 v1 tag，v1 快照以 `333efef` 表示。 |
| Δ4 | `ENVIRONMENT.md:5–20` 以 Python 3.14.0、Node 24.11.1、npm 11.6.2 和迁移至 0003 为环境背景。`DEVELOPMENT_STATUS.md:174`、`docs/STATUS.md:47–48` 记原开发库 0003。 | 当前启动环境使用 §1.1 版本，注入端口拒绝，改用一次性实例实测 current/head 0004。旧开发库 0003 属历史记录，用户补充的开发库 0004 状态未由当前执行环境直接验证。 |
| Δ5 | `PROJECT_HANDOVER.md:21,56` 记输入页查询未实现。 | `frontend/src/pages/CapturePage.tsx:18–26,184–203` 识别指定「最近 N 条」并调列表 GET，本轮浏览器通过。自由问题在 D1。 |
| Δ6 | `PROJECT_HANDOVER.md:43`、`ROADMAP.md:41` 记确认无幂等键；`ROADMAP.md:44` 把只读清理报告列为候选。 | W3 已增加可选令牌、回放和 PATCH 版本；W5 已有默认预演。实测 API 47/47、编辑 33/33、三档浏览器和媒体清理 13/13。刷新后 React 内存快照消失，v3 跨端续办仍有缺口。 |
| Δ7 | 架构 §10 与收尾报告第 4 步历史栏含领域 156/156、API 总 37/37、前端 25/25、API 分项 242/242 和 DB 24/24 等旧数字。 | 这些是 `v2.0` 或更早阶段结果。当前全量数字与收尾报告第 39–48 行一致。S4 的 21/30 及假凭证复跑也属旧版本证据，本次空环境一次通过。 |
| Δ8 | `AGENTS.md:8` 用大写 `docs/V2-REQUIREMENTS.md`。需求 §5.2–5.3 早期文字提到 eBird 核验及未匹配图单列，交接第 57–59 行已提示。 | 实际路径 `docs/v2-requirements.md`。预览做本地名录、图文配对与照片草稿，不做季节核验。按架构 §7 和 `services/assembly.py:56–114`，可靠未匹配图已自动成可编辑草稿；`unmatched_photos` 为响应中的审计映射。 |
| Δ9 | `api/app.py:105` 的 OpenAPI `info.version` 为 2.0.0，交接曾以 P1 候选代表整体状态。 | Git 标签可区分 `v2.0` 和 `v2.0.1`，B1 需明确部署探针/构建标识对应的提交。旧 3.12 报告中超时后重新手动确认产生重复的结果属于 W3 修复前的复现。 |

## 2. 工程审计

### 2.1 规则重复与可复用归属

| 发现 | 文件与行号证据 | 建议归属 |
| --- | --- | --- |
| 观测筛选在 CLI 和 Web 重复。两边都对地点和展示物种做字面子串查询，日期都是文本比较。CLI 保留插入顺序及宽松 `start..end`，Web 限制数量并按时间戳、序号倒序。Web 的日期反转还在 UI 拦一次。 | `db/repository.py:50–107,457–471`、`services/observations.py:49–81`、`frontend/src/pages/ObservationsPage.tsx:41–50,150–160` | C1 只复用现有 repository 谓词，保留调用方校验、错误和顺序。接着由观测读服务拥有 Web、对话、经历及清单所需的类型化条件和查询语义。 |
| HTTP、服务和领域模型多次检查非空输入、重复媒体或草稿 ID。边界桩和直接服务调用绕过 HTTP，错误状态也有差异。解析产物的 ISO 日期校验另有一套，确认模型继承宽松字符串，PATCH 接受日期类型再写回字符串。 | `schemas.py:63–107,331–383,474–501`、`api/app.py:208–234`、`services/preview.py:42–53`、`services/batch.py:139–169,197–215`、`services/assembly.py:117–127`、`services/parse.py:43–100`、`services/observations.py:198–199` | 同语义的基本校验可共享，HTTP 仍负责 422 与请求形状，服务负责授权、存在性、快照和批次边界。CLI 老日期和空值语义留给兼容入口，迁移前单独检查历史数据。 |
| 物种有三种查询意图。解析用标准化名称解析唯一 ID 并报告歧义，搜索用 SQL 做名称相关度排序，观测列表只按已存展示值筛。这三处的结果不能互换。创建确认仅查 ID 存在，直接保存展示名，PATCH 则用 ID 回填规范中文名。两个前端表单也分别清空旧 ID。 | `services/taxonomy.py:158–184,205–282`、`db/repository.py:83–92,138–165,229–292`、`services/matching.py:26–100`、`services/batch.py:212–215`、`services/observations.py:207–224`、`frontend/src/components/DraftCard.tsx:57–66`、`frontend/src/components/EditObservationDialog.tsx:185–212` | 名录服务统一身份解析，保留搜索与歧义判断的不同语义。把「已确认规范物种」变成明确写入契约后，确认、编辑与统计才共享该规则。切勿把创建与 PATCH 的差异当作等价重构而静默改历史标签。 |
| Web 前后端各有 JPEG 和大小限制。前端检查 MIME、扩展名及大小，后端检查 MIME、大小和前三个字节，懂鸟入口再查本地文件、后缀与大小。两个 2 MiB 常量分别绑定本地保存和识别商能力。 | `frontend/src/pages/CapturePage.tsx:10–40`、`config.py:19–23,42–56`、`services/media.py:59–82,101–136`、`tools/bird_id.py:94–103,151–161` | 媒体服务权威定义原件允许格式、完整解码校验和字节限制。UI 提前反馈，识别适配器独立对转换后的派生件负责。先收真机样本再决定是否改变现状。 |
| 上传和读侧分别拼 `/media/<hash>.jpg`，清理又从哈希拼文件名。上传存绝对路径，parse 直接用数据库路径，展示由静态挂载根目录加哈希决定。迁移后可能出现「网页能看原图，但重新整理读到旧机路径」。 | `api/app.py:152–158,341–345`、`services/media.py:73–87`、`services/observations.py:150–170`、`services/preview.py:55–69`、`scripts/cleanup_orphan_media.py:92–99` | B4 给现有路径设计可移植恢复语义并验证换根目录；路径构造和读取归媒体存储边界。 |
| 直接插照片与按哈希 upsert 重复映射候选字段。旧原始响应格式化器再解析候选，仅 S4 调用。 | `db/repository.py:351–404`、`scripts/check_v2_batch_write.py:105–125`、`tools/bird_id.py:111–127,264–342`、`scripts/check_s4.py:45,157–172` | 上传以 `create_or_get` 为入口。夹具及格式化断言迁到当前公开接线后才考虑删旧入口；此项无前置依赖，搁置。 |

上表 Python 短路径均在 `vibirding/` 下。后文同样使用此前缀约定。

### 2.2 服务、事务与数据边界

- **API 与应用服务。** `api/app.py:83–111,349–358` 同时负责注入、建媒体目录、懒组装 providers、实例化读写服务。路由还做请求转换、错误映射和 URL 拼接（`api/app.py:126–158,171–234,240–323`）。`services/preview.py:42–69` 只读媒体元数据并调拆分/识别/匹配/组装。Web 与对话共用读服务、详情和 DTO。模型输出限于结构化意图。服务端校验候选条件，从库获取记录和数量，预览固定 UUID、版本和前后值，确认后才调用同一写服务。
- **事务分层。** Batches 自管外层事务、令牌抢占、照片行锁和逐条 savepoint；失败一条后仍可提交同批其余成功项。即使全部观测失败，已通过批次验证的媒体仍属原 session。PATCH 在行锁内比较版本并写入；DELETE 也加行锁，当前请求没有版本前置条件。CLI `Log` 单条提交。Repository 的 flush、局部 `session.get` 与业务服务的上下文各自明确，设计跨 memo 状态、观察和照片的操作时用同一事务，避免从一个写服务嵌套调用另一个会自行提交的写服务。证据为 `services/batch.py:68–137,171–224`、`db/repository.py:113–136,301–338,431–454`、`services/observations.py:179–245`、`memory/log.py:21–40`。
- **照片存储与归属。** 上传先落临时文件，再在共享维护锁内发布原件和写照片行。文件操作不随 PostgreSQL 回滚，DB 失败可能留文件；清理持排他锁，只处理过宽限期、无 DB 引用的文件。删除观测只解除 `photos.observation_id`，`photos.session_id` 与原件保留，后续确认仍会拒绝已认领媒体。把原始来源与当前归属分开建模后，管理页和对话才能复用同一关联服务并处理旧批次、移派及冲突。证据为 `services/media.py:59–99`、`services/batch.py:96–102,152–169,197–216`、`db/models.py:114–145`、`scripts/cleanup_orphan_media.py:23–71,92–99`。
- **前端工作区与导航。** `frontend/src/pages/CapturePage.tsx:66–80,184–268` 的输入、草稿与待确认请求快照是 React 内存状态。最近 N 条走只读 GET，同页结果没有通用结果跳转协议。管理页的筛选、选中和编辑目标也是页内状态，编辑/删除已固定到打开时的记录。对话结果、经历详情与清单入口需共享 URL 与列表筛选语义。证据为 `frontend/src/App.tsx:1–24`、`frontend/src/pages/ObservationsPage.tsx:41–67,98–142,171–213,289–314`。

### 2.3 逐文件调用者核查

分类按仓库内可证实入口。生产或有正式维护入口记「在用」，离线检查、测试夹具及已记录的手动冒烟记「验收专用」，仅自身定义或转出符号看不到消费者记「疑似无调用者」。文件可为在用而其中个别符号未被使用。CLI 的 `-m`、Uvicorn 工厂、包初始化、Alembic 导入和测试中的调用均计入。独立脚本没有 import 调用者属于正常模式，文档入口和本轮实际运行即为证据。仓库外调用未作推断。

复核方法是逐文件从 `git ls-files scripts vibirding` 枚举，再按模块名、入口标识、调用表达式与文档命令执行 `rg -n`，排除文件自身命中并检查导入后的实际调用。例如 `rg -n 'check_v2_observation_edit_api|ObservationEditService|update_observation\(' scripts vibirding evals migrations docs README.md`。无命中候选另查 `rg -n 'from (vibirding\.|\.\.?)(db|harness) import|import vibirding\.(db|harness)|_format_candidates|PhotoRepository|__version__' vibirding scripts evals migrations`。下表的简写保留可定位行号。

| `scripts/` 文件 | 分类及入口或调用者 |
| --- | --- |
| `check_s1.py` | 验收专用 · `docs/handover/DEVELOPMENT_STATUS.md:44`，自身入口 269 |
| `check_s3.py` | 验收专用 · 同上第 44 行， 自身入口 156 |
| `check_s4.py` | 验收专用 · 同上第 44 行的 `env -i`，自身入口 257 |
| `check_s5.py` | 验收专用 · 同上第 44 行，自身入口 213 |
| `check_s6.py` | 验收专用 · 同上第 44 行，自身入口 268 |
| `check_v2_api_acceptance.py` | 验收专用 · `README.md:221`、`docs/STATUS.md:375` |
| `check_v2_batch_write.py` | 验收专用 · `docs/STATUS.md:366`，自身入口 310 |
| `check_v2_db.py` | 验收专用 · `docs/handover/ENVIRONMENT.md:72`，自身入口 233 |
| `check_v2_frontend_acceptance.py` | 验收专用 · `docs/handover/DEVELOPMENT_STATUS.md:41`，自身入口 692 |
| `check_v2_media_api.py` | 验收专用 · `docs/STATUS.md:368`，自身入口 158 |
| `check_v2_observation_delete_api.py` | 验收专用 · `docs/STATUS.md:373`，第 76 行启动隔离夹具 |
| `check_v2_observation_edit_api.py` | 验收专用 · `docs/STATUS.md:372`，第 68 行启动隔离夹具 |
| `check_v2_observation_reads_api.py` | 验收专用 · `docs/STATUS.md:371`，自身入口 437 |
| `check_v2_observations_api.py` | 验收专用 · `docs/STATUS.md:370`，自身入口 453 |
| `check_v2_orphan_media.py` | 验收专用 · `docs/STATUS.md:380`，自身入口 127 |
| `check_v2_parse_api.py` | 验收专用 · `docs/STATUS.md:369`，自身入口 474 |
| `check_v2_photo_preprocess.py` | 验收专用 · `docs/STATUS.md:365`，自身入口 185 |
| `check_v2_species_api.py` | 验收专用 · `docs/STATUS.md:374`，第 85 行启动隔离夹具 |
| `check_v2_taxonomy_matching.py` | 验收专用 · `docs/STATUS.md:366`，自身入口 333 |
| `check_v2_text_split.py` | 验收专用 · `docs/STATUS.md:365`，自身入口 221 |
| `check_v2_unmatched_photos.py` | 验收专用 · `docs/STATUS.md:367`，自身入口 203 |
| `cleanup_orphan_media.py` | 在用 · 手动维护入口 `README.md:183`，`scripts/check_v2_orphan_media.py:21,28–35` 离线调用 |
| `db_test_support.py` | 验收专用 · `evals/run_evals.py:49`、`scripts/check_v2_frontend_acceptance.py:27,619` 等使用隔离夹具 |
| `import_ebird_taxonomy.py` | 在用 · 手动维护入口 `README.md:92,97`，`scripts/check_v2_taxonomy_matching.py:23,156–157` 离线调用 |
| `run_s2.py` | 验收专用 · `docs/STATUS.md:382`，手动 Gemini 冒烟，`scripts/run_s2.py:83,131`；无自动调用者 |
| `run_s6.py` | 验收专用 · `docs/STATUS.md:383`，手动 DeepSeek/失败演示，`scripts/run_s6.py:61–134`；无自动调用者 |

| `vibirding/` 文件 | 分类及调用者（表中 Python 短路径相对 `vibirding/`） |
| --- | --- |
| `__init__.py` | 在用 · 包标识，`__main__.py:8`、`cli.py:42–56` 触发加载 |
| `__main__.py` | 在用 · `README.md:264–276` 的 `python -m vibirding`，第 8–11 行转发 |
| `agent/__init__.py` | 在用 · 包标识，`cli.py:43–44` |
| `agent/loop.py` | 在用 · `cli.py:43,194–197`、`evals/run_evals.py:50` |
| `agent/prompt.py` | 在用 · `cli.py:44,174–180`、`evals/run_evals.py:51` |
| `api/__init__.py` | 在用 · 包标识，`README.md:104` 工厂入口、`scripts/check_v2_api_acceptance.py:27` |
| `api/app.py` | 在用 · `README.md:104` 的 Uvicorn 工厂、`scripts/check_v2_frontend_acceptance.py:28` |
| `cli.py` | 在用 · `__main__.py:8–11` |
| `config.py` | 在用 · `db/session.py:23`、`api/app.py:91`、`llm/deepseek_client.py:52–59` |
| `db/__init__.py` | 在用 · 作为 `migrations/env.py:15–16`、`api/app.py:22` 的包初始化；第 3–11 行转出符号疑似无源码消费者 |
| `db/models.py` | 在用 · `db/repository.py:21`、`migrations/env.py:15` |
| `db/repository.py` | 在用 · `memory/log.py:16,30,40`、`services/observations.py:10–15,66` |
| `db/session.py` | 在用 · `api/app.py:22,90`、`memory/log.py:17,25` |
| `harness/__init__.py` | 在用 · 包标识，`cli.py:45–47` |
| `harness/budget.py` | 在用 · `cli.py:45,196`、`agent/loop.py:65,80` |
| `harness/permissions.py` | 在用 · `cli.py:46,181`、`tools/registry.py:91–104` |
| `harness/trace.py` | 在用 · `cli.py:47,182–186`、`agent/loop.py:60` |
| `llm/__init__.py` | 在用 · 包标识，`api/app.py:23`、`cli.py:48` |
| `llm/client.py` | 验收专用 · `scripts/run_s2.py:35,83` 调备用 Gemini。按 AGENTS 保留 |
| `llm/deepseek_client.py` | 在用 · `api/app.py:349–358`、`cli.py:168–173` |
| `llm/mock.py` | 验收专用 · `evals/run_evals.py:57`、`evals/run_v2_evals.py:27`、`scripts/check_v2_frontend_acceptance.py:31,630` |
| `memory/__init__.py` | 在用 · 包标识，`cli.py:49`、`tools/log_write.py:23` |
| `memory/log.py` | 在用 · `tools/log_read.py:56–67`、`tools/log_write.py:85–100` |
| `schemas.py` | 在用 · `api/app.py:24–35`、`db/repository.py:13–20`、`agent/loop.py:24` |
| `services/__init__.py` | 在用 · 包标识，`api/app.py:36–71` |
| `services/assembly.py` | 在用 · `services/preview.py:10,53`、`api/app.py:357` |
| `services/batch.py` | 在用 · `api/app.py:98–100,208–219` |
| `services/matching.py` | 在用 · `services/assembly.py:24,43`、`api/app.py:351–357` |
| `services/media.py` | 在用 · `api/app.py:93–96,126–135`、`scripts/cleanup_orphan_media.py:21,94` |
| `services/observations.py` | 在用 · `api/app.py:101–103,248,270,292,317` |
| `services/parse.py` | 在用 · `services/preview.py:11,51–52`、`api/app.py:355–356` |
| `services/preview.py` | 在用 · `api/app.py:173,353` |
| `services/taxonomy.py` | 在用 · `services/matching.py:17,44`、`api/app.py:104,334`、`scripts/import_ebird_taxonomy.py:18–36` |
| `tools/__init__.py` | 在用 · 包标识，`cli.py:52–56` |
| `tools/bird_id.py` | 在用 · `cli.py:121`、`api/app.py:356`，私有格式化器另见下文 |
| `tools/failures.py` | 在用 · `tools/bird_id.py:39,138`、`tools/range_check.py:28,88` |
| `tools/locations.py` | 在用 · `tools/range_check.py:29,98` |
| `tools/log_read.py` | 在用 · `cli.py:53,119`、`evals/run_evals.py:60` |
| `tools/log_write.py` | 在用 · `cli.py:54,120`、`evals/run_evals.py:61` |
| `tools/range_check.py` | 在用 · `cli.py:55,118`、`evals/run_evals.py:62` |
| `tools/registry.py` | 在用 · `cli.py:56,116–123`、`agent/loop.py:98` |

疑似无调用者的独立文件为零。`db/__init__.py:3–11` 的包级转出为疑似无调用者符号，仓内观测到的调用均从具体子模块导入。`PhotoRepository.add`（`db/repository.py:351–369`）仅被 `scripts/check_v2_batch_write.py:107` 的夹具直接调用。`_format_candidates`（`tools/bird_id.py:319–326`）只有 `scripts/check_s4.py:158–170` 在用，运行路径走第 147 行的结构化格式化。后两项属于验收专用残留，先把验收转到当前入口，再单片删减。快照列的 `run_s1.py`、`run_s3.py`、`run_s4.py`、`run_s5.py`、`run_deepseek.py` 已不在 HEAD，`git log --all -- <各路径>` 可追溯至 `af7d6e4` 等历史提交。

### 2.4 兼容代码与老数据

| 对象 | 行号证据 | 保留理由或移除条件 |
| --- | --- | --- |
| v1 单条 CLI、手动工具调用、写前确认和读取 | `__main__.py:8–11`、`cli.py:116–123,144–224`、`agent/loop.py:82–117`、`tools/registry.py:72–110`、`memory/log.py:21–40`、`schemas.py:63–81` | 项目显式兼容约束。CLI `--yes` 是该入口的显式单用户选择，Web/对话不得继承自动授权路径。保 v1 13/13。 |
| v1 日期文本、空字段、自由物种名及行级顺序 | `db/models.py:79–111`、`db/repository.py:30–70,457–494`、`tools/log_write.py:28–45`、`tools/log_read.py:26–35,60–76`、`migrations/versions/0001_create_observations.py:21–48` | 老观测允许缺 session、缺规范 ID、缺日期或非 ISO 值。带日期过滤时需定义非法/未知的去向。规范日期列或来源状态如需迁移，先作现有数据分布和可逆回填设计，禁用写入时间静默替代观测日期。 |
| 两份物种表示及媒体候选字段 | `db/models.py:88–98,125–132`、`db/repository.py:138–165,351–393`、`services/preview.py:42–53` | 原标签有证据和兼容用途。照片候选字段可用模型表示，但生产上传不传候选，解析读而不缓存；样例断言见 `scripts/check_v2_parse_api.py:459–468`。明确存储和保留策略后再整理字段。 |
| 老调用方未发确认令牌，老行缺回放快照 | `schemas.py:348–383`、`services/batch.py:74–94`、`db/repository.py:301–338`、`migrations/versions/0004_add_confirmation_and_edit_version.py:16–31` | 令牌对现有 v2 API 可空，仅提交令牌才去重。v3 memo 确认延续可重放设计；改变旧请求义务前先验证消费者。 |
| JSONL 痕迹与旧路径 | `memory/log.py:1–9,27–40`、`config.py:19–22`、`harness/trace.py:29–48`、`docs/v2-requirements.md:77–86` | 观测已完全用 PG；JSONL 仅运行轨迹，保留到同等诊断与 v1 验收可替代。历史快照中的观测 JSONL 路径是历史说明。根 `media/` 和绝对 `storage_path` 属在用旧部署约定，B4 验证换目录与既有路径兼容。 |
| Gemini 和两份手动冒烟 | `llm/client.py:35–72`、`config.py:99–102`、`scripts/run_s2.py:59–103`、`scripts/run_s6.py:61–134` | Gemini 明确保留为备用。S6 有离线替代，只有确定手动诊断价值可被替代时再单独评审删除。 |

### 2.5 配置、密钥和诊断

- **配置注入。** `config.py:15–23,25–56,59–102` 固定根目录、模型与 provider 参数，凭据从环境或根 `.env` 加载，已设置的环境优先。`db/session.py:21–37` 可显式注入连接与 session factory，`api/app.py:83–111` 可注入媒体根和离线上游，常规 Uvicorn 入口仍用固定媒体目录。Vite 的 `VITE_API_TARGET` 是开发代理地址，前端使用相对路径，生产要同时代理页面、API 与媒体。Compose 只启 PG，使用开发默认口令和 `5432:5432`。源码证据见 `docker-compose.yml:1–16`、`frontend/vite.config.ts:4–23`、`frontend/src/api/client.ts:28–54,63–113`、`.gitignore:23–39`。
- **Web 与数据库故障。** 静态首页 200 无法代表 DB 可用。工厂创建 engine 和目录，没有执行 DB 探针。代理失败应先看浏览器 Network、网关状态和服务进程。应用活着而读请求失败可用带最小超时的本地 DB 检查及迁移版本定位。应用当前没有专门的 live/ready 路由、请求关联 ID 或 DB 异常映射，连接/未预期约束异常可落为 Uvicorn 500 与 traceback。PATCH 的 409 和确认的 409 是正常业务冲突。证据为 `api/app.py:83–111,208–259,287–305`、`db/session.py:21–37`、`services/batch.py:120–126`。
- **模型与识别故障。** parse 502 可能是缺 DeepSeek 配置、连接、限流、认证或结构不合规；懒构造当前也让纯照片请求先初始化 DeepSeek。懂鸟失败多作为单图 warning 随 200 返回，成功 HTTP 不能代表每张图识别成功。eBird 导入和 CLI 分布是另外两条路径。部署诊断建议区分 parser 首次构造、模型请求、模型结构校验、识别上传/轮询及 DB；用本地桩验证分类，保留可给用户看的恢复信息。证据为 `api/app.py:171–192,349–358`、`llm/deepseek_client.py:43–84`、`services/parse.py:137–175,217–253`、`services/assembly.py:40–88`、`tools/bird_id.py:94–127,182–261`、`services/taxonomy.py:56–87`。
- **隐私和凭证风险。** CLI 显示原文、地点、附图路径；trace 原样记录工具入参并截取模型/工具输出，逐 run JSONL 没有项目内轮转或脱敏。Web 当前把模型异常文本直接拼进 502，贴 traceback、代理日志、浏览器 HAR 或备份清单也可能暴露私人详情。HTTP 默认请求行可含地点/物种查询词、记录 ID 或照片哈希；照片原件所带 EXIF 未移除，原始文件名在详情可见。密钥正常进 SDK 或 HTTP 头，源码没有直接打印真实 key 的调用。原样异常、调高 SDK/代理日志、错误配置或将凭证塞进自由文本都没有通用脱敏保障。备份包也包含原文与照片，不能按普通构建产物分发。证据为 `cli.py:68–85,182–214`、`agent/loop.py:67–75,92–125`、`harness/trace.py:29–48`、`llm/deepseek_client.py:60,79–84`、`api/app.py:179–183,240–254,341–345`、`services/observations.py:150–158`、`tools/bird_id.py:189–201,225–234`、`tools/range_check.py:137–155`。B3 验证日志只含阶段、结果类别、耗时及请求标识，使用合成敏感标记做泄漏断言。

### 2.6 模型与 v3 场景差距

| 资源 | 当前事实与证据 | v3 缺口 |
| --- | --- | --- |
| `observations` | UUID、唯一插入序号、时间戳、版本、展示名及可空日期/地点/物种 ID/session ID，raw_note/source/flags。列表默认 20、最多 100，按 `timestamp DESC, sequence_no DESC`，响应仅 `items`。见 `db/models.py:71–111`、`db/repository.py:72–107`、`api/app.py:236–259`、`schemas.py:413–472`。 | 组合筛选已有基础，需要可寻址的列表和详情、跨页游标、已确认物种语义、历史缺日期处理及与对话/经历共享查询。日期按观测日解释，稳定顺序由既有时间戳和序号负责。 |
| `sessions` / memo / 出行 | 每次确认创建一个批次，保留整篇原文、状态、令牌与结果。照片和观测可分别指向批次；纯备忘没有记录模型。原文通过已有观测详情可见，无独立的 session 浏览。如果批次零成功或旧观测全删，现有界面无法据其找回原文。见 `db/models.py:53–68,96–99,133–140`、`services/batch.py:79–103,135–137`、`services/observations.py:160–166,245–254`。 | 待整理 memo 独立持久化，含原文、时间/时区来源、修订和状态。先选择同趟出行如何关联多 memo 与多提交，再决定扩展 session。旧 session/无 session 观测需有明确迁移或保持路径，不能按日期地点擅自合并。 |
| `photos` | SHA-256 唯一，重复字节返回既有 ID。首次原名、MIME、大小及单 session/单 observation，可在确认前选择归属。原件无 EXIF 提取及变体模型。相同上传状态 200/201 在 API 有区分，但 UI 仅按 ID 去重提交，无明确重复提示。见 `db/models.py:114–140`、`services/media.py:64–99`、`api/app.py:152–159`、`frontend/src/api/client.ts:28–48,64–67`、`frontend/src/pages/CapturePage.tsx:56–64,108–155`。 | 批量回顾、重复辨识、已有记录挂图、解绑和错配纠正，需处理来自旧批次的照片，保留首次来源、原件与并发一致性，备份恢复可校验关联。 |
| `species` / 生涯清单 | 内部 UUID + 唯一来源键，eBird `category=species`、`zh_SIM`，按 `speciesCode` upsert 保留已存 UUID。自由标签或未映射仍可入库。`needs_confirmation` 是草稿字段，观测表无对应状态，确认整批也可保存带不确定 flags 的记录。见 `db/models.py:30–50,91–110`、`services/taxonomy.py:56–115,205–275`、`db/repository.py:138–165,176–215`、`schemas.py:84–107`。 | 用明确的已确认身份按规范 ID 去重，记录名录版本/导入来源，能追溯首见、最近和全部记录。缺日期与未确认身份是不同维度，应分别呈现统计口径和被排除原因。 |
| 整包迁移 | Alembic 管 schema，PG 与媒体分别持久化。W5 只识别/清理无引用文件。项目入口清单没有备份恢复，现有读路径依赖原机绝对路径。见 `migrations/env.py:26–61`、`docker-compose.yml:10–19`、`services/media.py:73–87`、`services/preview.py:55–69`、`scripts/cleanup_orphan_media.py:75–100`、`docs/STATUS.md:361–385`。 | 在同一一致性边界产出 DB、笔记、媒体及关联，版本与完整性清单，先以隔离目标验证恢复，校验哈希、缺失文件、关联、原文及换目录后重新解析。 |

## 3. 场景 → 需求与验收

五个演示按工单中依次给出的五个场景组织。R 描述交付行为，同行 T 给出可重复的前置、操作和预期。先用合成夹具在隔离库验证事实和写入边界，真实样本另见 S01–S03。

| 场景 / 功能域 | 需求 | 验收案例 | 现有能力与缺口 |
| --- | --- | --- | --- |
| 1 · 随手记 | **R-01** 手机快速保存未整理 memo，记录原文、保存时间和可恢复状态。 | **T-01** 空库、手机视口。输入含换行与「今天」的原文，只点保存，关闭再打开。原文逐字一致、列表显示待整理和保存时间，观测与确认批次数不变，模型和识别调用为零。 | v2 有文本输入和确认后批次原文。缺持久 memo、状态和快记入口。 |
| 1 · 跨设备继续 | **R-02** 同一身份在另一设备继续补文字与照片，显式处理并发修改。 | **T-02** A 保存 memo，B 独立浏览器会话读到并补整篇文字和两图。A 的旧版本尝试覆盖被拒，刷新后读到 B 的原文与照片，记录数仍为零。 | 有上传和观测版本字段。缺 memo 编辑版本、媒体草稿关系和跨端保存。 |
| 1 · 整理预览 | **R-03** 展示候选鸟种、日期/时段、地点、逐图归属、原文及来源和疑点。用户可编辑，保留原文与工作稿关系。 | **T-03** fixture 含相对日期、同处两种、一张不明图、两条同种候选。运行整理，核对候选由指定 fixture 给出，不明/歧义可见。编辑日期、地点和物种并移派一图，原文和判定来源可查，观测零新增。 | 有拆分、首候选、匹配和草稿编辑。缺 memo 时间锚、持久来源及更清晰候选/未决项的呈现。 |
| 1 · 确认入库 | **R-04** 明确确认后产生记录，保留来源，结果可重放并区分成功与失败。 | **T-04** 接 T-03，准备一条可写及一条服务端不可写的草稿。确认后截断响应，跨设备读已提交状态并用同令牌重试。期望同一批次、成功项只入库一次、失败仍可处理，之后能明确发起新确认。 | v2 有 savepoint、令牌和回放结果。缺与 memo 状态的一致提交、跨端恢复及失败续办边界。 |
| 2 · 组合筛选 | **R-05** 地点、观测日期范围、物种可组合筛，支持规范 ID 并解释旧自由标签。 | **T-05** 种入双地点、同展示名不同 ID、旧自由标签及缺/坏日期。组合筛选并清除筛选，断言交集、日期两端包含、规范 ID 不串种，自由标签模式保有既有兼容行为。 | 三字段字符串筛选已在 Web。缺规范 ID 入口、缺失值规则和可分享条件。 |
| 2 · 稳定翻页 | **R-06** 旧记录可一直翻到，返回列表时保留已应用条件和选中项。 | **T-06** 造 135 条符合条件的记录，多条同一时间戳，另有不匹配项。以每页 20 条遍历，135 个原始 ID 恰好一次，最旧记录可打开。翻页途中插入更新记录或删掉已读记录，后续不重复或跳过仍存在的旧项。更改条件使旧游标失效。 | 已有稳定排序/唯一序号。缺游标、跨页回退和覆盖 >100 的测试。 |
| 2 · 详情编辑删除 | **R-07** 编辑、删除固定为明确选中的 ID，结果深链可打开准确的详情。 | **T-07** A/B 同种同地，打开 A 深链后开始编辑，背景列表换选 B。只 A 改动。模拟并发 PATCH 得 409，旧表单不覆盖新值。删除弹层取消时完整保留，再确认仅删所示记录，媒体和来源仍可查。 | v2 有受限 PATCH、版本、二次确认。缺 URL 选中协议及列表/对话共用回跳。 |
| 2 / 4 · 两类事实查阅 | **R-08** 从经历看到「那次看到了什么」，从记录或按种索引看到「这只鸟何时何地见过」。 | **T-08** 两次同地出行、同种跨两地三日。打开其中一次经历只见其记录及去重物种；点物种回到全部命中，逐条核对日期地点及详情。未知日期标为未知。 | 现有列表和详情可读单次批次来源。缺出行聚合、跨经历回查及按 ID 查询。 |
| 3 · 上次去某地 | **R-09** 理解「上次去某地看到了哪些鸟」，显示地名、确定的出行和时间条件。 | **T-09** 同地两趟有不同物种，较早出行记录后来补录，另有同名难辨地点。发问并在歧义时选择地点/经历，返回按观测或经历日期判定的最近一次，所有物种和可点击 ID 来自该趟 DB 记录。 | 最近 N 条 regex 可直接 GET。缺基于出行/地点语义的自然语言查询。 |
| 3 · 去年秋天东京 | **R-10** 解析相对时段与地区，展示实际使用的日期区间和地理条件。 | **T-10** 冻结参考日期为 2026-11-29，采用 Q-07 确认的时区/秋季口径。如采用 9–11 月，夹具含 2025-09-01、11-30、12-01、同期间东京外、东京子地点及无日期项。查询后显示真实边界，按口径包含两端、正确排除外部记录，可打开命中详情。 | 有日期范围和地点字符串。缺时间锚、季节、地区包含关系和可核对条件。 |
| 3 · 家燕在哪里 | **R-11** 用 DB 物种 ID 查询何时何地见过家燕，展示条件、去重地点或明细及记录跳转。 | **T-11** 家燕含中文别名的同 ID 多地点记录，另有易混种、自由「家燕」及无记录名录项。查询只依据已确认/明确标注的记录，返回实际地点与日期，处理歧义和空结果。给模型桩伪造地点或 UUID，系统仅执行白名单条件，不将伪造事实呈现为命中。 | 有 taxonomy、列表、详情。缺结构化意图校验、可追溯结果和模型与数据权限分界。 |
| 3 · 对话改数量 | **R-12** 先定位记录，歧义先选，展示旧/新数量，明确确认后应用。 | **T-12** 两条同种同日记录，输入「把刚才的家燕改成 4 只」。选定前及展示预览后查 DB 始终未变。取消无写；再选定后确认只改目标。另一设备修改导致版本变化时，旧预览被拒并要求重看。 | PATCH 有行锁和版本。缺会话内目标选择、不可歧义的预览与确认凭据。 |
| 3 · 对话挂照片 | **R-13** 对话预览记录和具体媒体，明确确认后可关联照片。 | **T-13** 两条候选、一张未归属照片和一张已归属照片。选择目标后预览显示目前/将来归属，确认前无关系变更，确认后复用照片管理服务。已被另一客户端移动的媒体产生冲突，原件与初始来源仍保留。 | 有新批次内归属。缺既有观测挂图与共用变更预览。 |
| 4 · 一趟经历 | **R-14** 一趟出行可组织多篇 memo 和多批照片/提交，保留原始批次及追溯。 | **T-14** 按 Q-02 把两篇 memo、两批照片及其中各自确认的观测加入同趟出行。查看经历只聚合显式成员，逐一打开原文、照片及观测；同日其他经历和无 session 的旧观测仍能独立查。 | session 目前一提交一行。缺多子件的聚合和用户分配入口。 |
| 4 · 生涯清单 | **R-15** 仅按已确认规范物种 ID 去重，并可回查首见、最近、全部观测。 | **T-15** 两种规范物种和同一物种三种标签/别名，含较老日期后补录，按观测日期判定首见最近。清单为两种；点一物种回到其所有匹配 ID，日期并列顺序确定。 | 现有 UUID、名录、日期和详情。缺确认口径、聚合与钻取。 |
| 4 · 未知情况 | **R-16** 未确认、无法映射、无日期或非法日期的数据可见，分别解释对种数和时间统计的影响。 | **T-16** 造同 ID 的未确认记录、不可映射标签、已确认但缺日期、旧非法日期。按 Q-06 核定成员规则展示排除原因。建议的默认验收为仅确认身份计种，未知日期的确认种计种且出现在全部观测，未参与首见/最近。 | v2 有 flags、可空 ID 和字符串日期。缺确认状态、可靠的历史分类和解释视图。 |
| 5 · 批量加图 | **R-17** 从手机选择散落照片，逐张反馈，失败可重试，支持经样本确认的格式和大小。 | **T-17** 同批输入已选定支持的实机样本、超限文件和损坏文件，模拟中途断网。成功图保留、失败指明原因，重试只补失败且无双份原件，原始字节和记录关系可校验。 | v2 单图独立上传并可多选，只接受 JPEG ≤2 MiB。缺真实格式验证、生产上传限制一致性和媒体待关联入口。 |
| 5 · 关系管理 | **R-18** 图片能随新记录写入，也能挂已有记录、解除或修正错配，操作目标与原始来源可见。 | **T-18** 一张未归属、一张旧批次误派给 A。把二者关联到 B，再单独解绑一张。校验 A/B 详情、版本、关系、原批次、文件字节。用两个客户端同时移动同一媒体，只有符合前置状态的操作生效。 | v2 有确认前分配和删除时解除。缺既有关系操作、并发及媒体文件独立浏览。 |
| 5 · 重复反馈 | **R-19** 按选定口径明确提示重复并指出已有媒体及归属。 | **T-19** 同一 JPEG 两次、同名不同字节、同图压缩/改 EXIF 各一次。按 Q-05 规则分别断言一份原件复用、不同内容保留及近似项的提示口径；重复上传不隐式改变既有归属。 | v2 已有 SHA-256 和 200/201。缺 UX 提示及区分重新编码文件的产品定义。 |
| 5 · 迁移与恢复 | **R-20** 恢复数据库、原始笔记、照片原件和关联，可换机器、路径及版本一致性证据。 | **T-20** 有旧 session、无 session 记录、原文、未归属和已归属媒体。生成包后在异路径隔离实例恢复。校对各表、UUID、原文、照片哈希和关系，经 Web 打开原图并用离线识别重新整理。损坏/缺件/错误口令（如启用加密）应拒绝并告知，保留目标原状态。 | v2 有迁移、PG 卷、内容哈希及清理。缺一致导出、可移植路径、恢复校验和演练。 |
| 横向 · 同一 Web App | **R-21** 以授权测试地址验证桌面/手机/平板连接同一服务和数据。 | **T-21** 使用约定的私有访问入口。手机保存一条，另一设备可读回；静态资源、刷新深链、API、原件均同源，重启服务后数据仍在，未授权的 API、原图和页面入口均不可用。 | v2 是 localhost 的 Vite/Uvicorn 代理。缺生产构建服务方式、私有访问和持久运行配置。 |
| 横向 · 数据安全诊断 | **R-22** 可区分 Web、DB、模型、识别故障，日志不采集秘密和私人正文。 | **T-22** 在隔离环境分别停后端、停 DB、注入模型超时/结构错误和单图识别失败；核对用户可见状态、请求关联 ID、诊断阶段和恢复。扫描请求正文、原名、位置、媒体哈希、凭证哨兵值，诊断输出无命中。 | v2 有 HTTP 状态、单图 warnings、CLI trace。缺 readiness、错误分类和安全日志字段边界。 |

### 待用户决定

| 编号 | 背景 | 选项、影响与推荐 |
| --- | --- | --- |
| **Q-01** 离线记 memo | 场景要求跨端继续，离线需要本机持久队列，Web 的缓存/上传/私密数据风险提高。 | A 先交付联网快记，用真实掉线反馈定范围。B 本地仅正文并标未同步，增加服务端去重和冲突用例。C 还离线存原图，涉及存储配额、补传和设备丢失。推荐 A，E2 观察信号差的实测后另立范围。 |
| **Q-02** 出行怎么聚合 | 现有 session 是确认事务和重放单元，一趟可有多篇 memo、多个提交、未整理照片。 | A 独立经历聚合并显式关联 memo、确认 session/必要的媒体来源；旧批次语义可保留。B 扩展现有 session 为出行父项并有子批次类型，迁移和重放边界复杂。推荐 A，先画清一趟两 memo 两批图、旧孤立观测与未整理媒体的关联样例，再定外键及删除语义。 |
| **Q-03** 个人访问控制 | 目标同源跨端，现有 Web/API/媒体无应用认证。 | A 已授权私网或受身份保护的网关，核对所有路径和禁止旁路。B 应用内单账号登录，需会话、CSRF、恢复和秘密管理。推荐 A 用于本轮测试，按设备实测和网络可用性决定最终形态。购买域名、租机与公开发布另行决策。 |
| **Q-04** 备份包与加密 | 整包含可定位的笔记和原始照片，接收者需知道格式版本、完整性和口令保存方式。 | A PG 自定义格式 dump + 原件目录 + 版本化 manifest 封成一包，在可信加密磁盘内保留。B 同结构加文件级口令/密钥加密，适合跨机传输，需密钥恢复流程。推荐 B 用于便携包，选用成熟工具。先确认用户保管密钥与恢复副本的方式。 |
| **Q-05** 重复照片口径 | 当前去重只认原始字节 SHA-256，系统剪裁、重编码或改 EXIF 会改变哈希。 | A 先做精确重复提示和现有归属。B 给近似图候选，让用户判断，增加误判和算力成本。推荐 A，拿 S02 量化常见重复来源后再决定 B。 |
| **Q-06** 生涯清单的规范来源及历史身份 | v2 来源确定为本地导入 eBird，尚无名录版本治理，也无已确认身份字段。 | A v3 继续用声明版本的 eBird 及稳定内部 ID，对旧记录设置可复核的状态，合并/拆分有人工处理记录。B 支持可切换名录/跨名录映射，迁移与合并成本高。推荐 A。对旧有 ID 但身份待核查的记录先标记待复核，具体回填条件由样例验证后批准。 |
| **Q-07** 相对日期和地点解释 | 「去年秋天」「上次」「东京」涉及时区、日期边界、实际出行日期与地名层级。仓库现有 CLI 坐标表只覆盖少数地名。 | A 采用可见的个人时区与约定季节边界，由真实出行日期判定「上次」，地点以用户维护的名称/别名和地区映射匹配。B 对季节、同名地和未知地区总是追问，减少误查但交互更多。推荐 A（日本用户样例可提议 Asia/Tokyo、9–11 月），无唯一解释时追问。需用户用样本确认口径。 |

### 需要用户提供的样本和反馈

| 编号 | 阶段与输入 | 用来验证 |
| --- | --- | --- |
| **S-01** 真实 memo | C3 前提供脱敏的快记原文与回家整理版，可含多物种、相对日期、模糊数量、暧昧地点、缺字段，标注保存时的日期/时区。C5/D1 前补同地多趟与同趟多 memo 的预期关系，以及东京/家燕问题的预期命中。 | 快记速度、原文与修订保真、日期锚、来源/疑点、出行关系、意图条件和记录命中。离线夹具用人工标注替代真实 provider。 |
| **S-02** 手机照片 | D4 开工前提供经同意的原始样本及预期归属，记录机型、选图方式、扩展名/MIME、字节大小、方向/日期/GPS EXIF 有无。包含实拍 JPEG，以及手机实际产出的 HEIC/HEIF 或其他格式（如有）、大图、同图重编码/裁剪及同名不同图。样本留在授权测试环境。 | 支持格式/大小、方向显示、EXIF 隐私、进度与失败、重复口径，区分原件保存与识别派生件。 |
| **S-03** 真机操作 | B2 用手机/平板/电脑验证授权连通和同源。C3–C5 记录跨端快记、续填和旧记录查找；D4–D5 记录多选、失败重试和纠错；E2 做全流程及低信号体验回放。反馈含设备/浏览器、网络、动作、耗时和结果，截图先脱敏。 | 决定 Q-01 的离线范围，确认真实移动浏览器选图、上传体验、跨端一致性与防误改。 |

索引共 **22 条需求**（R-01–R-22）、**22 条验收**（T-01–T-22）、**7 条待决**（Q-01–Q-07）和 **3 类样本**（S-01–S-03）。场景 1 对应 R/T-01–04，场景 2 对应 05–08，场景 3 对应 09–13，场景 4 对应 08 和 14–16，场景 5 对应 17–20，部署和诊断对应 21–22。

## 4. 切片计划（阶段 B–E）

> 本节由 Muse 依据第 1–3 节审计结论补写（Codex 在审计末尾额度中断，基线与审计已完成并经 Muse 核对）。每片独立交付、独立验收；涉及接口或数据结构变更的片子，第一步都是先改 `docs/architecture.md` 并设计迁移。规模为粗粒度估计（S 小 / M 中 / L 大）。全部切片共同的回归门槛：v1 离线 eval 13/13、v2 固定 eval 6/6 不下降，相关分项自检全过，最终以当片更新后的总验收数字为准。

### 阶段 B · Docker 部署与数据安全

| 编号 | 目标与范围 | 验收与停止点 | 依赖 / 规模 / 风险 |
| --- | --- | --- | --- |
| **B1** 生产服务形态与 Compose 全栈 | 前端构建产物由应用同源提供（页面、API、媒体同一入口）；Compose 拉起应用 + PostgreSQL；空库首次启动自动迁移到 head；新增存活/就绪探针，就绪探针含 DB 检查与构建标识（提交 SHA）。不改业务行为。覆盖 R-21 的同源与持久部分。 | 隔离环境 `docker compose up` 后空库可打开双页并完成一轮离线整理→确认；停 DB 时就绪探针失败且页面给出可理解提示；重启服务后数据仍在。停止点：探针与启动日志可区分「应用未起 / DB 未就绪 / 迁移失败」。 | 无前置。M。本机无 Docker 时用已授权测试环境验证并记录环境差异。 |
| **B2** 访问控制 | 按 Q-03 定稿实现：未授权访问者对页面、API、媒体原件一律不可读不可写；授权方式与同源入口一致，媒体路径不得旁路。覆盖 R-21 的未授权部分。 | T-21 未授权断言全过：无凭证请求列表/详情/媒体/写接口分别得到 401/403 或网关拒绝；授权设备跨端读写正常。停止点：Q-03 未定稿不开工。 | 依赖 Q-03、B1。M。风险：静态媒体挂载绕过应用鉴权，需专项核查。 |
| **B3** 诊断与安全日志 | 请求关联 ID 贯穿 API；错误按 Web/DB/模型/识别四类归类并给用户可理解状态与恢复操作；日志字段白名单化，禁止记录原文正文、地点全文、媒体哈希与凭证。覆盖 R-22。 | T-22 全过，含合成敏感哨兵泄漏断言（日志与错误响应零命中）；四类故障在隔离环境可分别复现并正确归类。 | 依赖 B1。M。风险：既有 502 拼接模型异常文本的路径要逐条收口。 |
| **B4** 备份与恢复 | 先解决媒体路径可移植语义（审计 2.1：绝对路径换机失效），路径构造收归媒体存储边界；再做整包备份：PG dump + 媒体原件 + 版本化 manifest（计数、哈希、schema 版本），一键导出/恢复脚本，恢复前校验完整性。加密按 Q-04 定稿。覆盖 R-20。 | T-20 全过：异路径隔离实例恢复后表计数、UUID、原文、照片哈希与关联一致，Web 可打开原图；损坏/缺件包被拒绝且目标实例原状态不变。 | 依赖 B1；Q-04 影响加密部分可后置为 B4b。L。风险：备份与写入的一致性边界需用维护锁或停写窗口明确。 |

### 阶段 C · 记录、经历与列表

| 编号 | 目标与范围 | 验收与停止点 | 依赖 / 规模 / 风险 |
| --- | --- | --- | --- |
| **C1** 观测读服务收口（行为保持重构） | 审计 2.1：类型化查询条件（日期范围、地点、物种 ID/标签、分页游标语义）收归观测读服务；Web 列表先行切换，CLI 谓词只复用不改语义。单独提交，不混功能变更。 | 切换前后同一组筛选断言结果逐条一致；API 读分项与浏览器验收全过；v1/v2 eval 不降。 | 无前置，建议 B 阶段并行。M。风险：日期文本比较与旧自由标签语义不得静默改变。 |
| **C2** 列表强化 | 游标翻页（稳定遍历、插入/删除不重不漏、条件变更使游标失效）；组合筛选支持规范物种 ID 并解释旧自由标签；筛选与详情进 URL，列表/详情可深链、返回保留条件与选中。覆盖 R-05、R-06、R-07。 | T-05、T-06、T-07 全过，含 135 条遍历恰好一次与最旧记录可达。 | 依赖 C1。M。 |
| **C3** memo 持久化与快记 | 先改架构：memo 数据模型与迁移（原文、保存时间与时区来源、修订版本、状态=待整理/整理中/已确认入库/已放弃）；手机快记入口（打开即写、一键保存、零模型调用）；跨设备读取与编辑版本冲突处理。本片按 Q-01 推荐 A 只做联网快记，离线队列不在内。覆盖 R-01、R-02。 | T-01、T-02 全过：原文逐字保真、跨端续填、旧版本覆盖被拒、观测数不变。停止点：开工前需 S-01 的 2–3 条脱敏真实 memo 定稿字段与时间锚呈现。 | 依赖架构定稿；S-01。L。风险：memo 与现有 session 原文的关系要在架构里先画清，避免双份原文。 |
| **C4** memo 整理与确认入库 | memo 进入整理：复用 preview/assembly 产出候选（鸟种、日期/时段、地点、逐图归属），呈现来源与疑点，原文与工作稿关系可查；确认与 memo 状态同一事务边界提交，延续令牌重放，失败项留待续办而不是整批丢失。覆盖 R-03、R-04。 | T-03、T-04 全过，含响应截断后跨端同令牌重试只入库一次、失败项可续办。 | 依赖 C3。L。风险：不得从写服务嵌套调用另一个自提交写服务（审计 2.2），事务边界先在架构定稿。 |
| **C5** 经历聚合与回看 | 按 Q-02 定稿（推荐 A：独立出行实体，显式关联 memo 与确认 session，旧批次语义保留）；经历详情聚合其记录与去重物种；无 session 旧观测保持独立可查，不按日期地点擅自合并。覆盖 R-14、R-08。 | T-14、T-08 全过：两 memo 两批图同趟聚合正确，同日其他经历与旧观测不被误并。停止点：Q-02 未定稿不开工。 | 依赖 C4、Q-02。M。 |

### 阶段 D · 对话管理、生涯清单与照片

| 编号 | 目标与范围 | 验收与停止点 | 依赖 / 规模 / 风险 |
| --- | --- | --- | --- |
| **D1** 对话查询 | 模型只产出结构化意图（地点、时段、物种、经历指代），服务端白名单校验后走 C1 读服务执行；界面展示理解后的条件（实际日期区间、地点口径），结果带记录链接；歧义（同名地点、多趟出行）时先让用户选定。时间/地点口径按 Q-07 定稿。覆盖 R-09、R-10、R-11。 | T-09、T-10、T-11 全过，含模型桩伪造地点/UUID 被白名单拦截、空结果与歧义分支。离线验收用固定模型桩，在线质量另行抽测并记录。 | 依赖 C1、C5、Q-07。L。风险：事实必须全部来自 DB，任何模型生成文本不得冒充命中结果。 |
| **D2** 对话修改 | 对话内定位记录→歧义选定→变更预览（固定 UUID、版本、前后值）→用户确认→走与列表相同的写服务；版本变化使旧预览失效。先做改数量/字段，挂照片在 D4 关联服务就绪后接入（D2b）。覆盖 R-12、R-13（挂图部分）。 | T-12 全过（预览前/取消后 DB 不变、确认后只改目标、版本冲突被拒）；D2b 后 T-13 全过。 | 依赖 D1；D2b 依赖 D4。M。 |
| **D3** 生涯清单 | 按 Q-06 定稿的已确认规范物种口径聚合：去重种数、每种首见/最近（按观测日期）、全部观测钻取；未确认、无法映射、缺日期分别呈现并解释对种数与时间统计的影响；旧记录身份待复核状态可见。覆盖 R-15、R-16。 | T-15、T-16 全过：同种多标签只计一次，后补录老日期正确刷新首见，未知维度按口径排除且有原因说明。 | 依赖 C1、Q-06。M。风险：不得静默改写历史展示标签（审计 2.1 物种部分）。 |
| **D4** 照片整理 | 媒体待关联区：批量添加（逐张反馈、失败重试不产生双份原件）；照片挂已有记录、解绑、改派走同一关联服务（原始来源与当前归属分开呈现）；重复上传按 Q-05（推荐 A 精确重复）明确提示并指出已有归属。支持格式/大小以 S-02 实机样本核对结果定稿（HEIC 等），原件保存与识别派生件分开。覆盖 R-17、R-18、R-19。 | T-17、T-18、T-19 全过，含双客户端同时移动同一媒体的冲突分支、断网重试。停止点：S-02 样本未到前只做 JPEG 路径，格式扩展待样本。 | 依赖 C4；S-02、Q-05。L。 |

### 阶段 E · 整轮验收

| 编号 | 目标与范围 | 验收与停止点 | 依赖 / 规模 / 风险 |
| --- | --- | --- | --- |
| **E1** 升级与全量回归 | 从 v2.0.1 形态的数据（0004 + 既有记录/照片）升级到 v3 终态：迁移往返、旧记录与照片保留断言、失败回滚/恢复说明；离线总验收一键入口汇总全部套件并输出报告。 | 升级演练全过：升级前后记录数、照片哈希、关联一致；总验收报告数字与逐项日志可复核；v1 13/13、v2 6/6 保住。 | 依赖 B–D 全部。M。 |
| **E2** 双设备演示与交付 | 在可访问的测试主机部署（B1 形态），按用户五个演示场景从手机与电脑分别操作验收；在另一实例恢复 B4 备份并核对清单/原文/记录/照片；交付部署、升级、恢复说明与剩余限制清单。 | 五个演示场景逐条通过并记录设备、分辨率与网络条件；恢复实例读回全部内容。停止点：正式域名、租服务器与公开部署不在本片范围，另行决策。 | 依赖 E1、S-03。M。 |

### 优先顺序（Muse 建议）

1. **B1**：同源部署与探针是 B2–B4 和 E2 的共同前提，且不改业务行为，风险最低、先行。
2. **C3**：用户核心场景的入口，memo 数据模型一旦定稿，C4/C5/D2 才能接续；需要 S-01 样本配合，开工前先向用户收集。
3. **B4**：数据安全底线。越早有可验证的整包备份，越早敢把真实记录和照片放进来试用；其中媒体路径可移植是 C/D 多个切片的共同地基。

待决问题 Q-01–Q-07 中，B2 开工需要 Q-03，C5 需要 Q-02，D1 需要 Q-07，D3 需要 Q-06，B4 的加密部分需要 Q-04，D4 的重复口径需要 Q-05；其余切片可先按各 Q 的推荐项推进设计，最终以用户定稿为准。

