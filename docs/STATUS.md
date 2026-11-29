# Vibirding · 当前开发状态

> 本文件只做冷启动进度摘要。完整目录、数据结构、契约和实施边界以
> [architecture.md](architecture.md) 为唯一事实来源。

最后更新：2026-11-29 UTC。

## 当前状态

- 当前分支为 `codex/v2-wrapup`，基线与 HEAD 均为 `5ac62b3`（`v2.0`）。遗留项 W1–W7
  的改动保存在工作区，等待 Muse 审查和提交。
- v1 的单条笔记、可选单图、CLI、四工具、权限闸、trace 和 eval 能力保留。
- v2 第 1 步 PostgreSQL 存储替换已实现、验证并提交。
- v2 **2.1 文本拆分已实现、验证并提交**。
- v2 **2.2 照片预处理已实现、验证并提交**。
- v2 **2.3 物种名录与 dry-run 匹配已实现、验证并提交**。
- v2 **2.4 批量确认写入已实现、验证并提交**。
- v2 **2.5 未匹配照片草稿已实现、验证并提交**。
- Web 的 Neo Brutalism 双页与响应式方向已确认。
- v2 **3.1 FastAPI 媒体上传已实现、验证并提交**。
- v2 **3.2 FastAPI 解析预览已实现、验证并提交**。
- v2 **3.3 FastAPI 批量确认写入已实现、验证并提交**。
- v2 **3.4 FastAPI 观测读取已实现、验证并提交**。
- v2 **3.5 FastAPI 观测编辑已实现、验证并提交**。
- v2 **3.6 FastAPI 观测删除已实现、验证并提交**。
- v2 **3.7 FastAPI 物种查询已实现、验证并提交**。
- v2 **3.8 API 总体验收已实现、验证并提交**。
- v2 **3.9 React 基础工程已实现、验证并提交**。
- 原始需求中遗漏的 **2.6 v2 固定 eval 已补齐、验证并提交**。
- v2 **3.10 React 输入流程已实现、验证并提交**。
- v2 **3.11 React 管理流程已提交（`c5d3dbc`）**。
- v2 **3.12 前端总体验收通过并合并**。
- v2 **第 4 步发布候选复验已完成并标记 `v2.0`**。

## v2 遗留项收尾

| 工单 | 工作区处置与验收 |
| --- | --- |
| W1 顶部品牌与帮助 | 内联 SVG 鸟形标识，提供使用共享 Modal 的「帮助」。组件与三档 Chromium 验证两页导航、弹层内容、Escape 和焦点回归。 |
| W2 视觉验收 | 三档 Chromium 逐项验收字号、触控尺寸、布局、长文本、边框、圆角、硬阴影和设计 token。另检查 850/851px 与 560/561px 断点。其他浏览器和物理设备未覆盖。 |
| W3 确认与编辑 | 同令牌安全重试，保留原批次结果。PATCH 使用详情版本，冲突提示「记录已更新，请刷新」。API、组件和三档 Chromium 均覆盖。 |
| W4 名录预演 | `import_ebird_taxonomy.py --dry-run` 报告新增、更新、跳过。临时 schema 验证零写入，正式导入幂等。 |
| W5 媒体清理 | `cleanup_orphan_media.py` 默认报告，`--apply` 执行。覆盖 24 小时宽限期、全部照片引用、符号链接及与上传互斥。 |
| W6 S4 自检 | `env -i` 从 21/30 修复到 30/30。离线桩使用脚本内凭证夹具，缺凭证的真实校验路径继续测试。 |
| W7 Git 忽略 | 忽略任意目录的 `credentials.json` 和 `credentials-*.json`。根目录、嵌套、相近反例与跟踪文件核查通过。 |

迁移 head 为 `0004`。独立 schema 已验证已有数据升级、回退到 `0003` 和从 base 升级。
开发库仍为 `0003`。

本轮迁移 31/31，API 总验收 47/47，API 分项 245/245，前端 28/28，类型检查、lint 和构建
通过。v1 自检 139/139，v2 领域 163/163，固定离线 eval 为 v1 13/13、v2 6/6。

