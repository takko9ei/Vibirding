# Vibirding · 架构设计文档

> 本文档是 Vibirding 开发的**唯一事实来源**。开始任何实现前，先阅读本文、
> `docs/SNAPSHOT-v1.md` 和 `docs/v2-requirements.md`；发生结构或契约变化时，
> 先修改本文，再修改代码。
>
> `SNAPSHOT-v1.md` 只描述 v1 代码的真实历史现状，不是 v2 的设计规范；
> `v2-requirements.md` 记录需求来源和决策过程，`DECISIONS.md` 记录取舍。

---

## 0. 当前阶段与边界

**v2 的 PostgreSQL 存储底座已经完成。** PostgreSQL、SQLAlchemy、Alembic 和 psycopg 3
已经替换 JSONL 持久化，并保留 v1 单条 CLI、工具契约与离线 eval 基线。

**2.1–2.6 和 3.1–3.12 已完成并提交。** 3.12 随 PR #1 合并至 `v2`，合并提交
`622401d` 是第 4 步复验基线，`5ac62b3` 为已标记的 `v2.0`。v2 遗留项 W1–W7 已随
`2225360` 提交，发布证据见 [发布候选报告](handover/DEVELOPMENT_STATUS.md)。D3 回填与复核
已随 PR #9 合并，**v3 C3 快速备忘解析**已随 PR #10 合并，B2 已随 PR #12 合并。
C4 已随 PR #13 合并，C5 已随 PR #14 合并，Fieldnotes 改版已随 PR #15 合并。
当前切片为 **v3 D2 对话修改**，叠加在 D1 对话查询上，范围以本文 §6.26 和第 10 节为准。

v1 真实 `data/` 为空，不导入 v1 文件。D3 的回填与复核使用 PostgreSQL 中已有的身份状态。

---

## 1. 产品范围

### 1.1 v2 一句话

用户提交一篇可含多个物种的自然语言观鸟笔记和任意数量照片；系统拆出多条观测、
鉴定照片、按统一物种 ID 完成图文匹配，向用户预览，获得一次确认后将成功记录、
媒体与批次关系写入 PostgreSQL 和本地媒体库。

产品定位：**观察记录本 + 媒体库**。

### 1.2 主流程

```text
文本 + N 张照片
      │
      ├── POST /api/media：哈希去重并保存媒体（独立、可复用）
      │
      ▼
POST /api/parse（只读、无持久化副作用、可重试）
      │
      ├── 文本拆分为 DraftObservation，共享地点/日期下发
      ├── 每张照片经 bird_id 得到首候选与置信度
      ├── 文本和照片均映射到 species_id
      └── 按 species_id 匹配；未匹配照片自动生成新的照片来源草稿记录
      │
      ▼
前端预览全部草稿（含照片自动生成的记录）并允许用户调整
      │
      ▼
POST /api/observations（一次确认、事务化批量写入）
      │
      ├── 创建 session，记录原始笔记与本批媒体
      ├── 成功记录和照片关联落盘
      └── 返回 created[] / failed[]，允许部分成功
```

### 1.3 范围

**v2 做：** PostgreSQL、文件系统媒体库、批量拆分与图文匹配、物种名录与 ID、
FastAPI、React 输入页与记录管理页、记录编辑/删除、批量预览确认、部分失败结果。

**v2 暂不做：** 用户认证与授权（仅预留 `user_id`）、跨提交对话上下文、流式输出、
取消执行、异步 job 队列、多 agent 编排、多 provider 产品化。`/api/parse` 当前同步执行；
其响应结构要预留未来 job 语义，但当前不建立队列。

---

## 2. 设计原则

1. **文档和切片优先**：一次只实现一个可独立验收的切片；每个切片先更新本文、
   再实现、离线自检、review、commit。
2. **副作用分离**：上传、解析预览、确认写入是独立能力。`/api/parse` 不写 observations，
   可安全重试；Web 写入由明确确认后的 §6.11 或 §6.23 请求触发。
3. **权限在执行路径内**：v1 的写入闸不后移为 UI 提示。CLI 工具路径保留 registry 内的
   write gate；Web 用“预览 → 明确确认请求 → 写入”表达同一授权边界。
4. **稳定 ID，而非名称猜测**：物种展示名可变、可有别名；文本和图片只在同一
   `species_id` 下自动匹配。映射失败必须可见，不能静默退化为字符串严格匹配。
5. **媒体与数据库各司其职**：照片二进制在 `media/`，以内容哈希命名；数据库保存元数据、
   鉴定与关系。不得按物种名二次改名。
6. **兼容优先的地基替换**：第 1 步只改存储；旧的 `Log.append/query`、工具输入输出、
   MockClient 路径和离线 13/13 基线均不得退化。
7. **显式事务与可观测性**：数据库写入用事务；批量操作逐条汇报成功或失败；保留结构化 trace。
8. **API 是能力，不是页面拼装**：按资源和操作设计，前端只是消费者；普通列表查询直接读 API，
   不经 LLM 复述。

---

## 3. 目标目录结构

以下是 v2 完成态和 v3 当前切片的增量。行内切片编号标明各模块的引入阶段。

```text
Vibirding/
├── CLAUDE.md
├── DECISIONS.md
├── README.md
├── requirements.txt
├── Dockerfile                            # B1：构建前端与 Python 运行镜像
├── .dockerignore                         # B1：限制镜像构建上下文
├── docker-compose.yml                    # B1 应用与数据库；B2 私有网关
├── docker-compose.dev.yml                # B2：仅源码开发时发布本机 PostgreSQL 端口
├── deploy/
│   └── tailscale/serve.json              # B2：整站 HTTPS 反向代理配置
├── alembic.ini                           # 第 1 步：Alembic 配置
├── .env.example                          # 增加 DATABASE_URL 等非敏感占位
├── docs/
│   ├── architecture.md                   # 本文，唯一事实来源
│   ├── SNAPSHOT-v1.md                    # v1 历史事实快照
│   ├── v2-requirements.md                # 需求与已拍板决定
│   ├── interfaces/v3-b2-access.md        # B2：部署接口及 T-21 验收设计
│   ├── interfaces/v3-c4-memo-review.md  # C4：整理与确认接口及 T-03/T-04 验收设计
│   ├── interfaces/v3-c5-outings.md      # C5：经历接口及 T-08/T-14 验收设计
│   └── STATUS.md
├── migrations/                           # 第 1 步：数据库迁移
│   ├── versions/0005_add_observation_identity_status.py  # D3
│   ├── versions/0006_add_outings.py                     # C5
│   └── versions/0007_add_dialogue_write_audit.py         # D2
├── media/                                # 第 3.1 步：gitignore，SHA-256.jpg 文件名
├── vibirding/
│   ├── schemas.py                        # v1 兼容模型 + 第 2.1/2.2 步批量模型
│   ├── config.py                         # 路径、模型、外部 API、数据库配置
│   ├── db/                               # 第 1 步
│   │   ├── session.py                    # engine / session factory / 注入点
│   │   ├── models.py                     # SQLAlchemy ORM 映射
│   │   └── repository.py                 # ObservationRepository / SpeciesRepository
│   ├── memory/
│   │   └── log.py                        # Log 兼容外观，底层改为 PostgreSQL
│   ├── agent/                            # 继承：loop.py / prompt.py
│   ├── llm/                              # 继承：DeepSeekClient / MockClient
│   ├── harness/                          # 继承：permissions / budget / trace
│   ├── tools/                            # 继承并后续扩展批量能力
│   ├── services/
│   │   ├── parse.py                      # 第 2.1/2.2 步：文本拆分和照片预处理
│   │   ├── quick_memo.py                 # C3：单次出行上下文与快速备忘拆分
│   │   ├── memo_review.py                # C4：原文来源、候选和确认快照模型
│   │   ├── outings.py                    # C5：经历契约与创建
│   │   ├── dialogue_query.py             # D1：意图校验、条件解释与只读编排
│   │   ├── dialogue_write.py             # D2：写意图、候选、预览和确认编排
│   │   ├── dialogue_groups.json         # D1：固定版本的 eBird 类群成员键
│   │   ├── taxonomy.py                   # 第 2.3/3.7 步：名录导入、解析和 Web 查询
│   │   ├── matching.py                   # 第 2.3 步：只读图文匹配计划
│   │   ├── assembly.py                   # 第 2.5 步：组装预览并生成未匹配照片草稿
│   │   ├── batch.py                      # 第 2.4 步：确认后的事务化批量写入
│   │   ├── media.py                      # 第 3.1 步 / B4：媒体保存、去重和可移植定位
│   │   ├── preview.py                    # 第 3.2 步：读取媒体并编排解析预览流水线
│   │   ├── observation_query.py            # C1：观测查询条件与调用方适配
│   │   ├── life_list.py                  # D3：生涯清单、按种钻取及身份回填与复核
│   │   └── observations.py               # 第 3.4–3.6 步：观测读取、编辑与删除服务
│   └── api/
│       ├── app.py                        # 第 3.1–3.7 步：FastAPI 工厂和当前 HTTP 路由
│       ├── deployment.py                 # B1/B2：同源入口、迁移、探针与浏览器访问边界
│       └── diagnostics.py                # B3：关联 ID、故障响应和日志白名单
├── frontend/                             # 第 3.9 步起：Vite + React + TypeScript
│   ├── src/
│   │   ├── api/                          # HTTP client 与公开 API 类型
│   │   ├── components/                   # 跨页面共享壳层组件
│   │   ├── pages/                        # 记一笔 / 观察记录 / 生涯清单（LifeListPage.tsx）
│   │   │   ├── OutingsPage.tsx           # C5：经历创建、列表和详情
│   │   │   └── DialogueQueryPage.tsx     # D1/D2：读结果与写预览、确认
│   │   ├── App.tsx                       # 路由表
│   │   ├── main.tsx                      # React 入口
│   │   └── styles.css                    # 设计 token、全局样式与响应式壳层
│   ├── index.html
│   ├── package.json
│   ├── tsconfig*.json
│   └── vite.config.ts                    # `/api`、`/media` 开发代理
├── evals/                                # 保留 v1 eval，后续新增 v2 用例
└── scripts/                              # 开发期自检、冒烟与本地维护
    ├── import_ebird_taxonomy.py           # 名录导入及预演
    ├── cleanup_orphan_media.py            # 孤儿媒体预演及清理
    ├── backup.py                         # B4：手动整包导出 / 恢复
    ├── check_v3_b2_access.py              # B2：隔离数据库与本机入口验收
    ├── check_v3_b3_diagnostics.py         # B3：隔离服务故障注入和哨兵扫描
    ├── check_v3_c1_observation_queries.py # 同一合成夹具核对 B3、C1 与 C2 的兼容行为
    ├── check_v3_c2_observation_lists.py   # C2：合成数据及浏览器验收 T-05–T-07
    ├── check_v3_b4_backup.py              # B4：隔离实例和合成数据验收 T-20
    ├── check_v3_d3_life_list.py           # D3：迁移、T-15/T-16 与浏览器验收
    ├── backfill_observation_identity.py  # D3 追加：本地预演与显式应用
    ├── check_v3_d3_identity_review.py     # D3 追加：隔离库回填、复核及浏览器验收
    ├── check_v3_c3_quick_memo.py         # C3：S-01 金标准与隔离库确认验收
    ├── check_v3_c4_memo_review.py        # C4：离线整理、响应截断、续办与浏览器验收
    ├── check_v3_c5_outings.py            # C5：隔离库与浏览器验收 T-08/T-14
    ├── check_v3_d1_dialogue_query.py     # D1：桩模型、隔离库及浏览器验收
    ├── test_v3_d1_dialogue_query.py      # D1：pytest 意图校验与拒绝分支
    ├── check_v3_d2_dialogue_write.py     # D2：桩模型、隔离库 API 与浏览器验收
    └── test_v3_d2_dialogue_write.py      # D2：pytest 意图、预览与确认分支
```

---

## 4. 数据模型

### 4.1 v1 兼容 Observation

在第 1 步，工具与 agent 仍以如下兼容形状读写一条观测：

```text
Observation
  id: str                         # DB 原生 UUID 序列化为字符串；不再截断为 8 位
  timestamp: str                  # UTC ISO 8601；DB 使用 timestamptz
  place: str | None
  obs_date: str | None            # 第 1 步保持字符串，避免改变 v1 输入语义
  time_of_day: str | None
  species: str | None             # 兼容展示字段；第 2 步起同时关联 species_id
  count: int | None
  behavior: str | None
  raw_note: str
  confidence: float | None
  source: str
  flags: list[str]
```

`AppendLogInput` 仍是 Observation 去掉 `id` / `timestamp` 后的单条输入；
`raw_note` 与 `source` 必填。第 1 步不能收紧 `source`、`flags`、`obs_date` 的 v1 校验。

### 4.2 批量草稿模型

第 2.1 步新增并实际使用 `DraftObservation`；`species_id` 和 `photo_ids` 先保持空值，
为后续物种规范化与照片匹配保留稳定边界。`ParseResult` 在照片流程接入时再启用，
本切片不提前制造空的照片领域对象。

```text
DraftObservation
  client_draft_id: str
  place / obs_date / time_of_day / count / behavior / raw_note
  species_label: str | None        # 展示给用户的名称
  species_id: UUID | None          # 规范化后的匹配键
  confidence / source / flags
  photo_ids: list[UUID]
  needs_confirmation: bool         # 无法规范化、冲突等需用户决定

ParseResult
  draft_observations: list[DraftObservation]
  unmatched_photos: list[PhotoDraft]  # 审计用：每项均已关联自动生成的草稿
  warnings: list[str]
  job_status: "completed"         # 当前同步；为未来异步保留字段

PhotoDraft
  photo_id: UUID
  client_draft_id: str            # 该照片对应的自动生成草稿
```

同种多张照片全部归属同一条 DraftObservation；一张照片多鸟时只使用懂鸟第一候选；
文本数量优先于照片张数。

第 2.2 步新增以下结构；`photo_id` 由调用方提供，本切片不负责创建或持久化媒体记录：

```text
PhotoInput
  photo_id: UUID
  image_path: str

BirdIdCandidate
  species_label: str               # 懂鸟名称字段的中文名首段
  english_name: str | None
  scientific_name: str | None
  confidence: float                # 懂鸟原始 0~100 百分制
  provider_candidate_id: str | None

BirdIdResult
  status: "identified" | "unrecognized" | "failed"
  targets: list[list[BirdIdCandidate]]
  message: str | None

PhotoIdentification
  photo_id: UUID
  candidate: BirdIdCandidate | None # 只取第一目标的第一候选
  status: "identified" | "unrecognized" | "failed"
  warning: str | None
```

第 2.3 步新增以下核心结构；解析结果与配对结果分开，dry-run 不直接改写输入草稿：

```text
SpeciesCatalogEntry
  taxonomy_source / taxonomy_key
  canonical_chinese_name / scientific_name / aliases

SpeciesRecord
  id: UUID
  + SpeciesCatalogEntry 全部字段

SpeciesLookup
  species_label / scientific_name

TaxonomyResolution
  status: "resolved" | "unmapped" | "ambiguous"
  species_id / matched_by / candidate_species_ids / warning

DraftSpeciesResolution
  client_draft_id / resolution

PhotoMatchPlan
  photo_id / resolution
  status: "matched" | "unmatched" | "ambiguous" | "unmapped" | "unrecognized" | "failed"
  client_draft_id / warning

DryRunMatchPlan
  drafts: list[DraftSpeciesResolution]
  photos: list[PhotoMatchPlan]
  warnings: list[str]
```

第 2.4 步新增确认写入结构：

```text
PhotoMetadataInput
  photo_id / content_hash / storage_path / original_filename
  mime_type / size_bytes / candidate

ConfirmedBatch
  raw_text: str
  media_ids: list[UUID]
  observations: list[DraftObservation]
  confirmed: bool
  user_id: UUID | None
  client_token: UUID | None

CreatedObservation
  client_draft_id / observation_id

FailedObservation
  client_draft_id / reason

BatchWriteResult
  session_id / created[] / failed[]

StoredPhoto
  photo_id / content_hash / storage_path / original_filename
  mime_type / size_bytes / created

MediaUploadResponse
  media_id / hash / url

ParseRequest
  text: str
  media_ids: list[UUID]
  mode?: "quick_memo"
  reference_date?: ISO date           # 只用于快速备忘按原提交日重编

QuickMemoParseResult extends ParseResult
  memo_status: "parsed" | "unparsed"
  raw_text: str
  trip: {place, obs_date, time_of_day, timezone: "Asia/Tokyo", reference_date}
  media_ids: list[UUID]               # 全部是出行附件

ObservationCreateRequest
  text: str
  media_ids: list[UUID]
  observations: list[DraftObservation]
  confirmed: StrictBool
  client_token: UUID | None

ObservationSummary
  observation_id / timestamp / species_label / species_id / count
  place / obs_date / time_of_day / photo_count / thumbnail_url

ObservationPhoto
  media_id / url / original_filename / mime_type / size_bytes

ObservationSessionInfo
  session_id / created_at / raw_text / status

ObservationDetail extends ObservationSummary
  version / behavior / raw_note / confidence / source / flags
  photos[] / session

ObservationListResponse
  items: list[ObservationSummary]

ObservationUpdateRequest
  place? / obs_date? / time_of_day? / species_label? / species_id?
  count? / behavior? / raw_note? / confidence? / flags?

SpeciesSearchItem
  species_id / canonical_chinese_name / scientific_name / aliases[]

SpeciesSearchResponse
  items: list[SpeciesSearchItem]
```

### 4.3 PostgreSQL 表设计

第 1 步创建 `observations` 及数据库基础设施。2.3 的 `0002` 引入 `species`，2.4 的
`0003` 引入 `sessions`、`photos` 和批次关联。当前迁移 head 为 D2 的 `0007`。

| 表 | 阶段 | 关键字段与约束 |
| --- | --- | --- |
| `observations` | 第 1 步 | `id UUID PK`、`sequence_no BIGINT GENERATED BY DEFAULT AS IDENTITY UNIQUE NOT NULL`（只用于稳定复现 v1 插入顺序）、`timestamp TIMESTAMPTZ NOT NULL`、v1 字段、`flags JSONB NOT NULL DEFAULT '[]'`、`user_id UUID NULL`；保留 `species TEXT NULL` 作为兼容展示值。 |
| `species` | 第 2.3 步 | `id UUID PK`（内部匹配键）、`canonical_chinese_name TEXT NOT NULL`、`scientific_name TEXT NULL`、`taxonomy_source TEXT NOT NULL`、`taxonomy_key TEXT NOT NULL`、`aliases JSONB NOT NULL DEFAULT '[]'`；`(taxonomy_source, taxonomy_key)` 唯一。 |
| `sessions` | 第 2.4 步 | `id UUID PK`、`created_at TIMESTAMPTZ`、`raw_text TEXT`、`status TEXT`、`user_id UUID NULL`；一次已确认提交一条，用于回溯整篇笔记的结果。 |
| `photos` | 第 2.4 步 | `id UUID PK`、`content_hash TEXT UNIQUE`、`storage_path`、`original_filename`、`mime_type`、`size_bytes`、第一候选名称/科学名/provider ID/置信度、`species_id NULL`、`session_id NULL`、`observation_id NULL`。一个 observation 可关联多张照片；一张照片只能被一个已确认批次和其中一条 observation 认领。 |
| `outings` | C5 | `id UUID PK`、`created_at TIMESTAMPTZ NOT NULL`、`title TEXT NOT NULL`、`place TEXT NULL`、`obs_date DATE NULL`。标题和上下文由用户填写，允许同日同地多趟。 |
| `outing_memos` | C5 | `id UUID PK REFERENCES sessions(id) ON DELETE RESTRICT` 使用首次确认 session 的 ID，`outing_id UUID NOT NULL REFERENCES outings(id) ON DELETE RESTRICT`，索引 `ix_outing_memos_outing_id`。本表保存已确认备忘的身份和归属，正文从首次 session 读回。 |
| `dialogue_write_audit` | D2 | `id UUID PK`（确认预览令牌）、`executed_at TIMESTAMPTZ NOT NULL`、`intent TEXT NOT NULL`（§6.26 六个写枚举的 CHECK）、`target_id UUID NOT NULL`（可指已删除对象）、`summary JSONB NOT NULL`。 |

第 2.3 步给 `observations` 增加
`species_id UUID NULL REFERENCES species(id) ON DELETE SET NULL`。匹配一律使用 `species_id`；
兼容 `species` 文本仍保存当时的显示/原始标签。2.3 只建立 schema，不写 observation 值。

第 2.4 步再给 `observations` 增加可空 `session_id` 外键；v1 CLI 创建的旧式单条记录继续为
NULL。`photos` 行代表已经由上传阶段保存到文件系统的媒体元数据；2.4 只认领和关联这些行，
不读取、复制或删除 `storage_path` 对应文件。

`0004` 给 `sessions` 增加可空的 `client_token UUID UNIQUE`、`confirmation_hash TEXT` 和
`confirmation_result JSONB`，给 `observations` 增加 `version INTEGER NOT NULL DEFAULT 1`，
约束版本为正数。已有观测和新建观测从 1 开始，旧批次令牌字段为空。回退到 `0003` 保留原有
业务数据及关系，移除令牌、确认响应快照和版本字段。

`0005` 给 `observations` 增加非空文本 `identity_status`，默认 `unmapped`，CHECK 约束取值见
§6.20。另加可空 UUID `unresolved_species_id`，保存确认时当前名录找不到的提交 ID，供复核。
`species_id` 继续是名录外键。降回 `0004` 移除两个新字段及 CHECK，保留旧字段及关联。

`0006` 创建 `outings`、`outing_memos`，给 `sessions` 增加可空的 `outing_memo_id UUID`
及 `fk_sessions_outing_memo_id`（`REFERENCES outing_memos(id) ON DELETE RESTRICT`）、索引
`ix_sessions_outing_memo_id`。升级保留全部既有行，新字段留空，无数据回填。回滚到 `0005`
先移除批次的索引、外键及列，再移除两张新表，保留旧表、已确认原文、令牌快照、观测和媒体。
回滚会丢失已创建的经历及其分组关系，保留分组需在回滚前用 C5 工具导出 `0006` 备份。

第 1 步数据库技术栈固定为 **SQLAlchemy 2.x + Alembic + psycopg 3**。应用和测试均从
`DATABASE_URL` 建立同步连接；本地 Docker 使用独立的 `vibirding` 数据库。Alembic 是 schema
的唯一演进入口，应用启动和正式迁移不得用 `Base.metadata.create_all()` 代替 migration；
`create_all()` 仅允许用于每个离线用例的临时 schema 初始化，且表结构须由 migration 测试
单独验证一致性。

### 4.4 数据一致性

- 确认写入以一个数据库事务提交 session、成功的观测和照片归属；每条观测用 savepoint
  隔离可预期的校验失败，失败记录到 `failed[]`，不能让已成功的条目回滚。
- 媒体文件先按哈希写入，DB 只提交引用；若 DB 失败，孤儿文件可由后续清理任务处理，
  不能伪称事务能覆盖文件系统。
- `user_id` 仅预留可空列；不得在 v2 引入认证系统。

---

## 5. 模块职责

| 模块 | 职责 |
| --- | --- |
| `agent/loop.py` | 保留 v1 的 `model → tool → model` 循环、预算、trace、容错；不感知 PostgreSQL/FastAPI。 |
| `tools/registry.py` | 统一工具注册、pydantic 校验、写入权限闸、执行和 `{ok, output}` 归一化。 |
| `memory/log.py` | 兼容层，只暴露 `append()` / `query()`；从 JSONL 实现替换为 repository。 |
| `db/session.py` | 只负责 engine、session factory、事务边界和测试注入。 |
| `db/models.py` | SQLAlchemy ORM 表映射，不能包含 LLM 或 HTTP 行为。 |
| `db/repository.py` | 执行查询与持久化，把 C1 的共享条件转换为 SQL 谓词；不格式化给模型看的文本。 |
| `services/taxonomy.py` | 第 2.3/3.7 步：eBird 名录适配/导入、名称映射，以及给 Web 使用的本地名录查询。 |
| `services/media.py` | 第 3.1 步 / B4：流式限制上传大小、校验 JPEG、按 SHA-256 保存并去重，提供磁盘定位、旧路径兼容与对外 URL。 |
| `services/parse.py` | 第 2.1/2.2 步：文本拆分、照片预处理与草稿构造；解析阶段不写 observations。 |
| `services/quick_memo.py` | C3：引用原文拆分观测、解析出行上下文和数量、调用本地名录；产生待确认工作稿。 |
| `services/memo_review.py` | C4：定义候选来源、确认输入和批次快照，并校验来源引用。 |
| `services/outings.py` | C5：经历请求/响应模型和显式创建，回看由 `ObservationReadService` 提供。 |
| `services/dialogue_query.py` | D1：校验意图并解析白名单条件，交给 C1 读服务执行。 |
| `services/dialogue_write.py` | D2：校验六类写意图，复用 D1 条件解析与 C 系列写服务，持有待确认状态及审计事务。 |
| `tools/bird_id.py` | 保留 v1 `run()` 文本工具契约，并提供结构化 `identify()` 给批处理服务复用。 |
| `services/matching.py` | 第 2.3 步：按 `species_id` 关联图文，只输出可解释的 dry-run 方案。 |
| `services/batch.py` | 第 2.4 步 / C4：在一个事务内创建确认批次，以 savepoint 逐条写入。C4 同时提交来源、工作稿、结果和续办关系。 |
| `services/assembly.py` | 第 2.5 步：消费 dry-run 结果，复制并补全草稿、合并未匹配照片，输出统一确认前的 `ParseResult`；不写库。 |
| `services/preview.py` | 第 3.2 步：校验并读取 `media_ids`，按请求顺序构造照片输入，编排拆分、识别和预览组装；只读数据库。 |
| `services/observations.py` | 第 3.4–3.6 步：构造观测安全读模型，并在事务内执行单条编辑或删除。 |
| `services/observation_query.py` | C1：定义观测读服务条件，把 Web 和 CLI 的各自输入转换为可复用的过滤条件。 |
| `api/app.py` | 第 3.1 步起：FastAPI 应用工厂、路由装配、依赖注入和 HTTP 错误映射；不直接嵌入业务 SQL。 |
| `api/deployment.py` | B1/B2：生产服务工厂，装配同源前端、探针和浏览器访问限制，并在启动阶段执行 Alembic。 |
| `api/diagnostics.py` | B3：HTTP 关联、固定错误响应、服务日志字段白名单。 |
| `scripts/backup.py` | B4：在维护锁与同一数据库快照内导出，隔离校验备份并恢复到空目标库。 |
| `frontend/` | 第 3.9–3.12 步：输入预览确认和记录管理；不重复后端规则。 |

---

## 6. 关键契约

### 6.1 继承的 agent / 工具契约

```python
class LLMClient:
    def complete(self, messages: list[dict], tools: list[dict] | None = None) -> ModelResponse

ToolManager.execute(name, input, ctx) -> ToolResult
run_agent_turn(messages, tools, llm, permissions, budget, trace, on_event=...) \
    -> tuple[list[dict], str]
permissions.check(tool_name, risk, input) -> "allow" | "deny" | "always"
```

这些契约继续 provider 中立。DeepSeek/OpenAI 特有的消息和 tool-call 翻译只能留在
`llm/deepseek_client.py`；不使用 SDK 自动函数执行。

### 6.2 第 1 步 Log 兼容契约

```python
log.append(obs: Observation) -> None
log.query(place=None, species=None, date_range=None) -> list[Observation]
```

第 1 步必须保留以下 v1 可观察语义：

- `place` / `species` 是大小写敏感的**子串**过滤；SQL 实现必须转义 `%`、`_`，不能意外采用 SQL 通配符语义。
- `date_range` 使用 `"start..end"`；不含 `..` 的值不做日期过滤；有日期过滤时 `obs_date is NULL` 不匹配。
- 结果维持插入顺序；空库返回 `[]`。
- JSONL 的“坏行静默跳过”不再模拟：数据库约束与事务保证不会写出坏行。因为没有历史 JSONL 数据，这不是迁移兼容问题。

`ReadLogTool` / `AppendLogTool` 的工具名、schema、risk、给模型的描述和文本输出在第 1 步不变；
`AppendLogTool` 仍由它生成机器字段，只是 ID 改为完整 UUID 字符串。

### 6.3 第 2.1 步文本拆分契约

```python
TextSplitService.split(
    text: str,
    reference_date: date | None = None,
) -> list[DraftObservation]
```

- 服务通过 provider-neutral 的 `LLMClient.complete()` 做一次模型调用，并声明无副作用的
  `return_text_split` 返回工具；模型必须用该工具返回结构化参数，服务不执行任何外部工具。
- 模型返回 `shared_context`（`place` / `obs_date` / `time_of_day`）和
  `observations[]`。每条 observation 可省略共享字段以继承上下文，也可显式提供自己的值覆盖它。
- `reference_date` 默认取本地当天，仅用于把“今天/昨天”等相对日期解析成 `YYYY-MM-DD`；
  离线测试必须显式传固定日期，避免随运行日变化。
- 服务按原顺序生成 `draft-1`、`draft-2`……作为本次响应内的 `client_draft_id`；
  第 2.1 步固定 `species_id=None`、`photo_ids=[]`，且绝不写数据库。
- 每条 `raw_note` 保存只与该条观测有关的原文片段；`source="user"`。无法确定物种或存在
  歧义时必须令 `needs_confirmation=True`，不得编造物种。
- 空白输入、缺少/重复返回工具调用、错误工具名、空 observations 或不符合 schema 的参数
  都抛出 `TextSplitError`，不返回看似成功的部分结果。

### 6.4 第 2.2 步照片预处理契约

```python
BirdIdTool.identify(image_path: str) -> BirdIdResult
PhotoPreprocessService.preprocess(
    photos: list[PhotoInput],
) -> list[PhotoIdentification]
```

- `BirdIdTool.identify()` 复用现有图片预检、上传和轮询逻辑，直接返回结构化候选；旧的
  `run()` 继续输出给模型阅读的中文文本，不改变工具名、schema、risk 或成功/失败语义。
- 每个懂鸟目标最多保留前三个候选，并将 `中文名|英文名|拉丁名` 拆成独立字段；置信度保留
  懂鸟原始 0~100 百分制，不换算成 0~1。
- 批处理保持输入顺序且每张照片恰有一个结果。一张照片检测出多只鸟时，只取第一目标的
  第一候选；其他候选只停留在 adapter 结果中，不进入自动匹配输入。
- 单张照片失败不得中止其他照片：传输/结构错误输出 `failed + warning`；正常返回但未识别出
  候选输出 `unrecognized + warning`。重复 `photo_id` 整批拒绝，空输入返回空列表。
- 本切片不调用 LLM、不做 taxonomy 映射、不匹配文本、不访问数据库，也不创建/复制/改名照片。

### 6.5 第 2.3 步名录与 dry-run 匹配契约

名录来源固定为 **eBird Taxonomy 当前版本**；当前官方版本为 v2025。通过 eBird API
`GET /v2/ref/taxonomy/ebird?cat=species&fmt=json&locale=zh_SIM` 获取，只导入
`category="species"`；`taxonomy_source="ebird"`，稳定外部键使用 `speciesCode`，中文规范名、
科学名分别使用 `comName` / `sciName`。年度更新通过相同 key 幂等更新，不因名称变化生成新 ID。

```python
EbirdTaxonomyAdapter.fetch_entries() -> list[SpeciesCatalogEntry]
TaxonomyService.import_entries(entries) -> list[SpeciesRecord]
TaxonomyService.plan_import(entries) -> TaxonomyImportPlan
TaxonomyService.resolve_many(lookups) -> list[TaxonomyResolution]
DryRunMatchingService.plan(
    drafts: list[DraftObservation],
    photos: list[PhotoIdentification],
) -> DryRunMatchPlan
```

- 名称匹配先做 Unicode NFKC、首尾清理、连续空白折叠和大小写归一；只做确定性的精确匹配，
  不做模糊猜测。优先级依次为科学名、规范中文名、别名；同一级命中多条时返回 ambiguous。
- 物种名录导入允许更新名称和 aliases，但 `(taxonomy_source, taxonomy_key)` 对应的内部 UUID
  保持不变；同一导入批次出现重复外部 key 时整批拒绝。正式导入入口为
  `python scripts/import_ebird_taxonomy.py`，使用分批 PostgreSQL upsert，避免逐条提交。
- 导入 CLI 的 `--dry-run` 使用同一 eBird 下载、解析、重复键校验和别名清理路径，只读取名录。
  `TaxonomyImportPlan` 报告 `added`、`updated`、`skipped`。相同外部键比较规范中文名、
  科学名和整理后的 aliases，完全相同的物种归为跳过。非 species 条目仍在解析时过滤，
  不计入三项。预演结果以读取时的数据库快照为准。