真实 provider 质量仍按 P2 候选另议。Docker、跨机安装和生产部署留待相应环境。
旧 JSONL 数据迁移、认证与多用户、跨提交上下文、异步/取消/流式、物种统计和按种浏览照片
仍在既定范围外。输入页的历史查询仍支持架构 §8.3 的明确句式。

命令、计数、视觉规格对照表和遗留范围见 [开发交接](handover/DEVELOPMENT_STATUS.md)。

## 第 4 步历史复验

| 验证 | 2026-11-29 结果 |
| --- | --- |
| PostgreSQL 16.15 与 Alembic | 开发库 current/head 都为 `0003`。一次性空库升至 head、回退至 base 并重新升级通过，迁移/ORM 自检 24/24。 |
| API | 完整 HTTP 生命周期 37/37，3.1–3.7 分项 242/242。 |
| 浏览器 | Chromium 1024 / 736 / 360px 双页通过，360px 另通过触控详情开关。 |
| 前端 | test 25/25，typecheck、lint、build 通过。 |
| 离线 eval | v1 13/13，v2 6/6。 |
| 离线领域与兼容 | 2.1–2.5 为 156/156，S1/S3/S4/S5/S6 为 139/139。S4 使用占位凭证配合脚本内 HTTP 桩。 |
| 名录与媒体 | 名录入口使用本地响应样例在独立 schema 验证幂等导入。媒体上传失败清理与删除后保留已验证。 |

逐条命令、发布卫生、遗留规格差异和处置见 [发布候选报告](handover/DEVELOPMENT_STATUS.md)。

## v2 第 1 步已交付

- `docker-compose.yml`：本地 PostgreSQL 16 服务和持久化 volume。
- `alembic.ini`、`migrations/`：Alembic `0001` migration 创建 `observations`。
- `vibirding/db/`：SQLAlchemy engine/session、ORM 和 repository。
- `memory/log.py`：保留 `append()` / `query()` 兼容外观，底层改为 PostgreSQL。
- `append_log`：继续由工具生成机器字段，ID 改为完整 UUID。
- eval：每条用例使用独立 PostgreSQL 临时 schema，结束后删除。

`observations` 当前包含 UUID 主键、identity `sequence_no`、TIMESTAMPTZ、v1 字段、
JSONB `flags` 和可空 `user_id`。本切片未引入批量、照片、物种名录、FastAPI 或 React。

## 既有切片的历史验收结果

| 验证 | 结果 |
| --- | --- |
| Alembic upgrade/downgrade 与 ORM 一致性 | 24/24 |
| 2.1 文本拆分独立离线测试 | 29/29 |
| 2.2 照片预处理独立离线测试 | 26/26 |
| 2.3 名录与 dry-run 匹配测试 | 36/36 |
| 2.4 批量确认写入测试 | 35/35 |
| 2.5 未匹配照片草稿测试 | 30/30 |
| 3.1 FastAPI 媒体上传 HTTP 测试 | 33/33 |
| 3.2 FastAPI 解析预览 HTTP 测试 | 38/38 |
| 3.3 FastAPI 批量确认写入 HTTP 测试 | 50/50 |
| 3.4 FastAPI 观测读取 HTTP 测试 | 42/42 |
| 3.5 FastAPI 观测编辑 HTTP 测试 | 30/30 |
| 3.6 FastAPI 观测删除 HTTP 测试 | 28/28 |
| 3.7 FastAPI 物种查询 HTTP 测试 | 21/21 |
| 3.8 真实 Uvicorn API 完整生命周期验收 | 37/37 |
| 3.9 TypeScript / lint / production build | 全部通过 |
| 3.9 双路由与 Vite → FastAPI 开发代理 | HTTP 200 |
| 3.10 React 输入流程自动验收 | 7/7 |
| 3.10 TypeScript / lint / production build | 全部通过 |
| 3.10 本地网页入口 | HTTP 200 |
| 3.11 React 管理流程自动验收 | 8/8 |
| 3.10–3.11 React 自动验收合计 | 15/15 |
| 3.11 TypeScript / lint / production build | 全部通过 |
| 3.11 `/observations` 本地网页入口 | HTTP 200 |
| 2.6 v2 固定离线 eval | 6/6 |
| 2.6 本轮回归（v2 领域 + v1 eval） | 169/169 |
| 2.6 本轮全部自动检查 | 175/175 |
| 3.1–3.7 API 切片回归合计 | 242/242 |
| 2.1–2.5 v2 服务回归合计 | 156/156 |
| PostgreSQL 存储与 v1 Log 兼容语义 | 38/38 |
| S1/S3/S4/S6 离线自检 | 101/101 |
| v1 离线 eval | 13/13 |
| 3.8 本轮自动检查总计 | 611/611 |
| 历史开发库 species | 11,167 条（当时导入的 eBird 名录） |
| 开发库 observations | 0 条 |
| 开发库 sessions / photos | 0 / 0 条 |
| 测试遗留临时 schema | 0 个 |