- 文本草稿和已识别照片分别解析为 `species_id`。照片只有在该 ID 恰好对应一条文本草稿时
  才输出 matched；没有文本草稿为 unmatched；对应多条文本草稿为 ambiguous。
- 同种多张照片分别指向同一 `client_draft_id`；数量仍以文本为准，dry-run 不读取照片数量。
- 未识别、识别失败、名录未映射和歧义均保留明确状态与 warning，禁止退回中文字符串匹配。
- 本切片允许写入/更新 `species` 名录；不得写 observations，不修改输入草稿的 `species_id` /
  `photo_ids`，不为 unmatched 照片创建草稿。

### 6.6 第 2.4 步批量确认写入契约

```python
PhotoRepository.add(metadata: PhotoMetadataInput) -> None
BatchWriteService.confirm(batch: ConfirmedBatch) -> BatchWriteResult
```

- `confirmed` 必须严格为 `True`；否则在打开数据库事务前抛出 `BatchConfirmationError`，不得
  创建 session、observation 或照片关联。空 observations、重复 client draft ID、重复
  media ID 属于批次级错误，整批拒绝。
- `media_ids` 必须全部对应已存在、尚未被其他 session 认领的 photos 行。确认事务先以
  `SELECT ... FOR UPDATE` 锁定它们，再创建 session 并把这些照片归入本批；未知或已被认领
  的 media ID 属于批次级错误，外层事务整体回滚。
- 每条草稿在独立 savepoint 内验证并写入。草稿引用批次外照片、重复引用已由前一成功草稿
  认领的照片时，仅该草稿进入 `failed[]`；其他草稿继续。D3 起不存在的物种 ID 按 §6.20 保存为待复核。
- 成功项生成完整 observation UUID/UTC timestamp，保存 `session_id`、`species_id`、兼容
  species 显示名和 v1 字段；其照片写入 `observation_id`。同一草稿可关联多张照片。
- session 最终状态为 `completed`、`partial` 或 `failed`；即使所有草稿失败，也保留已确认
  的 session 和失败结果用于审计。`created[]` / `failed[]` 始终同时返回。
- 事务外异常回滚整个批次；只有已归一化的逐条领域/约束错误允许部分成功。2.4 不为未使用
  的 media 自动建 observation，那是 2.5 的职责。

### 6.7 第 2.5 步未匹配照片草稿契约

```python
ParseAssemblyService.assemble(
    drafts: list[DraftObservation],
    photos: list[PhotoIdentification],
) -> ParseResult
```

- 服务内部调用第 2.3 步 dry-run 匹配，并复制输入对象后组装结果；不得修改调用方的草稿/
  照片，也不得写数据库。重复 `client_draft_id` 或重复 `photo_id` 整批拒绝。
- 已解析文本草稿补上 `species_id`；匹配成功的照片 ID 归入对应草稿。无法解析或有歧义的
  文本草稿标记 `needs_confirmation=True`，匹配失败原因继续保留在 `warnings`。
- 只有状态为 `unmatched` 且已经解析到唯一 `species_id` 的照片才能自动生成草稿；unmapped、
  ambiguous、unrecognized、failed 照片不得猜测物种或创建记录。
- 同一 `species_id` 的多张未匹配照片合并到一条草稿，顺序由该物种第一张照片在输入中的
  位置决定；草稿 ID 使用不与现有 ID 冲突的 `photo-draft-N`。
- 自动草稿 `source="bird_id"`、`count=None`、`confidence=None`，带
  `auto_created_from_unmatched_photo` flag，并固定 `needs_confirmation=True`。地点、日期、时段
  只有在所有文本草稿的该字段完全一致时才继承，否则留空，禁止取第一条猜测共享上下文。
- `unmatched_photos` 为每张自动处理的照片保留 `photo_id -> client_draft_id` 对应关系；生成的
  草稿与普通文本草稿一起进入统一预览。2.5 本身不调用 2.4 写入服务，用户明确确认后才落库。

### 6.8 HTTP API 契约（第 3 步）

```text
POST   /api/media
       multipart photo -> {media_id, hash, url}

POST   /api/parse
       {text, media_ids[]} -> {draft_observations[], unmatched_photos[], warnings[], job_status}

POST   /api/observations
       {text, media_ids[], observations[], confirmed, client_token?} -> {session_id, created[], failed[]}

GET    /api/observations?limit=&place=&species=&date_from=&date_to=
GET    /api/observations/{id}
PATCH  /api/observations/{id}
DELETE /api/observations/{id}
GET    /api/species?q=
```

`POST /api/parse` 无写 observation 副作用；`POST /api/observations` 是用户确认后的批量写入。
`created[]` 和 `failed[]` 必须始终同时存在，即使其中一个为空。

### 6.9 第 3.1 步 FastAPI 媒体上传契约

```python
MediaStorageService.store(
    stream: BinaryIO,
    original_filename: str,
    mime_type: str,
) -> StoredPhoto

POST /api/media
multipart field: photo
-> 201 MediaUploadResponse             # 新文件
-> 200 MediaUploadResponse             # 相同内容复用
```

- 应用使用 `create_app(session_factory=None, media_dir=None)` 工厂，以便正式运行读取
  `DATABASE_URL` / 根目录 `media/`，测试注入临时数据库 schema 和临时目录。3.1 不启用 CORS，
  后续确定 React 开发/部署来源时再配置明确 allowlist。
- 只接受声明为 `image/jpeg`（兼容 `image/jpg`）且文件头为 JPEG 的非空文件；上限固定为
  2 MiB，与现有懂鸟接口约束一致。读取必须分块并在超过上限时立即失败，不能先把任意大文件
  全部读入内存。
- 服务计算文件字节的 SHA-256，最终文件名固定为 `<hash>.jpg`，不得使用原始文件名拼路径；
  `original_filename` 只保存去除目录后的审计名称。临时文件与最终文件必须都限制在注入的
  media 根目录内。
- `photos.content_hash` 是去重键。同一内容重复上传返回已有 `media_id` 和相同 URL，数据库只
  保留一行，文件系统只保留一份；首次上传返回 201，复用返回 200。
- B4 起数据库保存相对媒体根的 `<hash>.jpg`、原始名称、规范 MIME 和实际字节数，兼容规则见
  §6.19；上传不调用懂鸟，不写候选/
  `species_id`，不创建 session 或 observation。
- 返回 URL 为 `/media/<hash>.jpg`，由 FastAPI 媒体路由只读提供。非法 MIME 返回 415，
  空文件或伪 JPEG 返回 400，超过上限返回 413；失败不得留下临时文件或 photos 行。
- 文件系统与 PostgreSQL 无法共享事务：文件写成功而 DB 发生不可恢复错误时可能留下哈希命名
  的孤儿文件，后续清理任务可安全识别；不得声称数据库 rollback 能删除文件。
- `python scripts/cleanup_orphan_media.py` 递归扫描配置的媒体根，默认仅报告路径、字节数和
  判定理由。所有 `photos` 行都保护第 6.19 节所列路径，包括尚未归属或已
  解除观测关联的照片。仅无引用、距最近内容或元数据变更至少 24 小时的普通文件可列为候选。
- 显式传 `--apply` 才删除。脚本用 POSIX 目录文件描述符扫描和删除，拒绝符号链接作为根目录，
  跳过子目录和文件中的符号链接及其他特殊文件。删除前重新核对文件身份与时间。
- 上传事务在发布哈希文件之前获取 PostgreSQL 共享事务级 advisory lock，清理执行使用同一个
  锁的排他模式，获取后再读取引用和删除。上传之间仍可并发，清理不会与正在发布的文件竞争。

### 6.10 第 3.2 步 FastAPI 解析预览契约

```python
ParsePreviewService.parse(
    text: str,
    media_ids: list[UUID],
) -> ParseResult

POST /api/parse
{"text": str, "media_ids": list[UUID]}
-> 200 ParseResult
```

- `ParseRequest` 禁止额外字段，`text` 与 `media_ids` 都必须出现；允许纯文本或纯照片，但二者
  不能同时为空。一个请求内 `media_ids` 不得重复，结构错误由 FastAPI/Pydantic 返回 422。
- 所有媒体必须先从 `photos` 表查到，未知 ID 返回 404，并且必须发生在调用 DeepSeek 或懂鸟
  之前。数据库结果重新按请求中的 ID 顺序排列，照片处理顺序不能依赖 SQL 返回顺序。
- 有非空文本时只调用一次 `TextSplitService.split()`。纯照片请求不调用 LLM。预览按第 6.19 节
  定位各媒体原件，用查到的路径构造 `PhotoInput` 交给 `PhotoPreprocessService`，再由
  `ParseAssemblyService` 完成名录解析、图文匹配和未匹配照片自动建草稿。
- 整个端点同步执行并返回 `job_status="completed"`。单张照片无法读取、未识别或懂鸟失败时，
  沿用 2.2/2.5 语义，以 warning/状态进入成功的 200 预览，不让其他照片或文本草稿丢失。
- 模型调用失败或模型没有返回合规拆分结构时返回 502；请求自身的批次语义错误返回 400。
  已存在但文件缺失的媒体不伪装成 404，而是作为该照片的识别失败出现在预览 warning 中。
- `create_app(session_factory=None, media_dir=None, parse_service=None)` 允许测试注入完整预览服务；
  正式服务在文本分支实际运行时才构造 DeepSeek 客户端。缺少模型配置时，独立上传和纯照片预览
  仍可运行；识别失败文案和故障诊断见 §6.17。
- 3.2 只读取 `photos` / `species`：不缓存识别候选，不修改媒体元数据，不创建 session 或
  observation。重复 parse 可以重新计算但不能产生数据库副作用；确认写入仍只属于后续
  `POST /api/observations`。

### 6.11 第 3.3 步 FastAPI 批量确认写入契约

```python
POST /api/observations
{
    "text": str,
    "media_ids": list[UUID],
    "observations": list[DraftObservation],
    "confirmed": StrictBool,
    "client_token": UUID | None,
}
-> 201 BatchWriteResult
```

- HTTP 使用独立 `ObservationCreateRequest`，禁止额外字段且不暴露预留的 `user_id`；路由只负责
  将 `text` 映射为内部 `ConfirmedBatch.raw_text`、传递 `client_token` 并调用
  `BatchWriteService.confirm()`，不得在
  API 层复制事务或照片归属规则。
- `confirmed` 必须是 JSON 布尔值 `true`；`false` 返回 400，字符串 `"true"` / `"yes"` 等
  宽松真值返回 422。未明确确认时不得创建 session、observation 或媒体关联。
- `observations` 至少一条；支持纯文本和纯照片确认，所以 `text` 可以为空，但此时
  `media_ids` 必须非空。`text` 与 `media_ids` 同时为空、结构/类型错误或空 observations 返回
  422。内部 `ConfirmedBatch.raw_text` 同步放宽为空字符串以保存真实的纯照片原始输入。
- 请求级重复 media/draft ID 返回 400；未知 media ID 返回 404；媒体已属于其他 session 返回
  409。以上批次级失败必须整体回滚，不创建新的 session。
- 一旦批次确认被接收，即创建审计 session 并返回 201。每条草稿继续使用 2.4 的 savepoint
  语义：有效项进入 `created[]`，照片引用等单条错误进入 `failed[]`；部分成功乃至全部
  草稿失败仍是 201，因为对应的 confirmed session 已经创建并记录 partial/failed 状态。
- `created[]` 和 `failed[]` 始终同时出现并保持各自的输入顺序。成功 observation 保存编辑后的
  草稿字段，照片关联到同一 session 和对应 observation；本切片不删除媒体文件。
- `create_app(session_factory=None, media_dir=None, parse_service=None, batch_service=None)` 允许
  HTTP 测试注入固定时间/ID 的写入服务；正式应用直接用同一个 session factory 构造默认
  `BatchWriteService`。旧调用可以省略令牌或传 null，此时每次请求独立写入，客户端不可用其重试。
- 令牌对应一次确认。服务端以 `sessions.client_token` 唯一约束在同一事务内竞争令牌，再认领媒体
  和写入记录。提交时将结构化请求（除令牌）的按键排序 JSON 的 SHA-256 与完整
  `BatchWriteResult` 一同保存。相同令牌、相同载荷重放原 201 结果，包括部分或全部失败项；
  之后编辑或删除观测也不改变该历史响应。同令牌改载荷返回 409。事务失败会释放令牌，
  后续可安全重试。不同令牌遵循普通写入及照片归属规则。

### 6.12 第 3.4 步 FastAPI 观测读取契约

```python
GET /api/observations
    ?limit=20
    &place=<substring>
    &species=<substring>
    &species_id=<uuid>
    &date_from=YYYY-MM-DD
    &date_to=YYYY-MM-DD
    &cursor=<token>
-> 200 ObservationListResponse

GET /api/observations/{observation_id}
-> 200 ObservationDetail
-> 404
```

- 列表默认 `limit=20`，范围 1–100；参数类型或日期格式错误返回 422，`date_from > date_to`
  返回 400。空白 place/species 等同未筛选；非空 place/species 对已确认时保存的展示文本做
  大小写敏感子串过滤，并将 `%` / `_` 当普通字符，不能改变 v1 查询语义。
- 列表按 `observations.sequence_no DESC` 返回最新记录，独立于 v1 `Log.query()` 的正序兼容
  契约。C2 扩展查询参数及响应信封，见 §6.18。`items` 只表示本次实际返回值。
- `ObservationSummary` 只提供管理列表所需字段；`species` 数据库兼容列对外命名为
  `species_label`。`photo_count` 是关联照片数，`thumbnail_url` 取按内容哈希稳定排序后的首张
  照片；没有照片时分别为 0 / null。
- 详情补充单条 `raw_note`、behavior/confidence/source/flags、当前正整数 `version`、全部关联
  照片和可空 session。
  session 只公开 ID、创建时间、整篇 `raw_text` 和状态；v1 单条记录返回 `session=null`。
- 照片只公开 `media_id`、`/media/<hash>.jpg` URL、原始文件名、MIME 和大小；不得泄露
  `storage_path`、候选 provider 字段、session/observation 外键或 `user_id`。照片按
  `content_hash` 稳定排序；当前 schema 不承诺还原原始上传顺序。
- 列表使用一次观测查询和一次批量照片查询，禁止逐条 N+1 读取；详情允许分别读取一条观测、
  其照片和可选 session。两个端点都直接查询 PostgreSQL，不调用 LLM/懂鸟/eBird 网络，不修改
  任意数据库行或媒体文件。

### 6.13 第 3.5 步 FastAPI 观测编辑契约

```python
PATCH /api/observations/{observation_id}
Content-Type: application/json
ObservationUpdateRequest
-> 200 ObservationDetail
-> 404  # observation 或请求引用的 species_id 不存在
-> 409  # 编辑版本不符
-> 422  # 空补丁、未知/不可编辑字段、字段类型或日期格式错误
```

- 请求是局部更新：省略字段保持原值；显式 JSON `null` 清空对应可空字段。允许编辑
  `place`、`obs_date`、`time_of_day`、`species_label`、`species_id`、`count`、`behavior`、
  `raw_note`、`confidence`、`flags`。`raw_note` 和 `flags` 不可为 null，但可分别为空字符串和
  空列表；请求必须带从详情读到的正整数 `version`，并至少包含一个允许编辑的字段。
- 不允许通过此端点修改 `observation_id`、`timestamp`、`source`、`session`、照片、`user_id`
  或 `sequence_no`；额外字段统一返回 422。3.5 不上传、转移、解除关联或删除媒体文件。
- `obs_date` 非 null 时必须是 ISO `YYYY-MM-DD`，落库继续保存同格式文本。`species_id` 非 null
  时必须引用已有名录行，否则返回 404 且整次更新回滚。
- 为避免展示文字和内部物种键悄悄错配：只提交 `species_label` 而省略 `species_id` 时，更新
  展示文字并自动清空原 `species_id`；只要提交非 null `species_id`，该 ID 就是物种真值，
  展示文字统一采用名录行的规范中文名，即使请求同时给了其他 label；显式提交
  `species_id=null` 只清除规范化关联，`species_label` 是否改变仍由请求决定。
- 服务在一个数据库事务内用行锁读取并核对版本，版本不符返回 409「记录已更新，请刷新」。
  成功时和业务字段一起递增版本并提交；失败不产生部分字段更新。成功后返回与
  3.4 完全相同的 `ObservationDetail`，其中照片和 session 只读回显，记录的 `timestamp`、
  `sequence_no` 及列表顺序保持不变。该端点不调用 LLM/懂鸟/eBird 网络。