## v2 2.1 本次交付

- 新增 `DraftObservation`，暂不填写 `species_id`，暂不关联照片。
- 新增 `TextSplitService`：一次模型调用取得共享上下文和观测列表，再由程序确定性地下发
  地点、日期、时段并生成草稿编号。
- 空输入、不合规工具调用、空列表、字段类型或日期格式错误均整批失败；未知物种强制标记
  `needs_confirmation`。
- 本切片不访问照片、物种名录或数据库，也没有接入 Web；独立离线测试不需要外部服务。

## v2 2.2 本次交付

- `bird_id` 保留 v1 文本工具契约，同时增加结构化 `identify()` 接口；中文名、英文名、
  学名、懂鸟候选 ID 和 0~100 置信度不再埋在展示文本中。
- `PhotoPreprocessService` 按输入顺序逐张识别；自动结果严格取第一目标的第一候选。
- 未识别和失败分别返回明确状态与 warning；单张失败不影响同批其他照片。
- 本切片不使用 LLM、不访问数据库、不保存照片；离线桩测试无需真实图片或外部 API 配额。

## v2 2.3 本次交付

- 新增 `0002` migration：创建 `species`，并给 `observations` 增加可空 `species_id` 外键。
- 名录来源固定为 eBird Taxonomy，`speciesCode` 是稳定外部 key；真实导入当前 11,167 个物种。
- 名称按“科学名 → 规范中文名 → 别名”逐级精确解析；未映射和多义名称显式返回。
- dry-run 只在文本和照片解析到同一内部 UUID 时配对；同种多图归同一草稿，多个候选草稿时
  不擅自选择。
- 本切片只允许更新 species 名录，不修改草稿、不写 observations、不自动创建未匹配记录。

## v2 2.4 本次交付

- 新增 `0003` migration：创建 `sessions` / `photos`，并给 `observations` 增加可空
  `session_id` 外键；开发库已升级到 `0003`。
- 新增严格确认请求和部分成功响应模型；未明确确认、重复草稿 ID 或重复媒体 ID 均在事务前
  拒绝。
- 批量服务先锁定并认领照片，再创建 session；未知或已被其他 session 认领的媒体会令整批
  回滚。
- 每条 observation 在独立 savepoint 内写入；单条数据失败不影响同批成功项，最终返回
  `created[]` / `failed[]` 并记录 completed / partial / failed 状态。
- 本切片只关联已存在的照片元数据，不读写媒体文件，也不实现 2.5 的未匹配照片自动建记录。

## v2 2.5 本次交付

- 新增 `ParseResult` / `PhotoDraft` 和 `ParseAssemblyService`，把文本草稿、匹配照片及自动生成
  的照片来源草稿组装成统一确认前预览。
- 已匹配照片归入原文本草稿；已可靠解析但文字未提及的照片按 `species_id` 合并，同种多图
  只生成一条 `photo-draft-N` 草稿。
- 自动草稿不猜数量或聚合置信度，并始终标记为需要用户确认；公共地点、日期和时段只有在
  全部文本草稿一致时才继承。
- ambiguous / unmapped / unrecognized / failed 照片不会自动生成记录，原因继续保留在 warnings。
- 本切片不修改输入对象、不调用批量写入服务，也不写 observations / sessions / photos。

## v2 3.1 本次交付

- 新增可注入的 FastAPI 应用工厂和 `POST /api/media`，接收 multipart 字段 `photo`。
- JPEG 按 64 KiB 分块读取，边读边限制 2 MiB 大小并计算 SHA-256；文件保存为
  `media/<hash>.jpg`，原始文件名不会参与磁盘路径。