### 6.14 第 3.6 步 FastAPI 观测删除契约

```python
DELETE /api/observations/{observation_id}
-> 204  # 成功，无响应体
-> 404  # observation 不存在或已删除
-> 422  # observation_id 不是 UUID
```

- 删除只针对目标 `observations` 行；服务在一个数据库事务内用行锁确认目标仍存在，然后删除。
  重复删除不会伪装成功，第二次返回 404。该端点不接受请求体，也不提供批量删除。
- 目标关联的 `photos` 行和哈希命名媒体文件必须保留。既有外键 `ON DELETE SET NULL` 只把这些
  photo 的 `observation_id` 清空；`session_id` 保持不变，所以原始批次仍可审计，照片也不会被
  自动视为可供另一批次重新认领的全新媒体。
- 目标所属 `sessions` 行、同 session 的其他 observation、`species` 名录和其他业务数据不得
  改动。session 的 completed/partial/failed 表示当时确认写入的结果，不因后续管理删除而重算。
- 成功使用标准 HTTP 204，响应体为空；删除后列表不再返回目标，详情、编辑和再次删除均返回
  404。该端点不调用 LLM/懂鸟/eBird 网络，也不删除或改写媒体文件。

### 6.15 第 3.7 步 FastAPI 物种查询契约

```python
GET /api/species?q=<query>&limit=20
-> 200 SpeciesSearchResponse
-> 400  # q 去除首尾/重复空白后为空
-> 422  # 缺少 q、q 超过 100 字符、limit 不在 1–50 或类型错误
```

- `q` 必填，先做 NFKC Unicode 规范化、折叠连续空白并去除首尾空白；规范化后为空返回 400。
  `limit` 默认 20，允许 1–50。响应使用 `{items: [...]}` 信封；没有匹配是 200 空列表。
- 查询同时覆盖 `canonical_chinese_name`、可空 `scientific_name` 和 `aliases` 数组中的每个别名，
  使用大小写不敏感子串匹配；`%`、`_` 等 SQL 通配符必须按普通字符处理。
- 排序按确定性相关度进行：规范中文名完全匹配、科学名完全匹配、别名完全匹配、规范中文名
  前缀、科学名前缀、别名前缀、普通子串；同级按规范中文名、科学名、taxonomy key 和 UUID
  稳定排序。limit 在排序后截取。
- `SpeciesSearchItem` 只公开 `species_id`、规范中文名、可空科学名和别名，不暴露或要求前端理解
  `taxonomy_source/taxonomy_key`。返回的 `species_id` 可直接用于 3.5 PATCH。
- 查询直接在 PostgreSQL 完成过滤和 limit，不把 11,167 条名录全部加载进应用内存；不调用
  LLM/懂鸟/eBird 网络，不修改名录或任何其他业务表。

### 6.16 B1 生产服务与探针契约

- `vibirding.api.deployment:create_service_app` 是 Uvicorn 生产服务工厂。它要求已构建的
  `frontend/dist`，在 `/`、`/observations`、`/life-list`、`/outings`、`/dialogue-query` 提供
  `index.html`，在 `/assets/` 提供构建资源。
  `/api/`、`/media/` 和文档仍由原路由处理。缺失资源和其他未注册路径返回原生 HTTP 404。
  Vite 开发模式继续使用 `api.app:create_app` 与现有代理；该业务工厂支持可选 lifespan 注入。
- 生产服务在接收 HTTP 请求前，对 `DATABASE_URL` 指向的库运行 `alembic upgrade head`。
  迁移与 PostgreSQL 事务级 advisory lock 共用同一连接和事务，串行化该入口的并发启动。
  空库建表，旧版库前向升级，到达 head 的库可重复启动。head 取自镜像内的迁移脚本（当前 `0007`）。
- `GET /healthz` 返回 `200 {"status":"alive"}`，无需访问 PostgreSQL。
  `GET /readyz` 读取 PostgreSQL 中的 Alembic 版本，返回 `status`、`db_revisions`、
  `expected_revision`、`build_type`、`build_sha`。当前版本恰为 head 时，返回 `200` 与
  `status="ready"`；连接或查询失败时返回 `503` 与 `status="db_unavailable"`、
  `db_revisions=null`；版本不匹配时返回 `503` 与 `status="migration_not_at_head"`。
  探针禁止缓存，独立于业务 OpenAPI。
- 镜像通过 `VIBIRDING_BUILD_SHA` 构建参数注入实际提交 SHA，并作为运行环境变量读取。
  提供 SHA 时 `build_type="release"`；未提供时 `build_type="development"` 且
  `build_sha=null`。B3 只接受完整的 40 位小写十六进制 Git SHA，其他值按开发构建处理。
  运行过程无 Git 依赖。就绪探针只回显迁移脚本中声明的版本，未知版本返回 `db_revisions=null`。
- 无 HTTP 响应时通过进程或容器状态识别应用尚未监听，再看启动日志定位原因。启动时无法连接
  PostgreSQL 会记录 `status=db_unavailable`，已经连接但迁移或版本校验失败会记录
  `status=migration_failed`，两者都终止启动。成功启动后遇到 DB 故障，存活探针仍为 200，
  就绪探针报告 503。浏览器按 §6.17 展示状态及恢复操作。
- Compose 根据 PostgreSQL TCP 健康状态启动 `app`，再使用 `/readyz` 检查应用健康。
  复用 `vibirding_postgres_data`，新增 `vibirding_media_data` 挂载在镜像固定的 `/app/media`。
  应用以固定非 root UID/GID `10001` 运行，卷内文件可跨镜像构建继续访问。B2 起部署监听和
  端口遵循 §6.22。凭证通过环境变量注入，变量用法见 [README](../README.md)。

### 6.17 B3 Web 诊断与日志契约

- 进入应用的 HTTP 请求一律使用 `X-Request-ID`。仅单个、标准小写连字符 UUIDv4 沿用；
  缺失、重复或形状无效时生成 UUIDv4。请求上下文和响应头使用同一 ID，包含校验失败和探针。
  浏览器每次 API 调用生成新的 ID，预览或确认重试也生成新的 ID，确认的 `client_token` 仍按
  §6.11 重用。应用未监听或网关未转发到应用时没有应用响应头，浏览器仍可显示发出的 ID。
  代理可沿用请求头并透传响应头，ID 仅作检索线索。
- API 非 2xx 错误使用 `{"detail": str, "category": str, "status": str}`，各类 HTTP 状态、
  机器状态和文案见下表。Web 请求错误保留原有 4xx 状态，使用固定校验/业务文案及
  `status="rejected"`。422 文案为「请求格式不正确，请检查输入后重试。」。未知资源错误
  说明应检查的对象，不回显查询值。版本冲突保留「记录已更新，请刷新」。
  B1 探针保留 §6.16 的专用响应。单图失败沿用 200 的 `warnings[]`，其余成功业务响应不变。

| 类别 | 条件及状态 | 用户可见说明及操作 |
| --- | --- | --- |
| Web `web` | 请求未到应用，浏览器无法连接或收到网关错误 | 「无法连接 Web 服务，请检查页面连接或服务是否已启动，再重试。」；通过进程状态和启动日志判断应用是否监听。 |
| Web `web` | 意外应用错误，500 `failed` | 「Web 服务处理失败，请稍后重试；若仍失败，请用请求 ID 定位。」 |
| DB `db` | 业务库访问异常，503 `db_unavailable` | 「数据库暂时无法访问，请稍后重试；若仍失败，请检查数据库和就绪探针。」 |
| DB `db` | B1 的 `migration_failed`、`migration_not_at_head` | 启动失败或就绪 503；检查迁移和对应构建版本，恢复后重试。 |
| 模型 `model` | 初始化、请求或结构校验失败，502 `failed` | 初始化「文字整理模型暂时不可用，请检查模型服务配置后重试。」；请求「文字整理模型请求失败，请稍后重试。」；结构「文字整理模型返回的格式无效，请重试整理；若仍失败，请检查模型服务。」 |
| 识别 `recognition` | 单图失败，200 警告，日志结果 `failed` | 「照片识别失败，请检查照片或稍后重试整理，也可手动指定物种。」；预览在零草稿时仍显示警告，可用整理请求的响应头定位。无鸟种使用独立的 `unrecognized` 诊断结果和既有识别提示。 |

- `api/diagnostics.py` 集中发出诊断，只接受固定阶段和结果词。字段为 `stage`、`category`、
  `status`、`elapsed_ms`、`request_id`（请求内）、`http_status`（有响应时）。解析/确认
  分别记录 `parse`/`confirm`，模型子阶段为 `model_init`、`model_request`、`model_structure`，
  识别阶段为 `recognition`。探针记录 B1 的 `alive`、`ready`、`db_unavailable` 和
  `migration_not_at_head`，启动沿用 `migrating`、`ready`、`db_unavailable` 和
  `migration_failed`。无 HTTP 请求的启动日志没有请求 ID。浏览器确认失败仍可重试同一批次。
- 服务进程关闭带原始路径或查询串的访问日志与 ASGI trace，压制依赖的原始诊断。
  应用日志和错误响应禁止包含正文、地点、原文件名、媒体哈希、凭证、请求路径/查询串、
  原始异常或校验输入。Vite 开发代理失败时记录 `stage=proxy`、`category=web`、
  `status=failed`、`http_status=502` 和可用的有效关联 ID。部署网关使用同一字段边界。
  CLI 原文回显与 agent trace 归独立后续工作；备份清单尚无入口，B4 的清单及其中的哈希留在
  受保护备份包内，Web 日志只记录允许字段。

---

### 6.18 C1/C2 观测读服务、游标及组合筛选契约

| 类型 | 字段与语义 |
| --- | --- |
| `ObservationFilters` | `place`、`species_label`、`date_from`、`date_to` 为可空文本，`require_obs_date: bool` 表示仅排除 NULL。`species_id: UUID \| None` 按观测保存的规范身份精确匹配。 |
| `ObservationPage` | `limit: int = 20`，范围 1–100。`offset: int = 0` 仍只接受 0。 |
| `ObservationCursor` | `sequence_no: int` 是上一页最后一条的排他边界，`filters_digest: str` 绑定生效的筛选条件。 |
| `ObservationListQuery` | 包含 `filters: ObservationFilters`、`page: ObservationPage` 及可空 `cursor: ObservationCursor`，由 `ObservationReadService.list_observations` 消费。 |

- `GET /api/observations` 在 §6.12 参数上增加可选的 `species_id` 和 `cursor`。
  `ObservationListQuery.for_web` 把日期转为 ISO 文本并校验范围，去除地点和展示名两端空白。
  UUID 格式非法返回 422，合法 UUID 无命中返回空页。HTTP `offset` 仍作为未知参数忽略，保持
  C1 的行为。所有成功响应包含 `{items, next_cursor, has_more}`。
- 所有筛选条件取交集。`species_id` 直接匹配观测外键，无规范 ID 的旧标签不会命中。
  `species` 和地点沿用大小写敏感的字面子串，转义 `%`、`_` 和转义字符。`species` 对有
  或无规范 ID 的记录均按保存的展示值匹配。响应原样保留 `species_label`，用已有的
  `species_id` 区分规范物种与自由标签；无展示值也无 ID 时标为待确认。读取不会回填或改写标签。
  日期范围对原始 `obs_date` 文本进行包含端点的比较，坏日期仍按文本比较。任一日期界限
  排除 NULL，无日期条件时保留 NULL 和坏日期。
- 游标使用无填充的 Base64URL 编码，内容是带版本的 JSON 数组
  `[1, sequence_no, filters_digest]`。摘要是生效筛选条件的规范 JSON（键排序，UUID 为标准文本）
  的 SHA-256，包含地点、展示标签、规范 ID、日期界限和 `require_obs_date`；页大小与详情选择
  不参与绑定。游标是只读查询边界，无需密钥或会话。格式非法、版本不识别或摘要不符时返回
  B3 错误信封及 400「分页游标无效，请从第一页重新查询。」。
- SQL 使用唯一的 `sequence_no DESC`，有游标时加 `sequence_no < cursor.sequence_no`。
  服务读取 `limit + 1` 条判断 `has_more`，只为本页 `items` 批量取照片。后面仍有记录时
  以本页最后一条生成 `next_cursor`，末页与空页为 `null`。后续页无需读取边界记录，故翻页
  期间插入更新记录或删除已读记录，不影响游标之后仍符合条件的旧项。
- CLI 的 `read_log → Log.query` 只借用 `ObservationFilters.for_legacy_log` 与 repository 的过滤谓词。
  地点和标签保持原值，空字符串仍匹配该列所有非 NULL 文本。无 `..` 的日期串不加日期条件。
  有 `..` 时在第一处切开，两端去空白并允许为空或为任意文本，至少排除 NULL。CLI 继续按
  `sequence_no ASC` 返回全部命中并沿用原工具输出。
- Repository 用一套 SQL 谓词构造过滤，Web 和 CLI 各自保留排序、数量限制与返回形状。
  Web 服务继续批量读取关联照片。列表调用方为 Web 观察记录页及「记一笔」最近 N 条查询，
  CLI 通过 `Log.query` 复用条件。详情读取沿用 §6.12。生涯清单复用同一谓词，见 §6.20。

### 6.19 B4 媒体路径与便携备份契约

- 配置 `VIBIRDING_MEDIA_DIR` 可更换媒体根，默认仍为仓库根 `media/`。上传、原图路由、整理、
  清理与备份共用媒体存储边界。新行的 `storage_path` 等于小写 SHA-256 加 `.jpg`，相对于当前根。
  查找优先使用当前根的哈希文件。该文件缺失时，仅对历史绝对路径尝试读取常规文件，要求其字节数
  与 SHA-256 符合照片行。其他相对路径不会按工作目录解析。清理保护当前根下的哈希文件和旧绝对
  引用。恢复按哈希重建目录，保留照片行的原始路径文本、UUID 及所有关联。B4 发布时 head 为 `0004`。
  `ParsePreviewService` 由调用方传入同一媒体定位器。已登记但找不到原件时，原图返回 404，
  整理保留该图的失败警告和顺序，不调用识别器读取失效路径。
- `python scripts/backup.py export <包路径>` 与 `python scripts/backup.py restore <包路径>`
  读取 `DATABASE_URL` 和同一媒体根。本片使用 PostgreSQL 16 客户端和服务端，备份仅有 `public`
  应用 schema 的专用 Vibirding 数据库和每条照片行对应的原件。目标自行配置集群角色、授权和表空间。
- 导出取得现有媒体维护 advisory lock 的排他模式，再开启只读可重复读事务。表计数、照片行与
  `pg_dump --snapshot` 共用该快照。上传的发布与提交及清理的删除均受同一锁约束；其余数据库
  写入按快照可见性进入本次或下次备份。媒体目录由应用管理，导出期间禁止带外修改文件与运行迁移。
  每份原件复制后核验字节数与哈希。全部完成后原子发布加密文件，拒绝覆盖已有输出。
- 格式 1 为 GnuPG 对未压缩 tar 做 OpenPGP AES-256 对称加密的单文件。tar 包含 PostgreSQL custom
  dump `database.dump`、`manifest.json` 和各 `media/<hash>.jpg`。manifest 字段为
  `format_version`（1）、`schema_version`（Alembic revision）、`table_counts`（`alembic_version`、
  `observations`、`photos`、`sessions`、`species` 的行数，`0006` 起包含 `outings`、
  `outing_memos`，`0007` 起包含 `dialogue_write_audit`）、`dump_sha256`、`photos`（SHA-256
  到字节数的映射）。口令从终端隐藏输入，经管道传给 GnuPG，关闭口令缓存。只在权限受限的临时
  工作目录处理明文，命令结束后清理。
- 恢复首先验密、校验 tar 成员及清单、dump 和每张照片的哈希与大小，以单事务还原到一次性
  验证库，交叉校验表计数、版本及照片集合。须使用有 `CREATEDB` 权限的角色，只恢复可信来源
  且 schema 为当前 head 的包。目标须停用 Web 和其他写入者，使用专用空数据库和空媒体根。
  以目标库所有者执行。校验通过后在目标数据库维护锁内发布原件，再以单事务恢复数据库。
  明确失败回收本次发布的文件。中断后目标库仍为空时，可用同一包重试，已存在且字节核验一致的
  包内文件可复用。
  若提交结果无法确认，保留媒体供核对。坏包、缺件和错误口令不会写入目标库或媒体根。

### 6.20 D3 生涯清单、身份与日期契约

- Q-06 沿用声明版本的本地 eBird 名录，导入方在维护记录声明 release 与来源。名录以稳定内部
  UUID 关联，沿用 `(taxonomy_source, taxonomy_key)` 导入键；D3 无在线名录调用、名录版本登记
  机制或合并/拆分操作。未来的合并/拆分须留人工处理记录。
- `0005` 暂行回填：已有 `species_id` 的行设为 `pending_review`，空 ID 行设为 `unmapped`。
  历史标签 `species`、UUID、原文及关联原样保留。追加切片沿用 `0005`，无 schema 迁移。
- 按 2026-11-30 定稿，`python scripts/backfill_observation_identity.py` 从 `DATABASE_URL`
  读取数据库，默认只读预演。仅 `identity_status=pending_review`、关联确认批次
  （`session_id` 非空，外键指向 `sessions`）且 `species_id` 可在 `species` 解析的行可回填。
  预演与实际应用均输出候选或实际转正的总数，以及按规范中文名和物种 UUID 的物种条数。
  显式 `--apply` 才加锁重算候选，并在同一事务内将状态置为 `confirmed`、版本递增一次。
  按 `species_id` 解析时不用 `unresolved_species_id` 作为替代。其余记录保持原状态。
- 明确确认的新批次：提交非空 ID 且当前名录有该行时为 `confirmed`，展示标签仍来自草稿。
  提交 ID 找不到时为 `pending_review`，保留提交 UUID 于 `unresolved_species_id`，外键
  `species_id` 留空。无提交 ID 时为 `unmapped`，§6.21 的快速备忘待复核例外；
  v1 单条写入无规范 ID，沿用此默认值。
  新批次已采用明确的身份契约，旧行产生于旧语义，先保守分类。草稿 `needs_confirmation`
  和历史 flags 不直接决定身份。已有 PATCH 改为另一有效 ID 时设为 `pending_review`，用
  已有方式清除 ID 或改写为自由标签时设为 `unmapped`，相同 ID 的编辑和非身份编辑保留状态。
  名录关联意外缺失的 `confirmed` 行也在读取时呈现为待复核。
- 仅 `confirmed` 且关联存在的规范 ID 计种，同 ID 的别名合并，标题使用当前名录名称，
  观测链接展示原始标签。清单与按种钻取采用同一成员谓词，钻取在此基础上用 §6.18 的
  `species_id` 精确谓词。种项按规范中文名、UUID 升序。每种包含所有成员观测，合法日期按
  `obs_date`、`timestamp`、`sequence_no` 升序，首见与最近分别取该有日期子集的首尾。
  合法日期为严格 `YYYY-MM-DD` 的公历日期（0001–9999）；NULL、空或纯空白为缺日期，
  其余不合法文本为非法日期。未知日期排在有日期之后，按时间戳及插入序号升序。
- 身份与日期是独立维度。`pending_review`、`unmapped` 记录分别列出，均不参与种数和
  首见/最近。缺日期或非法日期的记录另行列出，含有效成员和非成员。成员仍计种并保留在
  按种钻取，但不参与首见/最近。仅有未知日期的种的两项时间统计均为 `null`。
- `GET /api/life-list` 返回
  `{species_count, items, pending_review, pending_review_groups, unmapped, unknown_dates}`。
  `items` 元素含 `species_id, canonical_chinese_name, scientific_name, observation_count,
  first_seen, last_seen`，首见/最近为观测摘要或 `null`。三个未知分组按插入序号降序。
  `GET /api/life-list/{species_id}` 返回 `{species, observations}`，`species` 与清单同形，
  `observations` 为全部成员摘要。合法 UUID 无已确认成员时为 404，非法 UUID 为 422。
  D3 观测摘要含 `observation_id, species_id, species_label, place, obs_date, timestamp,
  identity_status, unresolved_species_id, date_issue`，日期原因值为 `missing`、`invalid`
  或 `null`。C1/C2 原 API 响应与日期过滤契约保留。
- 清单响应新增 `pending_review_groups`，保留原 `pending_review` 摘要列表。每组含
  `{species_id, species_label, observation_count, observations: [{observation_id, version}]}`。
  同一可解析 `species_id` 的记录归为一组，使用名录规范中文名。未解析组的 `species_id`
  为 `null`，按原展示标签和保留的提交 UUID 分组，缺标签时使用「未填写物种标签」。
  组按展示名升序，同名组及组内记录沿用原待复核列表的先后顺序。
- `POST /api/life-list/review/confirm` 接收 `{species_id, observations: [{observation_id, version}]}`，
  成功返回 `200 {confirmed_count}`，值为本次转正的条数。一次请求可提交整组可解析种或其中单条，
  针对提交时看到的记录集合确认。UUID、严格正整数版本、非空数组、唯一观测 ID 和字段校验
  失败返回 422。服务沿用 §6.13 的事务、行锁和版本纪律，锁定名录键与目标观测，逐条核对仍是
  该物种的 `pending_review` 且版本一致，整组通过后只改身份状态和版本。名录或观测缺失、
  关联或状态变化、版本冲突均返回 409，整组回滚。同物种已为 `confirmed` 且版本等于请求版本
  加一的目标可安全重放，无重复写入。未解析组继续展示，可通过既有观测编辑选择本地名录物种后复核。
- Web `/life-list` 展示清单及三个未知分组，`?species_id=<UUID>` 打开钻取并可直接访问。
  Vite 开发与 B1 同源服务均托管该路径。
  返回链接保留 `species_id` 并加 `view=list`，定位到原种项；浏览器返回也恢复原种项。
  每条观测链接到 §8.9 的 `/observations?observation_id=<UUID>`。
  待复核区按上述分组显示名称和条数，可解析组提供整组确认，成功后重新读取清单。
- B4 格式 1 的包仍要求版本与恢复程序匹配。升级旧 `0004` 包时，用 B4 基线 `1821d36`
  的恢复工具还原到空数据库及媒体根，在启动 D3 前对恢复库运行 D3 的 `alembic upgrade head`。
  D3 的导出与恢复在 `0005` 下继续使用格式 1。

### 6.21 C3 快速备忘解析契约

- 以 2026-11-30 的 S-01 工单为本切片范围。审计计划的跨设备 memo 持久化和独立出行
  实体仍待后续定稿。本片的一次出行是预览所共享的上下文，确认后以现有 session、原文、
  观测及批次媒体关联记录。数据库迁移 head 仍为 `0005`。
- 在 `POST /api/parse` 用可选 `mode="quick_memo"` 选择快速备忘，要求非空正文。
  媒体 ID 先按 §6.10 校验，随后只保留为出行附件，不定位文件、不调用照片识别、不归属
  任何观测。省略 mode 时返回原 v2 响应并沿用原行为。快速备忘返回 §4.2 的出行、原文、
  媒体 ID 和草稿，解析请求不写业务表。
- 默认参考日是提交时的 Asia/Tokyo 公历日期；重编可传 `reference_date` 重用原参考日。
  规则层识别分隔清楚的备忘头、MMDD 最近不晚于参考日的有效日期、ISO 日期、今天/昨天和
  明确的时间区间。首行只有日期和一个未维护的词时，交由模型按原文拆分，避免把观测当作备忘头。
  地点先由用户维护的名称/别名表解释，未找到时保留字面值并提示核对。
  观测统一继承此次出行上下文。
- DeepSeek 用独立的结构化返回工具拆出连续原文片段、显式物种名称与共享上下文字面值。
  除已识别的备忘头外，按顺序校验片段覆盖正文（允许只隔空白），共享值与物种名必须
  出自原文。规则层从可信原文读取明确的数量，模糊数量保持 `count=null` 与
  `count_many` 或 `count_unknown` flag。描述条目保留完整片段，未识别物种为空。
  物种经本地版本化名录精确解析；无唯一精确命中时保持原名、空 ID、`needs_confirmation=true`
  及 `quick_memo_pending_review` 标记。显式确认后，此标记配合非空标签和空 ID
  写为 D3 的 `pending_review`，描述条目仍为 `unmapped`。
- 模型不可用、格式错误或片段校验失败时返回 200，`memo_status="unparsed"`，
  原文逐字保留、观测草稿为空，用户可编辑、重试或撤销。Web 在发送快速备忘请求前，
  将原文、已上传附件与参考日保留于当前浏览器，刷新可恢复，确认成功或清空输入与附件后清除。
  撤销整理只丢弃预览，仍可编辑原文。恢复后可重新整理，共享出行字段的修改同步到所有草稿。
  确认沿用 §6.11 的令牌快照，快速备忘待重试的快照也随浏览器副本恢复。已入库观测编辑
  沿用 §6.13 的版本锁。

### 6.22 B2 私有入口访问控制契约

- 按 Q-03，测试和个人部署通过受保护的私有 HTTPS 网关授权访问。Compose 提供 Tailscale
  Serve，部署方将网关节点的 TCP 443 限定给获准的设备或身份。应用内登录和公开入口排除在本切片范围外。
- `app` 只监听其网络命名空间的 `127.0.0.1:8000`。`tailscale` 与 `app` 共用网络命名空间，
  Serve 将 `/` 下的所有请求代理给 app。默认 Compose 禁止发布应用、网关和数据库的宿主机端口。
  源码开发可显式叠加 `docker-compose.dev.yml`，只将 PostgreSQL 发布至宿主机 `127.0.0.1:5432`。
- 同一入口覆盖页面、深链、构建资源、全部 API（含写操作）、文档、探针和 `/media/<hash>.jpg`。
  原件由应用继续提供，网关仅做 HTTP 代理。媒体卷只挂给应用，授权后的 `GET`、`HEAD`、Range
  和条件请求语义沿用现有媒体路由。未授权请求由网关拒绝，可表现为 401、403 或网络层拒绝。
- 生产服务只信任 loopback 代理的转发信息。浏览器生产写请求的 `Origin`（如有）必须与外部请求源
  一致，`Sec-Fetch-Site` 为 `cross-site` 或 `same-site` 的写请求返回 403。同源浏览器和已获网关
  授权的非浏览器客户端可沿用原 API 契约。生产响应使用 `Cache-Control: private, no-store` 和
  `Cross-Origin-Resource-Policy: same-origin`，探针沿用 `Cache-Control: no-store`。源码开发工厂沿用 v2 契约。
- T-21 按 [B2 接口设计](interfaces/v3-b2-access.md) 核对无授权拒绝、媒体直链和旁路、跨设备同源
  读写及重启后持久性。网关与真机验收使用实际部署的策略，无真实网关时单列本机验收结果。

### 6.23 C4 memo 整理与确认入库契约

- C3 已实现原文拆分、时间锚与本机恢复。v2 已有确认令牌、媒体行锁及逐项保存点，且会认领
  批次中所有媒体。C4 增加独立的整理模式和确认入口。仍使用 v2 和 C3 解析及确认接口的调用方
  继续按 §6.10、§6.11、§6.21 执行。待整理的 memo 仍由当前浏览器保存，跨端读取从确认提交开始。
- `POST /api/parse` 增加 `mode="memo_review"`，文字、媒体、参考日和模型降级沿用 §6.21。
  C3 拆分同时提供源片段，复用 preview 的照片鉴定及 assembly 的匹配和自动草稿。响应保留
  原文、出行候选、按草稿 ID 编址的原文范围、按字段编址的共享上下文范围，以及每张照片的
  识别候选、原始归属和状态。范围为原文 Unicode 码位的半开区间。照片生成的候选来源为原图，
  可同时继承备忘的共享上下文。未识别、失败或多条同种导致的歧义逐图可见。整理只读。
- `POST /api/memo-reviews/confirmations` 需要 `confirmed: true`、新 UUID 令牌和当前工作稿。
  首次提交带完整整理预览，工作稿 ID 集合须与预览一致。续办请求以 `previous_token` 代替
  预览，工作稿 ID 集合须与上一批失败项完全一致，沿用上一批原文和整理来源。每次提交返回
  §6.11 的 201 `BatchWriteResult`。与已提交令牌同载荷的请求重放该批次原结果，改载荷返回
  409。下一轮续办须使用新令牌。
- C4 的事务由 `BatchWriteService.confirm_memo` 持有。续办先锁定上一批 session 行，以同一事务
  抢占新令牌、校验原批次仍可续办、按 ID 顺序锁定原始附件、逐项调用共用观测写入逻辑、
  保存结果和更新上一批后继令牌。整个过程最多提交一次，写服务不调用其他自行提交的写服务。
  每个保存点内，只有成功观测所用的未认领照片进入该批次。引用批次外、重复或已认领的照片
  及数量超出数据库整数范围均属逐项失败。其余附件保持可用，上一批成功项和已认领照片保持
  原归属。批次级失败或意外异常回滚整个当前事务，包括令牌和续办状态。相同续办令牌仍可重放，
  竞争的新令牌只有一个可以成功。
- `GET /api/memo-reviews/confirmations/{client_token}` 读取已提交状态、原文、来源预览、
  提交工作稿、成功及失败结果、提交时仍可用的媒体和前后批次令牌；不存在或普通 v2 令牌返回
  404。由 §6.22 私有入口授权。同一已授权客户端可通过 `/?memo_confirmation=<client_token>`
  查看。页面允许检查原文与工作稿、重新编辑失败项并明确发起新确认。当前浏览器保存响应不确定
  时的提交快照，以原令牌和原请求重试。
- 存储延用 `0005`。每次确认一条 `sessions`，`raw_text` 存逐字原文，`status` 存批次确认
  状态。C4 的 `confirmation_result` JSONB 保存结果快照、去除正文的来源预览、提交工作稿、
  可用媒体 ID 及前后批次令牌。令牌哈希包含 C4 请求类型，普通批次继续使用原哈希和快照形状。
  无 DDL 或数据回填，B4 表集合不变。字段、请求及验收夹具见
  [C4 接口设计](interfaces/v3-c4-memo-review.md)。

### 6.24 C5 经历聚合与回看契约

- 按 Q-02，一个 `outings` 聚合多篇已确认的 memo。每篇 memo 在首次 C4 确认时显式选择经历，
  同一事务先抢占 session 令牌，再新增引用该 session 的 `outing_memos`，回填 session 的备忘 ID。
  后续使用新令牌续办失败项时，
  新 session 继承该 memo ID。每个 session 保有原 C4 的原文、状态、结果、令牌和照片归属。
  确认前的文本和附件仍在本机。普通 v2/C3 确认、未选经历的 C4 确认及旧批次可继续独立使用。
- `POST /api/memo-reviews/confirmations` 仅首次请求可选 `outing_id`。省略或 null 沿用 C4
  的载荷哈希；非空 ID 参与哈希，不存在返回 404。同令牌同载荷重放旧结果，改经历返回 409。
  续办只接受上一批令牌并继承归属，传非空 `outing_id` 返回 422。部分或全部逐项失败都记录
  已确认 memo 和批次，批次级错误整体回滚。照片沿现有批次外键直接查询，未认领附件独立保留。
- `POST /api/outings` 用显式提交的 `{outing_id, title, place?, obs_date?}` 建立经历，返回
  201 `OutingSummary`。标题去首尾空白后长度 1–120，地点去首尾空白后最多 200 字符，空白
  地点视为空，日期为严格 ISO 公历日期或空。相同 ID 和规范化字段可重试，保持首次创建时间，
  同 ID 改字段返回 409。D2 的经历编辑、解除分组并删除走 §6.26，C5 接口仅提供创建和读取。
- `GET /api/outings` 返回 `{items: OutingSummary[]}`，按 `created_at DESC, id DESC` 排序。
  `GET /api/outings/{outing_id}` 返回 `OutingDetail`，格式见接口设计。合法 UUID 不存在返回
  404，结构错误返回 422。两条只读路由由 `ObservationReadService` 提供，历经相同的私有入口。
  详情在同一数据库快照中沿 `outings → outing_memos → sessions → observations/photos` 取数，
  观测通过 C1 repository 与现有观测摘要转换按插入序号倒序返回全部成员。照片沿用安全读模型，
  每个批次按内容哈希排序，包含该批次中失去观测关联的照片。没有显式路径的观测和媒体不加入。
- 物种清单沿用 §6.20 已确认且能解析的名录 ID，按当前规范中文名、UUID 排序，同 ID 的不同
  标签只计一次。无规范身份或待复核记录仍出现在全部成员。缺失或非法观测日期按 §6.20 标为
  未知。物种链接进入 `/observations?species_id=<UUID>`，由 §6.18 查全部命中并沿用其游标和
  单条详情。回看全程零模型调用，旧孤立观测按同一观察记录入口独立可查。