- `photos.content_hash` 作为幂等去重键：新内容返回 201，相同内容返回 200，并复用同一个
  `media_id` 和媒体 URL。
- `/media/<hash>.jpg` 提供只读访问；空文件、伪 JPEG、错误 MIME 和超限文件会返回明确的
  4xx，并清理临时文件。
- 本切片不调用懂鸟、不生成候选物种，也不写 sessions / observations；parse、记录管理和
  React 仍未接入。

## v2 3.2 本次交付

- 新增 `POST /api/parse`，接收文本和 3.1 已上传的 `media_ids`，同步返回统一 `ParseResult`
  预览；支持图文混合、纯文本和纯照片输入。
- 新增只读 `ParsePreviewService`，先验证全部媒体，再按请求顺序串联文本拆分、懂鸟照片预处理、
  eBird 名录映射、图文匹配和未匹配照片草稿组装。
- 未知媒体在任何外部调用前返回 404；重复 ID、空请求和错误结构返回 422；模型或结构化拆分
  失败返回 502。单张照片缺失、未识别或懂鸟失败不会让整批失败，而是进入 warnings。
- 默认 AI 流水线惰性创建，因此只使用媒体上传时不要求提前初始化 DeepSeek/懂鸟 provider。
- parse 不缓存识别候选，不修改 photos，也不写 sessions / observations；用户确认写入仍未接入。

## v2 3.3 本次交付

- 新增 `POST /api/observations`，接收原始文本、全部媒体 ID、编辑后的预览草稿和严格布尔
  `confirmed`；公开模型不允许客户端伪造预留 `user_id`。
- `confirmed=false` 返回 400 且零写入；字符串确认、空草稿列表和文本/媒体同时为空返回 422。
- 未知媒体返回 404、已被其他 session 认领的媒体返回 409、批次内重复 media/draft ID 返回
  400；这些请求级错误全部回滚。
- 接受确认后创建 session 并返回 201。草稿逐条使用 savepoint，完整成功、部分成功和全部失败
  都稳定返回 `created[]` / `failed[]`，session 分别记录 completed / partial / failed。
- 统一了纯照片流程：没有文本但存在媒体时允许确认，session 如实保存空原文；确认写入不会
  删除媒体文件。本切片仍不实现列表、详情、编辑、删除或 species 查询。

## v2 3.4 本次交付

- 新增 `GET /api/observations`，默认返回最新 20 条、最多 100 条；支持地点/物种子串、起止
  日期和组合筛选，返回 `{items}` 列表信封。
- 新增 `GET /api/observations/{id}`，返回完整单条字段、关联照片安全元数据以及可空的 session
  原始整篇笔记和状态；v1 单条记录不会伪造 session。
- 管理列表使用独立 `sequence_no DESC` 读模型，不改变 v1 `Log.query()` 的正序兼容语义；
  列表以一次批量照片查询生成 photo_count/thumbnail，避免 N+1。
- API 不公开 storage_path、provider 候选字段或 user_id；照片 URL 可直接读取，照片按内容哈希
  稳定排序。所有读取均不调用 AI 或外部网络、不修改数据库和媒体文件。

保留的查询语义包括：大小写敏感子串、`%`/`_` 按普通字符处理、`start..end`
日期范围、空日期排除、插入顺序和空库返回 `[]`。

## v2 3.5 本次交付

- 新增 `PATCH /api/observations/{id}`，支持对地点、日期、时段、物种、数量、行为、单条原文、
  置信度和 flags 做局部更新；省略字段保持原值，显式 null 只清除可空字段。
- 记录 ID、创建时间、来源、session、照片归属和列表顺序均不可通过编辑改变；额外或不可编辑
  字段返回 422，未知记录或名录物种返回 404。
- 物种编辑保持展示文字与内部 ID 一致：只改文字会清除旧 ID，只给 ID 会自动采用名录规范
  中文名；未知 ID 会令整次补丁回滚。
- 更新在单个事务和目标行锁内完成，成功直接返回 3.4 的完整详情；不调用模型或外部网络，
  不创建业务行、不修改媒体文件。

## v2 3.6 本次交付

- 新增 `DELETE /api/observations/{id}`；成功返回标准 204 空响应，未知或已经删除的记录返回
  404，非法 UUID 返回 422。