- `/outings` 在导航提供经历入口，可创建、查看列表与 `?outing_id=<UUID>` 详情，生产同源
  工厂支持刷新深链。详情可打开各 memo 原文、批次照片及观测详情。首次 memo 确认时可显式选取
  经历，提交快照随 C4 本机恢复机制保留。三档布局沿用 §8.5。
- `0006` 的 B4 备份继续使用格式 1，并校验新增表的行数。恢复 `0005` 包使用 C4 基线
  `e3f6dd4` 的恢复工具，然后对恢复库执行 `alembic upgrade head`。
  请求形状与夹具见 [C5 接口设计](interfaces/v3-c5-outings.md)。

### 6.25 D1 对话查询契约

`POST /api/dialogue-query` 接受 `{question}` 或 `{continuation, cursor?}`。首次请求将问题和
解释规则送给现有 DeepSeek 适配器，单次 JSON 模式请求，15 秒 SDK 超时、零自动重试，不声明工具，
不提供数据库、名录内容或写服务。问题去首尾空白后长 1–500 字符。模型、HTTP 请求及续查对象均
禁止额外字段，模型内容须是一个严格 JSON 对象，拒绝重复键、代码围栏、截断和工具调用。
问题和名称字段拒绝 NUL 字符。

| 意图 `kind` | 行为 |
| --- | --- |
| `list_observations` | 返回 C1 明细页。 |
| `count_observations` | 返回符合条件的记录总数及明细页。 |
| `count_species` | 返回不同规范物种 ID 的总数及明细页，仅纳入身份已确认、仍存在于名录的记录。 |
| `clarify` | 请用户补充问题。 |
| `unsupported` | 给出只支持观鸟记录查询的提示。 |
| `write` | 拒绝缺少结构化动作的泛写意图。D2 的六个具体枚举见 §6.26。 |

- 读意图可带 `time`、`place`、`species`、`group`、`outing`。其中 `place`、`species` 和具名
  出行标题是 1–200 字符的原问题文字片段，按名录的统一文字归一口径核对来源，
  再从本地数据解析。`species` 与 `group` 互斥，拒绝 UUID 作名称。拒绝类意图只能带 `kind`。
- `time.kind` 白名单为 `absolute`、`today`、`yesterday`、`this_week`、`last_week`、
  `this_month`、`last_month`、`this_year`、`last_year`、`this_autumn`、`last_autumn`。
  `absolute` 需要 `date_from`、`date_to` 两个严格公历 ISO 日期，含两端且起点不晚于终点。
  其他日期模式不收边界字段，由服务端按 `Asia/Tokyo` 当天、周一为周首、秋季 9–11 月解释。
  有观测日期界限时只纳入有效 ISO 日期，不改变 C1/C2 原有日期文本谓词。
- 地点只匹配已有记录/经历的准确地点名称、用户在 `tools/locations.py` 维护的规范地名、别名和
  地区成员。归一后精确匹配，地区纳入明确登记的子地点，含地区字面值。多候选按名称列出，未知
  请用户改写。别名若指向多个地方，历史记录只有写明具体地点时才归入其查询。