- 删除在单个事务和目标行锁内完成，只删除 observation。数据库现有 `ON DELETE SET NULL`
  外键会解除照片的 observation 关联，但保留照片元数据、原 session 归属和磁盘媒体文件。
- session 的原始笔记与写入状态、同批其他记录、species 名录均保持不变；即使删除 session 的
  最后一条 observation，也不会删除或重算该审计 session。
- 删除后列表、详情与编辑都不再看到目标；媒体 URL 仍可读取。v1 无 session 的兼容记录使用
  同一端点删除，不需要特殊分支。

## v2 3.7 本次交付

- 新增 `GET /api/species?q=&limit=`，默认返回最多 20 条、上限 50 条本地物种建议；缺少或非法
  参数返回 400/422，无匹配返回 200 空列表。
- 同时搜索规范中文名、科学名与 JSONB aliases，大小写不敏感并把 `%`/`_` 当普通字符；输入
  先做 NFKC 和空白规范化。
- 结果按完全匹配、前缀匹配、普通子串的字段优先级排序，再以名称和稳定键排序；只公开
  `species_id`、规范中文名、学名和别名，可直接供 3.5 编辑 API 使用。
- 过滤、排序和 limit 均在 PostgreSQL 内完成，不把完整名录加载进应用内存；开发库 11,167
  条真实名录的 `Corvus` 查询实测约 68 ms，不访问 eBird 或修改数据库。

## v2 3.8 本次交付

- 新增独立 API 总体验收脚本，在临时 PostgreSQL schema 与临时媒体目录中启动真实 Uvicorn，
  通过 loopback HTTP 连续走完上传、解析预览、确认入库、列表/详情、物种联想、编辑和删除。
- 验收同时检查 OpenAPI 的 8 个方法/路径、关键公开 schema 与 201/204 状态码，避免“实现能跑，
  但接口文档或对外契约漏登记”。
- 解析阶段使用确定性的离线 provider stub，但仍经过正式文本拆分、照片预处理、taxonomy、
  dry-run 匹配和预览组装服务；因此不消耗 DeepSeek、懂鸟或 eBird 配额。
- 覆盖 parse 与未确认请求零写入、确认后的三类业务关系、编辑不改关联、删除只解除目标照片关联、
  session 与媒体保留，以及服务停止后临时 schema/目录均被清理。
- 重新运行全部 3.1–3.7 API、2.1–2.5 服务、migration、v1 自检和离线 eval；本轮合计
  611/611 通过，开发库没有留下验收数据。

## v2 3.9 本次交付

- 新增 `frontend/` 独立 npm 工程，使用 Vite、React、TypeScript 与 React Router；`/` 固定为
  “记一笔”，`/observations` 固定为“观察记录”，未知路径回到首页。
- 两页共用顶部品牌与双导航，建立输入页 40/60、管理页 65/35 的 PC 工作区骨架，并在
  850px / 560px 两档重排为平板和手机布局；本切片只展示静态空状态，不调用 API。
- 视觉 token 集中定义奶油底色、黄/珊瑚红/青绿/柔紫强调色、粗边框、硬阴影、圆角、间距、
  字体与焦点环，页面组件不各自复制主题常量。
- 新增类型化 API client，覆盖 3.1–3.7 全部公开请求与响应；集中处理 JSON、FormData、204
  空响应和结构化错误，但尚未被页面业务流程调用。
- Vite 将相对 `/api`、`/media` 请求代理到 `VITE_API_TARGET`，默认本机 8000 端口；实际通过
  前端端口查询 FastAPI 物种接口返回 200，后端无需开放 CORS。
- `npm run typecheck`、`npm run lint` 和 `npm run build` 全部通过；两个前端路由均返回 200，
  v1 离线 eval 保持 13/13。

## v2 2.6 本次交付

- 新增 `v2_tasks.yaml` 与 `v2_answers.yaml`，固定 6 条批量解析/匹配用例，并继续保持题目和
  最终断言分离。
- 题目文件提供确定性的模型和照片 provider fixture；runner 先让正式 2.1–2.5 服务运行，
  再使用答案文件评分，不根据答案合成被测服务输出。
- 覆盖多物种拆分与共享上下文、别名文字和科学名照片按同一 `species_id` 匹配、同种多图、
  未匹配照片合并成待确认草稿、同种多文本不擅自分配，以及歧义/未映射/未识别/失败警告。