- `species` 精确匹配名录中的规范名、学名及别名；跨字段重名也列出所有候选。单种和类群均使用
  已确认的规范 UUID。`group` 白名单为 `raptors`（鹰形目、隼形目、鸮形目、美洲鹫科）及
  `shorebirds`（鸻形目明确列出的鸻、鹬及同类科，排除鸥、燕鸥、海雀等）。成员使用固定的
  [eBird v2026](https://www.birds.cornell.edu/clementschecklist/introduction/updateindex/october-2025/2026-citation-checklist-downloads/)
  `speciesCode` 清单，与本地 `taxonomy_source=ebird` 名录相交。页面显示类群及版本，未知类群
  请改写为支持的类群或准确物种名。
- `outing` 是 `{kind: "latest"}` 或 `{kind: "named", title}`。带经历指代时，先用地点与日期
  条件匹配经历的已保存上下文，再按 C5 的显式批次关系取全部符合物种条件的成员。`latest`
  只在不晚于参考日的实际出行日期中取最大值，同日多趟必须点选。无可判定的日期或无匹配经历
  时提示改写。具名经历使用精确标题，可匹配无日期经历。条件回显说明日期、地点筛的是经历。
- 歧义响应 `{status: "clarification", slot, candidates, continuation}` 一次展示一个槽，按地点、
  物种、经历顺序处理。候选 `{value, label, detail}` 全由服务端生成，地点 `value` 为规范地名，
  物种或经历 `value` 为对应 UUID。续查对象 `{question, intent, reference_date, selections}`
  携带已校验读意图、参考日和已选候选。它无会话状态，客户端点选后按 `slot` 回送，翻页带
  C1 `cursor`（最长 128 字符）。继续和翻页均零模型调用，服务端重验意图、名称出处、参考日和
  选择是否属于当前候选。错误或过期的选项、游标返回 400，结构错误返回 422。
- 成功响应 `{status: "result", conditions, observations, total, continuation}`。`conditions`
  包含参考日、时区、实际日期、地点及类型、物种/类群标签、经历和计数口径。`observations`
  复用 `ObservationListResponse`（每页 20 行）。列表的 `total` 为 null，聚合按全部命中计算。
  通过 C1 扩展条件执行列表与聚合，条件求值、结果和聚合每次共用 PostgreSQL 只读可重复读快照。
  不增加迁移或持久化数据。无命中返回空页，聚合值为 0。
- 模型 API 故障、超时或非法模型结构走 B3 的 502 安全错误信封。模型明确返回 `write`、
  `unsupported`、`clarify` 或关键名称无法解释时返回 400，提示补充内容。响应和日志
  不输出原始模型正文或异常。`/dialogue-query` 加入同源导航，沿用 Fieldnotes，展示「我理解为」
  条件、候选、记录列表及计数。记录链接使用 C2 详情深链。模型或请求失败时保留原问题与可重试
  的请求。无跨问题对话记忆。

### 6.26 D2 对话修改契约

- 首问沿用 `POST /api/dialogue-query`、D1 的 DeepSeek JSON 模式和严格传输校验。一次只能
  产生一个读或写意图。混合、批量和无法表达的操作走 `unsupported` 或
  `{kind:"clarify", fields?: [...]}`，明确指出需要补充的字段。模型无工具、数据库及写权限。

| 写意图 `kind` | 模型字段 |
| --- | --- |
| `create_observation` | `changes`，必填 `species`，可选 `place, obs_date, time_of_day, count, behavior, raw_note`。 |
| `update_observation` | `target`（至少有一个 D1 的 `species, place, time, outing`），以及至少一个上述 `changes` 字段。 |
| `delete_observation` | 仅 `target`，条件同观测更新。 |
| `create_outing` | `changes`，必填 `title`，可选 `place, obs_date`。 |
| `update_outing` | `target`（必填 D1 的 `outing`，可选 `place, time`），以及至少一个上述经历字段。 |
| `delete_outing` | 仅 `target`，条件同经历更新。 |

- 额外字段及类型转换均拒绝，禁止模型 UUID、SQL、批量目标及空修改。名称按 D1 归一核对
  原问题片段，物种精确匹配名录，地点复用 D1；写入的新地点若没有对应名录或历史名称，
  可使用用户明确写出的字面地名。观测目标用 C1 过滤，物种条件按解析后的 UUID 匹配，包括
  有该 ID 的待复核观测。绝对日期用严格 ISO，写入日期也可用 `today`、`yesterday`，
  由东京参考日解释。允许显式清空地点、日期、时段、数量和行为。数量为非负 32 位整数，
  标题 1–120、时段 1–40、地点/物种 1–200、行为及原注记 1–500 字符。除字段类型、
  长度及 NUL 检查，写入的名称、时段、行为和显式注记也须出自原问题。新增观测默认保留
  问题原文为注记，来源为 `text`，无照片。错误指明字段，未知目标返回 404，有部分字段
  无法解释时整条拒绝。无变化的修改返回 400。
- 延用 D1 候选展示，一次选择一个槽。写响应为
  `{status:"write_clarification", slot, candidates, selection_token}`。槽为
  `place, species_id, outing_id, observation_id, change_place, change_species_id`。
  继续时发送 `{selection_token, value}` 至原端点，服务端核对已展示候选和当前候选，
  不调用模型。观测候选最多 20 条，超出请缩小范围。任何删除只能选择一个对象。
- 已定位的响应为 `{status:"preview", preview_token, kind, target_id, before, after, summary}`。
  新增展示所有可编辑内容，修改展示所有发生变化的业务字段及前后值，另附目标摘要。
  删除展示单个对象及关联摘要。新增 ID 在确认时由写服务产生，预览中新增目标 ID 为 null。
  候选状态和冻结后的预览驻留单进程内存，最多 256 项，各保留 15 分钟，进程重启后重新提问。
  解析、点选与预览全程只读。照片及归属变更留待 D2b。
- 页面在渲染预览后提供「确认新增」「确认修改」或「确认删除」，以及「取消」。确认发送
  `{preview_token, confirmed:true}` 至 `POST /api/dialogue-query/confirm`，
  严格布尔值且禁止替换载荷。取消发送 `{preview_token}` 至
  `POST /api/dialogue-query/cancel`，释放待确认状态并返回 `{status:"cancelled"}`。
  确认和取消在同一待确认状态上串行化。确认成功返回
  `{status:"confirmed", kind, target_id, executed_at}`。同令牌成功重放返回原结果。
  过期、取消、变更冲突或已确认后取消返回 409，目标消失返回 404。结构错误走 422，
  合法结构中的意图拒绝走 400，非法模型结构沿用 D1 的 502，附可安全公开的字段提示。
- 复用 `BatchWriteService`、`ObservationEditService`、`ObservationDeleteService` 与
  `OutingWriteService`。写服务可加入 D2 持有的事务，现有管理调用仍用各自事务。确认
  时重验新增／修改的物种映射，行锁内核对观测版本、经历字段及删除摘要。观测删除沿用
  §6.14，解除照片关联并保留原件和批次。经历删除在 C5 写服务锁定经历及其批次后核对
  分组成员，清空批次的经历关联，移除经历分组及其 memo 归属行，原始备忘与续办快照、
  观测、照片及批次保留。关联变化要求重新预览。C4 续办按同一批次行锁串行，删除分组后
  可作为独立备忘继续。
- 审计保存到 PostgreSQL `dialogue_write_audit`（§4.3），每次成功执行一行，时间为 UTC。
  `summary` 保存确切的 `{before, after, summary}` 预览值。写入和审计同一事务，失败回滚。
  B3 运行日志继续使用固定文案。迁移 `0007` 无回填，降级只移除审计表。B4 格式仍为 1，
  校验新增表，`0006` 包由 D1 基线恢复后升级到 head。

## 7. 批量处理与权限流程（第 2 步）

1. 文本拆分：将一篇笔记拆成多条草稿，地点、日期等共享上下文下发给每条。
2. 照片鉴定：每张照片调用现有懂鸟适配器；只读取第一候选作为该照片的物种候选。
3. 规范化：文本物种和照片候选分别通过 taxonomy service 映射为 `species_id`；任何失败进入
   `warnings` / `needs_confirmation`，不能自动声称匹配成功。
4. 匹配：同一 `species_id` 的所有照片归属同一草稿；未与任何文本物种匹配的照片自动创建
   一条照片来源的 DraftObservation。`unmatched_photos` 保留该来源照片及其自动创建草稿的
   对应关系，供前端解释和审计，而不是等待用户决定是否建记录。
5. 预览确认：前端展示全部草稿（包括自动创建的照片来源记录）、归属照片和警告；用户可调整
   草稿内容，但以一次确认整个批次决定是否落库。
6. 写入：创建 session，逐条持久化；成功的记录与照片照常落盘，失败项精确返回原因。

v1 CLI 的单条 `append_log` 权限闸仍保留，不能用“Web 有确认按钮”倒推删除它。

---

## 8. Web 视觉、页面与响应式规范（第 3 步）

### 8.1 视觉语言

前端采用 Fieldnotes 自然图鉴视觉。参考原型的字阶、留白与细线，具体样式见
[Fieldnotes 视觉说明](UI-FIELDNOTES.md)。

- 页面用暖白纸色 `#F8F7EF`，正文用近黑绿 `#202821`，分隔线用浅灰绿 `#D4D7CA`。
  次要文字用深灰绿，鼠尾草色用于照片占位和少量状态标记。状态有文字或图标。
- 页头、工具栏和结果区共用对齐边界。主要内容用留白与细线组织，表单与弹层按需使用细描边。
- 普通操作为透明底文字，使用下划线、字重或小图标提示。主提交可用细描边。当前导航、
  步骤和选中观测用细线及字重提示。
- 可操作控件保留明显键盘焦点。560px 及以下的可见操作目标宽、高均至少 44 CSS px，
  输入字号不小于 16px，关键能力始终可达。

### 8.2 全局框架与页面数量

v2 Web **固定两个页面**，不增加 Dashboard、登录、设置或独立详情页：

1. `记一笔`：输入整篇笔记和照片、查看解析预览、一次确认写入。
2. `观察记录`：浏览、筛选、查看、编辑和删除历史观测。

PC 端使用顶部导航以给内容保留最大宽度：左侧为鸟形品牌标识和 `VIBIRDING`，中间是两个
页面入口，右侧只保留轻量帮助/项目信息入口。只有两个导航项时不得引入常驻左侧栏。
鸟形标识使用内联 SVG。右侧「帮助」在当前页打开共享 Modal，说明项目定位、v2.0 版本、
PostgreSQL 与本地媒体存储、确认写入边界及解析使用的 DeepSeek 和懂鸟。提供显式关闭按钮，
支持 Escape 和焦点回归。

移动端沿用同一顶部框架：品牌位于第一行，两个页面入口换到第二行并保持可见；不隐藏为汉堡
菜单。路由只对应上述两个页面，详情、编辑、删除确认和写入结果都是页面内状态。

v3 D3 在同一顶部框架增加「生涯清单」，钻取沿用该页面及 §6.20 的 URL 契约。
v3 C5 增加「经历」，列表、详情深链与确认入口见 §6.24。
v3 D1 增加「对话查询」，入口和结果见 §6.25。D2 在同一页展示候选、变更预览和显式确认。

### 8.3 `记一笔`页面

**PC（宽屏工作台）：** 主体分为约 40% / 60% 两栏。

- 左栏自上而下放置“输入 → 智能整理 → 确认”步骤提示、页面标题、大文本框、已上传照片
  缩略图网格、插入图片区域和“整理/重新整理”按钮。
- 照片缩略图必须展示上传中、成功、失败和移除状态；修改文字后重新解析不要求重新上传照片。
- 右栏顶部显示“确认观察记录”和草稿数量；下方按原顺序展示 observation 草稿卡片。
- 草稿卡片左侧是醒目序号，中部是物种、数量、地点、日期/时段与照片，右侧是“来自文字”或
  “照片生成”来源标签。无法映射、存在歧义和照片自动生成的记录在卡片内显示可见警告。
- 用户能在预览中修改草稿字段和照片归属。底部操作区显示即将写入的记录/照片数量，并提供
  “继续修改”和唯一主操作“确认写入 N 条”；未确认不得调用写入 API。

解析是同步长操作：执行期间步骤停在“智能整理”，提交按钮进入忙碌状态并阻止重复请求；失败时
保留原文本和已上传媒体，允许直接重试。确认后的 completed / partial / failed 结果在右栏就地
替换预览，不创建第三个结果页面；部分失败必须同时展示成功项与每条失败原因。

3.12 只识别没有附带照片、整句符合“最近 N 条”或“最近 N 条记录”的输入。允许词间空白和
首尾空白，N 使用十进制数字且须在现有列表 API 的 1–100 范围内。明确查询只调用
`GET /api/observations?limit=N`，在本页呈现列表、空结果或可重试错误；不解析、不生成可确认
草稿、不写入。带照片、混合意图或超出上述句式和范围的输入继续走原 parse 流程。

### 8.4 `观察记录`页面

**PC：** 页面标题与“记一笔”按钮位于顶部；其下是一整行高辨识度筛选栏，包含物种/地点
搜索、开始日期、结束日期和筛选操作。内容区分为约 65% / 35%：

- 左侧是记录列表。每行显示首张照片或占位图、物种、日期/时段、地点、数量和照片数；选中行
  使用细线、物种名字重和选中说明表达状态。
- 右侧是所选记录详情，展示物种、全部关联照片、数量、地点、日期、时段、本次 session 的
  原始笔记以及编辑/删除操作。
- 编辑使用当前页抽屉或对话框；删除必须经过明确二次确认。详情不建立独立路由。
- 空列表、筛选无结果、加载失败和删除失败都要有页面内可恢复状态，不能只弹瞬时提示。

跨提交“修改刚才那条”不交给 agent 猜测，统一通过管理页的显式 PATCH/DELETE 操作完成。

### 8.5 响应式重排

响应式不是把 PC 页面等比例缩小，而是保持相同信息优先级后重新排列：

- `> 850px`：采用上述 PC 双栏结构；宽屏下输入页约 40/60，管理页约 65/35。
- `561–850px`：顶部导航换行；输入区置于预览区上方；记录详情置于列表下方；筛选栏允许两列。
- `<= 560px`：页面左右保留约 16px 边距，所有主区域单列，筛选字段和底部操作按钮全宽排列，
  筛选始终位于结果之前。点击记录后用全宽详情层/抽屉显示详情，仍留在“观察记录”路由。
- 草稿和记录的关键信息不得横向滚动；照片网格可减少列数。只有确实无法压缩的数据表才允许
  局部横向滚动。
- 实现验收至少覆盖 1024px、736px 和 360px；三个宽度均不得出现页面级横向溢出、文本遮挡、
  操作按钮被裁切或必须依靠 hover 才能完成的流程。
- 浏览器检查用长中文和无空格字符串覆盖物种、地点、文件名和备注，正文换行且相邻操作仍可达。
  宽屏两栏比例容许 ±2 个百分点的 CSS 像素舍入及宽度差异。

### 8.6 前端组件边界

React 实现应以共享设计 token 和可复用业务组件表达上述设计，至少包含：应用顶部框架、步骤
提示、笔记编辑器、照片网格、草稿卡片、警告/结果提示、筛选栏、记录列表、记录详情和确认
对话框。PC 与移动端使用同一组件和数据契约，通过 CSS 布局重排，不维护两套页面实现。

前端不得复制后端领域规则：物种解析、匹配、部分成功、媒体归属和确认权限均以后端响应为准；
前端只负责输入、状态展示、用户编辑和明确操作。

### 8.7 第 3.9 步 React 基础工程契约

- 前端独立位于 `frontend/`，使用 Vite + React + TypeScript 和 npm lockfile；路由使用
  React Router。固定 `/` 为“记一笔”，`/observations` 为“观察记录”，未知路径回到 `/`。
- 两个页面本切片只实现可辨认的工作区骨架与静态示例状态：共用顶部品牌/导航，PC 呈双栏，
  736px 与 360px 按 8.5 重排。不得在本切片调用 API、保存表单或伪造已经完成的业务结果。
- 全局颜色、边线、间距、字体、焦点环和容器宽度集中为 CSS custom properties；
  页面不得各自复制一套视觉常量。主文字不小于 16px，常用标签不小于 14px。
- `src/api/types.ts` 映射 3.1–3.7 已冻结的公开 HTTP 数据结构；`src/api/client.ts` 只负责
  base URL、JSON/FormData 请求、204 空响应和统一 `ApiError`，不得包含物种匹配等领域规则。
- 浏览器请求统一使用相对路径。Vite 开发服务器将 `/api` 与 `/media` 代理到
  `VITE_API_TARGET`（默认 `http://127.0.0.1:8000`），因此本切片不在 FastAPI 开放 CORS。
- `npm run typecheck` 与 `npm run build` 必须通过；保留 v1 离线 eval 13/13。3.9 本身不得
  接入上传、parse、确认写入、列表加载、编辑或删除交互。

### 8.8 第 3.10 步 React 输入流程契约

- `记一笔`使用同一页面内的四种互斥主状态：初始输入、解析中/解析错误、草稿预览、写入结果。
  原始文字和已成功上传的媒体 ID 是本次工作区的源输入；parse 失败不得清空它们，用户可以直接
  重试。文字改动或照片增删只把已有预览标记为“需要重新整理”，不会重复上传仍保留的照片。
- 照片选择支持一次多选 JPEG。前端先检查 MIME、扩展名与 2 MiB 上限以快速提示，但后端仍是
  最终校验者；每张照片独立调用 `POST /api/media`，并独立展示上传中、成功、失败和移除状态。
  只有成功上传的 `media_id` 会进入 parse/confirm 请求，单张失败不阻止其余输入继续。
- 整理按钮仅在非空文字或至少一张成功照片存在、且没有正在上传/解析/写入时可用。点击后调用
  `POST /api/parse`，同步等待期间显示当前步骤和忙碌文案并禁止重复提交；纯文本、纯照片、混合
  输入使用同一请求形状。全局 warnings 与每条草稿的 flags/`needs_confirmation` 都必须可见。
- 草稿按后端顺序显示并可编辑 place、obs_date、time_of_day、species_label、count、behavior 和
  raw_note；修改 species_label 时清空该草稿旧 `species_id` 并标记待确认，避免把新展示名静默
  绑定到旧物种 ID。`source`、confidence 与 client_draft_id 只展示不手改。
- 每张成功照片在预览中可选择归属某一草稿或“不写入任何草稿”。前端由这一选择重建每条草稿
  的 `photo_ids`，不自行执行物种匹配规则；同一照片最多属于一条草稿。未分配照片仍保留在批次
  `media_ids` 中供审计，并在确认区明确计数。
- 只有草稿预览状态显示“确认写入 N 条”主操作；点击这一明确操作后才向
  `POST /api/observations` 发送原始 text、全部成功 media IDs、当前编辑后的 observations 和
  `confirmed: true`、`client_token`。写入期间禁用再次确认；成功响应后用结果面板替换草稿，分别显示 created 与
  failed，覆盖 completed、partial 和 failed 三种结果，不把部分失败伪装成整体成功。
- 上传、parse 和 confirm 的错误都在对应区域持久显示可恢复提示，不能只用瞬时 toast。首次确认
  生成 UUID 并保存本页内的请求快照。网络中断、30 秒请求超时或无法判定是否提交的响应保留快照并暂时
  禁用输入和草稿修改，用户显式点击「重试确认写入」时原样重发。确认成功或收到明确拒绝后
  清除快照。常规整理的页面确认上下文在离开或刷新时结束；快速备忘按 §6.21 恢复待重试快照。
- 组件边界至少拆为 `NoteEditor`、`PhotoGrid`、`DraftCard` 和 `WriteResultPanel`；页面负责状态编排，
  API client 继续只负责 HTTP。前端测试通过可注入的 client 覆盖纯文本、纯照片、混合、上传失败、
  parse 失败重试、草稿/照片编辑、显式确认、部分成功和 pending 防重复提交。

### 8.9 第 3.11 步 React 管理流程契约

- `观察记录`按 §6.18 每页请求 20 条，按后端顺序显示。“下一页”使用返回的游标，支持回到
  已访问的上一页，直接打开较后页时可以回到第一页。筛选表单支持地点、日期、展示标签和从
  本地名录挑选的规范物种。选候选时清除作为搜索词的展示标签；之后可另填标签取交集。列表
  行显示“规范物种”或“自由标签”。提交和清除筛选从第一页查询。反向日期在表单中直接报错。
- React Router 继续使用 `/observations`。查询参数 `place`、`species`、`species_id`、
  `date_from`、`date_to` 表示已应用条件，`cursor` 定位当前页；可选 `species_name` 只回显
  所选名录项，查询以 UUID 为准。`observation_id` 定位明确选中的详情，即使记录在当前页之外，
  也按 UUID 请求。带 `observation_id` 时直接打开详情，`view=list` 表示返回列表但保留选中项。
  打开/关闭详情、刷新、浏览器前进后退均还原对应 URL 的状态。筛选和换页清除旧选择，返回列表
  保留当前页、筛选和选中项。不在本页的选中记录可从列表页重新打开。无效游标显示错误并提供
  回到第一页的操作。
- 列表必须分别呈现首次加载、刷新中、初始空库、筛选无结果和加载失败。筛选或刷新失败时保留
  已有可用内容并提供显式重试；请求重叠时只有最后一次请求可更新页面。每行使用按钮语义，展示
  缩略图/占位、物种、日期/时段、地点、数量和照片数，选中态同时改变背景、边框和文字标记。
- URL 无明确选择时，列表首条作为默认详情预览，点击记录后写入选中 UUID 并标记该行，空列表清空
  默认预览。详情请求有独立的加载、错误和重试状态，旧请求不得覆盖用户后来选择的记录。
  详情展示全部照片、业务字段、flags/source/confidence，以及可空 session 的原始整篇笔记和状态。
- 编辑在当前路由的对话框完成，开放 3.5 允许的 place、obs_date、time_of_day、species、count、
  behavior、raw_note、confidence 和 flags。物种输入变动立即清空旧 `species_id`；停顿后调用
  `GET /api/species?q=`，显示加载/空结果/错误，选择候选后同时保存规范中文名和 ID。自由文字仍可
  作为无 ID 的 label 提交，物种一致性由 PATCH 后端契约最终保证。
- 保存按钮只调用一次 `PATCH /api/observations/{id}` 并在 pending 时禁用重复提交；失败时保留
  编辑内容和持久错误，成功后关闭对话框、更新详情，并按当前筛选重新加载列表，避免编辑后仍显示
  已不符合筛选条件的记录。编辑不得修改 source、session、照片、记录 ID 或时间戳。
- 编辑和删除对话框固定打开时的目标 UUID，编辑固定当时的版本；背景列表或 URL 切换选择不会
  改变操作目标。编辑其他字段时省略未改动的物种字段，以保留历史展示标签。
- PATCH 使用打开表单时读取的版本。收到 409 显示「记录已更新，请刷新」，保留表单内容并禁用
  再提交，提供「刷新记录」。该操作读取最新详情及版本、关闭旧表单，用户可重新打开编辑。
- 删除按钮先打开包含目标物种、日期、地点和记录 UUID 的明确二次确认对话框；只有其中的破坏性确认按钮调用
  `DELETE /api/observations/{id}`，pending 时防重复。失败时对话框保留并显示可重试错误；成功后
  关闭详情、显示页面内成功信息，并按当前筛选刷新列表。前端不得声称照片或 session 被删除。
- `>560px` 继续使用列表/详情同页布局；`<=560px` 点击列表项时把同一详情组件显示为全宽固定层，
  提供可见关闭按钮，不增加详情路由。编辑与删除对话框在窄屏内全宽收紧，所有关键操作可触控、
  不依赖 hover。
- 组件边界至少拆为 `ObservationFilters`、`ObservationList`、`ObservationDetail`、
  `EditObservationDialog` 和 `ConfirmDialog`；页面只负责编排 API 与选择状态。使用可注入 client 的
  离线测试覆盖初始/筛选空态、加载与重试、选择详情、物种联想与编辑、删除二次确认/失败重试、
  pending 防重复及成功后的列表刷新。

---

## 9. 测试与验收

S4 的离线自检在零环境变量下运行，针对上传和轮询用例同时注入凭证夹具和 HTTP 响应。
缺凭证用例保留真实校验分支，并验证发起网络请求前即返回失败。

### 第 1 步 PostgreSQL

- Docker 本地 PostgreSQL 能创建 schema 并执行 migration。
- 数据库驱动使用 psycopg 3；migration 使用 Alembic，`alembic upgrade head` 是本地建表入口。
- `append_log` / `read_log` 的现有工具契约不变；CLI 不需改成交付入口以外的形态。
- 每个 eval 用例使用独立临时 schema，结束后删除；不能污染开发 schema，也不能依赖 JSONL。
- v1 eval 的防污染检查只查询开发库观测行数。隔离用例仍通过真实 Log 写入和读回当前 schema。
- v1 离线 eval 仍为 **13/13**；现有离线自检全部通过。
- 覆盖 UUID、`flags JSONB`、空库、子串查询、日期范围、事务失败等存储测试。

### 第 2 步批量与匹配

- 多条拆分及共享地点/日期下发正确。
- 同种多图、数量冲突、首候选、多种/未匹配照片、物种映射失败均有离线用例。
- 部分成功的 `created[]` / `failed[]` 可复现；v1 单条用例不退化。

### 第 2.6 步 v2 固定 eval

- `v2-requirements.md` 第 6 节原本明确包含第 2 步的第六小步；此前领域脚本验证了各服务，
  但固定 `evals/` 数据集仍只有 v1 的 13 条，因此该项不能记为已完成。
- 新增 `evals/v2_tasks.yaml`、`evals/v2_answers.yaml` 与 `evals/run_v2_evals.py`。固定 6 条离线
  用例覆盖多物种拆分、共享上下文、同种多图、按 `species_id` 图文匹配、未匹配照片自动成
  草稿、多个同种文本草稿，以及 ambiguous/unmapped/unrecognized/failed 等可见失败。
- `v2_tasks.yaml` 只保存输入及固定的模型/照片 provider fixture；正式 2.1–2.5 服务先执行，
  `v2_answers.yaml` 只在执行完成后参与评分，不能用答案反向合成被测服务的输出。
- v2 eval 默认只使用 MockClient、provider stub 与临时 PostgreSQL schema，不调用 DeepSeek、
  懂鸟或 eBird 网络，不污染开发库；逐例输出结果并汇总通过率。
- 验收要求 v2 固定用例全部通过、v1 离线 eval 仍为 13/13，并重跑 2.1–2.5 领域回归。该切片
  不修改生产 API、数据库 schema 或 React 页面。

### 第 3 步 Web

- 先用 HTTP 客户端覆盖 API，再接 React。
- 验证 parse 可重试且不写 observations；未确认不能创建记录；确认后才创建 session、记录和关联。
- React 只包含“记一笔 / 观察记录”两个页面；覆盖 loading、空状态、错误、部分成功、编辑和
  删除确认。
- 在 1024px、736px、360px 验证响应式布局、键盘操作和可见焦点，不得出现页面级横向溢出。
- 3.1 单独覆盖媒体 HTTP：新上传 201、重复内容 200、URL 可读、MIME/空文件/伪 JPEG/大小
  拒绝、文件与数据库去重，以及所有失败路径不残留临时文件。
- 3.2 单独覆盖解析 HTTP：纯文本、纯照片、图文匹配、未匹配照片建草稿、单图失败 warning、
  请求顺序、未知/重复媒体、上游模型失败，并确认 photos/sessions/observations 均无写入变化。
- 3.3 单独覆盖确认写入 HTTP：未确认零写入、完整成功、部分/全部失败、纯文本/纯照片、
  未知/已认领/重复媒体、严格布尔确认和 created/failed 稳定响应。
- 3.4 单独覆盖观测读取 HTTP：最新优先、limit/地点/物种/日期筛选、字面量通配符、空结果、
  详情照片/session、v1 无 session 记录、404/400/422、内部字段不泄露和零写入副作用。
- 3.5 单独覆盖观测编辑 HTTP：单字段/多字段/显式 null、ISO 日期、物种关联一致性、空补丁、
  未知/不可编辑字段、未知 observation/species、事务回滚、照片/session/身份与列表顺序不变。
- 3.6 单独覆盖观测删除 HTTP：204 空响应、未知/重复/非法 ID、列表和详情消失、同 session 其他
  记录保留、照片仅解除 observation 关联、session/物种/文件保留，以及 v1 无 session 记录删除。
- 3.7 单独覆盖物种查询 HTTP：三类名称字段、完全/前缀/子串排序、大小写/Unicode/空白、字面量
  通配符、limit、空结果、400/422、公开字段边界，以及零网络和零数据库写入。
- 3.8 在独立临时 schema 与媒体目录中启动真实 Uvicorn，通过真实 loopback HTTP 连续执行
  `media -> parse -> observations POST -> observations GET/detail -> species -> PATCH -> DELETE`。
  解析阶段使用离线确定性 provider stub，但必须经过正式拆分、照片预处理、taxonomy、匹配和
  组装服务；不得调用真实 DeepSeek/懂鸟/eBird，不得污染开发库或消耗配额。
- 3.8 核对 OpenAPI 已登记 8 个方法/路径组合、关键请求/响应 schema 和状态码；核对未确认零
  写入、parse 零写入、确认后的 session/photo/observation 关系、编辑关系不变、删除后媒体与
  session 保留，以及最终临时 schema/目录清理。
- 3.8 还必须重新运行 3.1–3.7 HTTP 回归、2.1–2.5 服务回归、migration、v1 自检和离线 eval。
  验收中发现缺陷可以在本切片修复并回归，但不得借机增加新 API。

### C3 快速备忘

- `PYTHONPATH=. python scripts/check_v3_c3_quick_memo.py --offline-only` 使用固定模型响应与
  名录夹具，通过 HTTP 验证 S-01 九条草稿及降级原文，无需 PostgreSQL。
- 省略 `--offline-only` 时使用隔离 PostgreSQL schema 额外验证附件、确认、重放、编辑版本锁
  和 D3 待复核。可用 `--sample-dir` 读取原样本正文与两张 JPEG。两个模式都使用 mock，
  真实模型、照片识别及 eBird 调用均为零。

### C4 memo 整理与确认入库

- `PYTHONPATH=. python scripts/check_v3_c4_memo_review.py` 使用隔离 PostgreSQL、真实 loopback
  Uvicorn/Vite 和离线 provider 夹具验证 T-03/T-04。浏览器覆盖 1024、736、360px，最后一档
  使用模拟触控。响应截断、跨浏览器读取、同令牌重放、续办竞争和事务回滚均使用真实 HTTP 路径。

### C5 经历聚合与回看

- `PYTHONPATH=. python scripts/check_v3_c5_outings.py` 使用隔离 PostgreSQL、离线夹具和既有
  loopback Uvicorn/Vite 浏览器验收方式验证 T-08/T-14。迁移自检覆盖 `0005 → 0006 → 0005 → head`。

### D1 对话查询

- 安装开发依赖 `pytest` 后，用 `python -m pytest` 离线验证意图白名单与拒绝分支。
- `PYTHONPATH=. python scripts/check_v3_d1_dialogue_query.py` 使用固定模型响应、隔离 PostgreSQL
  与既有 loopback 浏览器方式验证 T-09–T-11、T-15 计种口径、白名单、拒绝写入及故障恢复。
- 本机验收通过 pytest 20/20、D1 API 35/35、Chromium 五档视口 30/30、传输桩和数据库/媒体
  一致性各 1/1。既有 Vitest 31/31、API 总验收 47/47、五档浏览器 25/25、v1/v2 离线
  eval 13/13 与 6/6、类型检查、lint 和构建均通过。
- 真实 DeepSeek 冒烟独立于回归，最多三次，另行记录。
- 本机真实 DeepSeek 冒烟记录：环境未配置 `DEEPSEEK_API_KEY`，调用 0 次。Chromium 使用模拟
  视口和触控，真实设备、Safari 和 Firefox 未覆盖。

### D2 对话修改

- `python -m pytest` 运行离线模型夹具，验证写意图白名单、字段出处、严格确认及取消。
- `PYTHONPATH=. python scripts/check_v3_d2_dialogue_write.py` 使用隔离 PostgreSQL、真实 HTTP
  与 Chromium 覆盖单项新增、修改、删除、歧义点选、取消和非法意图。API 同时验证预览后数据变化
  引发的冲突、确认重放与审计事务回滚。
- 本机通过 pytest 39/39、D2 API 18/18、Chromium 五档视口 25/25、迁移 45/45、B3 40/40。
  既有 Vitest 31/31、API 总验收 47/47、五档浏览器 25/25、D1 API 35/35、D1 Chromium
  30/30、v1/v2 离线 eval 13/13 与 6/6、类型检查、lint 和构建均通过。
- B4 备份恢复 35/35，含审计行逐字段比对。用 D1 恢复 `0006` 加密包再升级到 `0007` 通过。
- 本机未配置 `DEEPSEEK_API_KEY`，真实模型调用 0 次。Chromium 使用模拟视口和触控，
  真实设备、Safari 和 Firefox 未覆盖。

---

## 10. 唯一权威实施计划

本表是后续切片编号、顺序、边界和状态的唯一执行清单。`v2-requirements.md` 决定产品需求，
本文把需求落实为当前契约；如果二者发生冲突，先按需求修正本文，禁止靠对话临时改号。
`STATUS.md` 只记录本表的执行结果，README 只提供使用说明，二者都不能另立开发顺序。

第 4 步已标记 `v2.0`，v2 遗留项收尾已经提交。当前只执行 **v3 D2 对话修改**。

| 切片 | 状态 / 后续次序 | 只做什么 | 完成与停止条件 |
| --- | --- | --- | --- |
| 0 文档对齐 | 已完成并提交 | 需求、架构、决策和 v1 快照对齐。 | 新会话只读文档即可说明范围与当前切片。 |
| 1 PostgreSQL | 已完成并提交 | Docker PostgreSQL、SQLAlchemy、Alembic、repository 与 v1 Log 兼容。 | migration 通过；v1 eval 13/13。 |
| 2.1 文本拆分 | 已完成并提交 | 一篇笔记拆成多个草稿，共享上下文下发。 | 独立离线测试通过；不访问照片或数据库。 |
| 2.2 照片预处理 | 已完成并提交 | 批量调用懂鸟适配器并输出结构化首候选。 | 离线 stub 测试通过；单图失败可隔离。 |
| 2.3 名录与 dry-run 匹配 | 已完成并提交 | eBird 名录、`species_id` 规范化和只读图文配对。 | 匹配与失败可解释；不写 observations。 |
| 2.4 批量确认写入 | 已完成并提交 | session、照片关系、一次确认和逐条 savepoint。 | completed/partial/failed 与事务回滚通过。 |
| 2.5 未匹配照片草稿 | 已完成并提交 | 可靠的未匹配照片按物种自动生成待确认草稿。 | 同种多图、上下文继承和失败边界通过。 |
| 2.6 v2 固定 eval | 已完成并提交 | 按第 9 节增加 6 条 v2 数据与离线 runner，不改生产能力。 | v2 6/6；2.1–2.5 为 156/156；v1 13/13。 |
| 3.1 媒体上传 API | 已完成并提交 | `POST /api/media`、哈希去重、文件与元数据。 | 201/200、校验和失败清理通过。 |
| 3.2 解析预览 API | 已完成并提交 | `POST /api/parse` 编排拆分、鉴定、匹配和组装。 | 图文/纯文本/纯照片与零持久化通过。 |
| 3.3 确认写入 API | 已完成并提交 | `POST /api/observations` 暴露批量写入。 | 201、部分成功、400/404/409/422 与回滚通过。 |
| 3.4 观测读取 API | 已完成并提交 | 列表、筛选和单条详情。 | 顺序、筛选、照片/session、404 与零副作用通过。 |
| 3.5 观测编辑 API | 已完成并提交 | 受限 PATCH 与物种 ID/展示名一致性。 | 字段语义、回滚和关系不变通过。 |
| 3.6 观测删除 API | 已完成并提交 | 只删除 observation，保留 session 与媒体。 | 204/404/422、外键解除和审计保留通过。 |
| 3.7 物种查询 API | 已完成并提交 | 本地名录联想与确定性相关度排序。 | 名称搜索、排序、边界和零网络/写入通过。 |
| 3.8 API 总体验收 | 已完成并提交 | 真实 Uvicorn 下串行验收 3.1–3.7 和 OpenAPI。 | 完整生命周期 37/37；全量检查 611/611。 |
| 3.9 React 基础工程 | 已完成并提交 | Vite、React、TypeScript、双路由、设计 token、API client 与代理。 | typecheck/lint/build、双路由与代理通过。 |
| 3.10 React 输入流程 | 已完成并提交 | 接入上传、parse、草稿编辑、照片归属、确认写入和部分成功展示。 | 纯文本/纯照片/混合、loading、错误重试和防重复提交通过。 |
| 3.11 React 管理流程 | 已完成并提交（`c5d3dbc`） | 接入筛选、列表、详情、物种联想、编辑和二次确认删除。 | 空态/失败/编辑/删除与媒体展示可用。 |
| 3.12 前端总体验收 | 已合并（PR #1，`622401d`） | 两页真实联调、键盘/触控/响应式验收，修复可复现的状态问题，并补齐 §8.3 最近 N 条只读查询。 | 真实浏览器核心流程通过，1024/736/360px 无页面横向溢出。前端 25/25、离线 13/13 与 6/6、API 37/37。 |
| 4 v2 收尾发布 | 已完成（`5ac62b3`，`v2.0`） | 同步文档、运行完整离线回归、核查 Git 卫生并记录缺口。 | [发布候选报告](handover/DEVELOPMENT_STATUS.md) 留存命令、结果和待决处置。 |
| v2 遗留项收尾 | 已完成并提交（`2225360`） | W1 品牌与帮助、W2 视觉验收、W3 写入重试与编辑冲突、W4 名录预演、W5 媒体清理、W6 S4 离线自检、W7 Git 忽略。 | 逐项留存复现和修复证据，全量离线回归通过。 |
| v3 B1 生产服务形态与 Compose 全栈 | 已提交并推送（`03f5025`） | 同源托管、应用与 PostgreSQL 全栈、空库自动迁移、持久卷、存活及就绪探针。业务行为沿用 v2。 | 双页、离线整理与确认、故障区分、重启保留数据通过；v1 13/13、v2 6/6、API 47/47、前端 28/28 与类型检查、lint、构建全过。`docker build` 和 `docker compose up` 待在有 Docker 的主机上实跑。 |
| v3 B3 诊断与安全日志 | 已提交并推送（`c54db27`） | §6.17 请求关联 ID、Web/DB/模型/识别四类故障与安全诊断，覆盖 R-22。 | T-22 与 B1 探针和同源专项 40/40，10 个哨兵扫描 8 份输出零命中。v1 13/13、v2 6/6、API 47/47、前端 28/28 与类型检查、lint、构建通过。本机无 Docker，容器和部署网关待验证。 |
| v3 C1 观测读服务收口 | 已提交并推送（`ba07dc1`） | §6.18 类型化条件、Web 列表接线、CLI 复用谓词，保留 B3 行为。 | B3/C1 对比 Web 25/25、CLI 12/12。v1/v2 eval 13/13、6/6，API 47/47、读取 42/42，前端 28/28、类型检查、lint、构建、三档浏览器及 B1/B3 40/40。[本机验收记录](handover/V3_C1_ACCEPTANCE.md) 留存命令、矩阵与环境差异，真实 `docker compose up` 待有 Docker 的主机补做。 |
| v3 C2 列表强化 | 已提交并推送（`ac77dc9`） | §6.18 游标翻页、规范物种与展示标签组合筛选、§8.9 URL 深链与详情返回。覆盖 R-05–R-07。 | T-05 11/11、T-06 17/17、T-07 6/6，135 个原始 UUID 分 7 页各一次且最旧详情可达。v1/v2 eval 13/13、6/6，API 47/47、读取 42/42，前端 28/28、类型检查、lint、构建、三档浏览器 15/15、B1/B3 40/40，C1 对比 Web 25/25、CLI 12/12。 |
| v3 B4 备份与恢复 | 已提交并推送（`1821d36`） | §6.19 可换根媒体定位、加密整包导出、隔离校验和空目标恢复。覆盖 R-20。 | T-20 32/32。离线 13/13、6/6，API 47/47、读取 42/42，前端 28/28、类型检查、lint、构建、三档浏览器 15/15，B3 40/40，C1/C2 对比 Web 25/25、CLI 12/12。真实镜像构建和 Compose 验证待补。 |
| v3 D3 生涯清单 | **本地等价验收通过，待 Muse 审查** | §6.20 身份状态和暂行回填、规范 ID 聚合、日期口径、未知分组与深链。覆盖 R-15、R-16。 | T-15 8/8、T-16 11/11、旧包恢复升级与回滚 5/5。v1/v2 eval 13/13、6/6，API 47/47、读取 42/42，迁移 36/36，前端 28/28、类型检查、lint、构建、三档浏览器 15/15，B3 40/40，C1/C2 对比 Web 25/25、CLI 12/12，C2 T-05 11/11、T-06 17/17、T-07 6/6，B4 T-20 32/32。 |
| v3 D3 回填与复核 | 已合并（PR #9，`8ee2287`） | §6.20 来源分档、显式回填工具、待复核分组和批量确认。 | 隔离库回填 9/9、复核 8/8、三档浏览器复核 3/3。v1/v2 eval 13/13、6/6，API 47/47，T-15 8/8、T-16 11/11、旧包恢复升级与回滚 5/5，前端 28/28、类型检查、lint、构建及三档浏览器总验收 15/15。 |
| v3 B2 访问控制 | **本机等价验收通过，待 Muse 审查** | §6.22 私有网关、整站同源、原件无旁路。覆盖 R-21 的访问控制。 | 本机 T-21 等价验收 40/40，v1/v2 eval 13/13、6/6。Compose 配置校验通过，实际容器部署、tailnet 授权和真机验收待测试环境验证。 |
| v3 C3 快速备忘解析 | **本地验收通过，待 Muse 审查** | §6.21，按 S-01 工单实现快速备忘与 v2 确认接线。 | S-01 9/9，整段降级保真，真实 provider 调用 0。隔离库确认、重放、版本锁与 D3 待复核通过。v1/v2 eval 13/13、6/6，C1/C2/D3、API 总验收 47/47、前端 31/31、三档浏览器 15/15 通过。 |
| v3 C4 memo 整理与确认入库 | **本地等价验收通过，待 Muse 审查** | §6.23，复用 C3 和 v2 预览，确认状态、来源与观测同事务提交，失败项可续办。覆盖 R-03、R-04。 | T-03 API 9/9、T-04 API 12/12，C4 三档浏览器 12/12、既有浏览器 15/15。v1/v2 eval 13/13、6/6，API 总验收 47/47，迁移 36/36，Vitest 31/31，类型检查、lint 和构建通过。真实 provider 调用 0。 |
| v3 C5 经历聚合与回看 | **本机等价验收通过，待 Muse 审查** | §6.24，显式经历、备忘、确认批次关联及共用读服务回看。覆盖 R-08、R-14。 | T-14 API 10/10、浏览器 6/6，T-08 API 4/4、浏览器 3/3。v1/v2 eval 13/13、6/6，API 47/47，迁移 42/42，旧删除 28/28，Vitest 31/31，类型检查、lint、构建及既有三档浏览器 15/15。真实 provider 调用 0。验收明细见 [C5 接口设计](interfaces/v3-c5-outings.md#本机验收结果)。 |
| v3 D1 对话查询 | 已提交（`4fbb0a7`，PR #16 待合并） | §6.25，结构化意图、白名单、候选选择和只读执行。覆盖 R-09–R-11。 | T-09–T-11、T-15 计种及既有离线基线。 |
| v3 D2 对话修改 | 本机验收通过，待审查 | §6.26，观测与经历的单项新增、修改、删除，覆盖 T-12。 | 桩模型 pytest、API、Chromium 及既有回归通过，详见第 9 节。 |

C2 本机验收通过 `dpkg -x` 解包 PostgreSQL 16.15，以一次性数据目录和仅监听 loopback 的端口
运行。API 与浏览器使用本地 Uvicorn、Vite、Playwright Chromium、桩与合成数据。B3 另用隔离
PostgreSQL 实例在 Uvicorn 验证构建产物的同源托管与探针。真实 provider 调用为 0。本机无 Docker，
真实 `docker build`、`docker compose up` 与目标网关待在部署环境验证，360px 为模拟触控。

C2 保留 C1 对旧日期文本的比较口径，实测部分非 ISO 文本仍会落入日期范围。C2 按记录已保存的
名录关联筛选；D3 的独立身份状态和日期校验用于 §6.20。

B4 本机用 `dpkg -x` 解包的 PostgreSQL 16.15 启动两个一次性 loopback 实例，在异路径之间做
合成数据恢复。GnuPG、真实 Uvicorn/Vite/Chromium 和离线识别桩通过专项。真实 provider 调用为 0。
本机无 Docker，容器命令待在有 Docker 的主机上补做。

D3 同样使用 `dpkg -x` 解包的 PostgreSQL 16.15 和两个一次性 loopback 实例。合成数据与
本地桩覆盖迁移、恢复、实际 Uvicorn/Vite 和 Chromium 的 1024/736/360px 验收，360px 使用
模拟触控。B3 再验证构建产物的同源托管。真实 provider 调用为 0。本机无 Docker，真实
`docker build`、`docker compose up` 与部署网关待在有 Docker 的主机上验证。

---

## 11. 开发纪律

1. 不改的东西不要碰；一次一个模块、一个可验收切片。
2. 接口或数据结构变化先改本文，并将取舍以三行体写入 `DECISIONS.md`。
3. 任何核心改动后必须跑相关离线自检；存储和 agent 改动必须跑 v1 eval。
4. 本地凭据文件 `credentials.json`、`credentials-*.json` 在任意目录均由 Git 忽略。
4. 真实 API 与带图测试消耗配额，默认不用它们替代离线回归。
5. 不提前引入框架、抽象或 agent；能用明确服务和工具解决的，不上子 agent。