- 每条用例使用独立 PostgreSQL 临时 schema 和临时图片目录，只使用 MockClient/provider stub；
  不调用外部网络，也不写开发库。
- v2 固定 eval 为 6/6，2.1–2.5 领域回归为 156/156，v1 离线 eval 为 13/13。

## v2 3.10 本次交付

- “记一笔”页面已接通照片上传、同步解析预览和明确确认写入；纯文本、纯照片和图文混合共用
  同一流程，未点击确认按钮前不会调用写入 API。
- 每张 JPEG 独立显示上传中、成功、失败、重试和移除状态；前端先做格式/2 MiB 快速检查，
  只有成功的媒体 ID 参与解析和写入，后端仍负责最终校验。
- 解析结果按原顺序显示为可编辑草稿卡片，展示来源、置信度、警告、flags 和照片；用户可修改
  业务字段并把每张照片改派到任一草稿或留在批次中不写入观测。
- 输入改变后旧预览会被标为需重新整理；parse 失败保留文字和照片并允许直接重试。解析和写入
  pending 时均防重复提交，写入错误不会自动重试。
- 写入结果在当前页面分别展示全部成功、部分成功和全部失败；部分成功同时列出成功记录和每条
  失败原因，可清空工作区开始下一笔。
- 新增 Vitest + Testing Library 验收，7/7 覆盖三种输入、上传失败重试、parse 失败重试、草稿
  编辑、照片改派、显式确认、部分成功以及 pending 防重复；typecheck、lint、build 全部通过。
- 本轮复跑 v1 离线 eval 13/13、v2 固定 eval 6/6；未调用 DeepSeek、懂鸟或 eBird 网络。

## v2 3.11 本次交付

- “观察记录”页面进入后读取最近 20 条，按后端顺序展示缩略图、物种、日期/时段、地点、数量
  和照片数；自动读取首条详情，用户切换记录时只接受最后一次详情响应。
- 筛选已接通物种、地点和起止日期，支持清除筛选；开始日期晚于结束日期时直接提示。首次加载、
  更新、初始空库、筛选无结果、列表错误和详情错误均有独立的可恢复页面状态。
- 详情展示全部照片、观测字段、source、confidence、flags，以及 session 的整篇原始笔记和状态；
  手机点击记录时复用同一组件打开全宽详情层，不增加路由。
- 编辑对话框覆盖 PATCH 允许的字段；物种输入变化会清除旧 ID，并在停顿后查询本地名录。选择
  候选保存规范名和 ID，自由文字保存为无 ID label；失败保留编辑内容，成功后按当前筛选刷新。
- 删除必须经过包含目标信息的二次确认；失败留在对话框中重试，pending 防重复。成功后刷新列表
  并明确说明只删除记录，照片和原始 session 仍然保留。
- 新增 8 条管理流程测试，与 3.10 合计 15/15；覆盖默认/筛选空态、列表与详情失败重试、乱序
  详情、物种联想、编辑失败/成功、删除确认/失败/防重复，以及移动端详情开关。
- `npm run typecheck`、`npm run lint`、`npm run build` 全部通过；本轮复跑 v1 离线 eval 13/13、
  v2 固定 eval 6/6，未调用 DeepSeek、懂鸟或 eBird 网络。

## v2 3.12 前端总体验收

- 复现阶段的 4 个新增用例均失败：上传重试期间旧预览仍可确认、列表刷新失败后详情留在加载、
  编辑和删除目标分别随列表变动。修复后，上传重试使旧预览失效直到重新整理，详情可显式重试，
  两种对话框均绑定打开时的记录。
- 使用原生模态层承载编辑、删除和手机详情，覆盖初始焦点、Tab / Shift+Tab 循环、Escape 与
  关闭后焦点回归。记录被删除时焦点回到页面标题。键盘跳过隐藏的文件输入，详情照片可打开原图。
- “最近 N 条”只处理 §8.3 的明确纯文本句式，返回现有列表 GET 的结果、空态或重试提示。
- 浏览器在 1024 / 736 / 360px 都跑通纯文本、纯照片、图文混合、上传失败重试、草稿编辑与
  照片改派、确认前后行数、部分成功、只读查询，以及记录筛选、原图、名录编辑和二次确认删除。
  三档均无页面级横向溢出，关键控件可操作，360px 另验证触控开关详情。删除后原图、照片行和
  批次保留。浏览器与数据库验收只使用固定 provider 替身。
- 实现涉及 `frontend/src/pages/` 的两页与回归测试、`frontend/src/components/` 的弹层和
  媒体组件、`frontend/src/styles.css` 及浏览器验收脚本。文件明细与复现命令见
  [开发交接](handover/DEVELOPMENT_STATUS.md#312-验收命令与结果)。
- 3.12 验收确认其临时 PostgreSQL schema、媒体或 trace 目录以及 Vite/Uvicorn/Chromium
  进程已清理。该切片随后随 PR #1 合并。

## 运行要求

1. `.env` 设置 `DATABASE_URL`；本地默认值见根目录 `.env.example`。
2. `docker compose up -d postgres` 启动数据库。
3. `python -m alembic upgrade head` 升级 schema。
4. `python scripts/import_ebird_taxonomy.py` 导入/更新物种名录。
5. `python -m vibirding "<笔记或查询>"` 运行正式 CLI。
6. `python -m uvicorn vibirding.api.app:create_app --factory --reload` 启动当前 Web API。
7. 在 `frontend/` 执行 `npm ci` 和 `npm run dev` 启动本地网页。

PostgreSQL volume 持久保存数据；`docker compose down -v` 会删除该 volume，不应作为普通
停止命令使用。

## 保留的开发入口

- `scripts/check_s1.py`、`check_s3.py`、`check_s4.py`、`check_s5.py`、`check_s6.py`：分切片回归。
- `scripts/check_v2_db.py`：真实 migration 验证。
- `scripts/check_v2_text_split.py`、`check_v2_photo_preprocess.py`、
  `check_v2_taxonomy_matching.py`、`check_v2_batch_write.py`、
  `check_v2_unmatched_photos.py`：v2 批量切片验证。
- `scripts/check_v2_media_api.py`：3.1 媒体上传 HTTP、文件和数据库验证。
- `scripts/check_v2_parse_api.py`：3.2 解析预览 HTTP、完整编排和零写入验证。
- `scripts/check_v2_observations_api.py`：3.3 确认写入 HTTP、事务和部分成功验证。
- `scripts/check_v2_observation_reads_api.py`：3.4 观测列表、筛选、详情和零副作用验证。
- `scripts/check_v2_observation_edit_api.py`：3.5 局部编辑、物种一致性、错误回滚和关系不变验证。
- `scripts/check_v2_observation_delete_api.py`：3.6 删除响应、关系解除、审计/媒体保留和 v1 删除验证。
- `scripts/check_v2_species_api.py`：3.7 名称搜索、相关度排序、参数边界和零副作用验证。
- `scripts/check_v2_api_acceptance.py`：3.8 真实 Uvicorn、完整 API 生命周期、OpenAPI 与隔离清理验收。
- `scripts/check_v2_frontend_acceptance.py`：3.12 真实浏览器、Vite 代理、Uvicorn 和隔离 PostgreSQL 验收。
- `frontend/`：3.9–3.12 React 双页应用与业务流程；`npm test` / `npm run typecheck` /
  `npm run lint` / `npm run build` 验证。
- `scripts/import_ebird_taxonomy.py`：从 eBird API 幂等导入当前物种名录，支持 `--dry-run`。
- `scripts/cleanup_orphan_media.py` 与 `scripts/check_v2_orphan_media.py`：孤儿媒体清理及离线验证。
- `scripts/db_test_support.py`：测试 schema 隔离。
- `scripts/run_s2.py`：Gemini 备用 provider 手动冒烟。
- `scripts/run_s6.py`：预算耗尽和工具失败手动演示。
- `evals/run_evals.py`：离线/在线两档 eval。
- `evals/run_v2_evals.py`：2.6 批量拆分、名录匹配与预览组装的固定离线 eval。

CLI 入口为 `python -m vibirding`，Web 入口由 FastAPI 和双页 React 应用组成。

## 当前 review 边界

Muse 审查并提交 `codex/v2-wrapup` 的 W1–W7 工作区变更与本轮离线验收证据。
