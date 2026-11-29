# Vibirding 项目交接

审计日期 2026-11-29。读者是接手开发管理的 Muse。新会话可以从 [MUSE_BOOTSTRAP.md](MUSE_BOOTSTRAP.md) 开始，核对 [开发状态](DEVELOPMENT_STATUS.md)、[路线图](ROADMAP.md)、[协作协议](AGENT_WORKFLOW.md) 和 [环境说明](ENVIRONMENT.md)。

## 项目与产品方向

Vibirding 是个人级中文观鸟速记工具。典型用户在一次观鸟后写一篇自然语言笔记，附上若干张照片。笔记往往混有多个物种、相对日期、地点和行为。系统把它拆成可编辑的观测草稿，尝试把照片归到对应记录，展示需要人判断的地方。用户确认一次后，才写入数据库。日后可以按物种、地点、日期查阅，查看原始笔记和照片，并手动修正记录。

**已定方向**

- 产品定位是「观察记录本 + 媒体库」。记录单位是一次观测，输入单位可以是一整篇笔记。一次提交形成一个可追溯批次，保留原文。
- 支持纯文本、纯照片、图文混合。共享地点等上下文下发给相关草稿。匹配使用稳定的内部物种 ID。某物种只对应一条文本草稿时，同种多图归到该条。多条同种文本草稿产生歧义时提示人工处理。单图使用懂鸟首候选，观测数量尊重文字描述。
- 可靠但未匹配的照片按物种合并成待确认草稿。低可靠度、无法识别和映射失败进入提示。确认前可修改字段和照片归属。批次允许部分成功并逐条报告失败原因。
- Web 固定「记一笔」和「观察记录」两个页面。用户确认的视觉方向是 Neo Brutalism，采用奶油底色、强调色、粗边框和硬阴影。桌面和手机共享组件，通过响应式重排，手机详情仍在管理页内。普通查询直接访问资源 API。修改上一笔通过管理页的显式操作完成。
- 技术栈已定为 Python、Pydantic、FastAPI、PostgreSQL 16、SQLAlchemy 2、psycopg 3、Alembic，以及 React、TypeScript、React Router、Vite。v1 CLI 的工具契约和离线 eval 继续保留。运行模型配置为 DeepSeek 的 `deepseek-v4-flash`，由 OpenAI 兼容 SDK 访问，Gemini 实现保留作备用。

**已排除、暂缓和待定**

- 已替换的方案是 JSONL 观测存储。旧观测数据迁移不在 v2 范围，运行轨迹仍使用 JSONL。已否决按物种重命名照片、单靠中文字符串配对、SDK 自动执行工具。
- v2 暂缓登录和多用户、跨提交上下文、流式输出、取消执行、异步队列、产品内多 Agent 编排和多 provider 产品化。Muse 调度 Codex 属于开发协作，与产品运行时分开。生产托管没有获批方案。
- 输入页普通历史查询是**明确需求但尚未实现**。当前最小支持语句、同页呈现方式和验收归属需在 3.12 收口时明确。现有管理页的筛选能力只覆盖其自身。
- 模糊数量怎么呈现、用户指定物种后是否强制加季节检查、物种统计、按种浏览照片、持久化队列和新部署方式均未确认为下一版任务。缓存、幂等键、可访问性回归和依赖锁定是工程建议，见路线图。当前无证据支持把其中任一项当作用户承诺。

## 仓库和边界

- Git 远程为 [takko9ei/Vibirding](https://github.com/takko9ei/Vibirding)。交接基线是本地 `v2` 的 `3b1faa2`，本地远程跟踪引用 `origin/v2` 同值。3.11 位于本机工作区，见状态快照。其他机器只克隆仓库会缺少这批工作。
- [AGENTS.md](../../AGENTS.md) 管执行纪律。[architecture.md](../architecture.md) 是实施契约和唯一切片编号来源。[v2-requirements.md](../v2-requirements.md) 管产品意图，冲突先做文档对齐。[STATUS.md](../STATUS.md) 记项目原有状态，[SNAPSHOT-v1.md](../SNAPSHOT-v1.md) 和 [DECISIONS.md](../../DECISIONS.md) 提供历史依据。交接文件只补充证据、调度和恢复方法。

| 目录 | 职责与入口 |
| --- | --- |
| [vibirding/](../../vibirding/) | CLI、Agent、provider、工具、业务服务、API、数据库和 Pydantic 契约 |
| [frontend/](../../frontend/) | 两页 UI、浏览器 API client、响应式样式、组件交互测试 |
| [migrations/](../../migrations/) | Alembic 管理观测、物种、批次与照片表 |
| [scripts/](../../scripts/) | 各切片自检、名录导入、真实 HTTP 隔离验收 |
| [evals/](../../evals/) | v1 固定用例及历史在线报告、v2 固定批量用例 |
| [docs/](../) | 需求、架构、历史快照和状态。根目录另有 README 和决策记录 |
| 本地 `media/`、`data/traces/`、PostgreSQL volume | 被 Git 排除的用户媒体、调试轨迹和数据库数据 |

## 运行机制与关键取舍

1. **CLI。** [cli.py](../../vibirding/cli.py) 构建消息和工具，注入参考日期，入口是 `python -m vibirding`。[agent/loop.py](../../vibirding/agent/loop.py) 反复请求模型，接收结构化 tool calls，由 [registry.py](../../vibirding/tools/registry.py) 校验、过权限闸并执行，再把结果作为 tool 消息回填。读历史、查近期分布、照片识别和写日志是四个工具。写入须显式同意，CLI 的 `--yes` 是明确的自动授权开关。步骤和可选 token 预算在下一次调用前检查。CLI 每轮写结构化 JSONL trace，用于回看调用、失败和预算事件。[harness/](../../vibirding/harness/)
2. **Web 批量输入。** [CapturePage.tsx](../../frontend/src/pages/CapturePage.tsx) 为每张 JPEG 调用 `POST /api/media`，后端按内容哈希存储和去重，上传本身会保存文件和媒体元数据。`POST /api/parse` 接收正文和媒体 ID，由 [preview.py](../../vibirding/services/preview.py) 同步编排。非空文本执行一次结构化模型拆分，照片由懂鸟适配器上传并轮询。文本拆分、照片预处理、名录规范化、配对和草稿组装保留各自的服务边界。预览只读，重复解析可能重复消耗识别配额。[parse.py](../../vibirding/services/parse.py) · [matching.py](../../vibirding/services/matching.py) · [assembly.py](../../vibirding/services/assembly.py)
3. **确认与管理。** `POST /api/observations` 要求布尔 `confirmed: true`。[batch.py](../../vibirding/services/batch.py) 用外层事务记录 session，逐条 savepoint 隔离失败，并返回 `created` 与 `failed`。逾时后结果可能未知，原确认请求无幂等键。管理页直接组合观测 GET/PATCH/DELETE 和本地物种查询，删除单条记录保留媒体文件、媒体行和原始批次。[api/app.py](../../vibirding/api/app.py) · [ObservationsPage.tsx](../../frontend/src/pages/ObservationsPage.tsx)
4. **存储。** [schemas.py](../../vibirding/schemas.py) 定义跨层契约，[db/](../../vibirding/db/) 分离 session、ORM 和 repository。PostgreSQL 的 `observations`、`species`、`sessions`、`photos` 连接观测、名录、批次和媒体。照片二进制在本地文件系统，经 `/media/` 读取。文件和 DB 之间没有分布式事务，上传异常可能留下孤儿文件，禁止未经批准批量清理。旧 `Log.append/query` 兼容层仍供 v1 使用。[memory/log.py](../../vibirding/memory/log.py)
5. **配置、错误与缓存。** [config.py](../../vibirding/config.py) 从进程环境和仓库根 `.env` 取配置，进程变量优先。工具适配器将上游失败归一化，照片失败可以进入警告而不阻断其他草稿。FastAPI 用 HTTP 状态和响应体表达失败，React 保留可重试状态。当前复用持久化名录与按哈希去重的媒体，解析无跨请求候选缓存或任务队列。CLI trace 可能包含用户文本和位置，Web 没有等价的逐步 Agent trace。

## 鸟类领域质量标准

- 以已导入的 eBird Taxonomy 为规范中文名、科学名和物种键来源。项目用 `speciesCode` 作为源键并维护内部 UUID，导入 locale 为 `zh_SIM`，当前实现筛选 `category=species`。核对实际导入的版本和来源，历史文档的版本号不可代替核对。别名或学名应按名录结果归一，歧义不得靠名称猜测填平。[taxonomy.py](../../vibirding/services/taxonomy.py)
- 区分用户陈述、懂鸟候选、模型描述推断和本地历史。照片识别置信度反映提供方输出。用户给定物种与自动候选冲突时，遵循对应流程的来源优先级和警告规则。需保留无法识别、未映射、歧义的提示以及人工确认路径。
- v1 的 `range_check` 用维护过的地点坐标和 eBird 近期记录，默认 25 km、14 天。它可提供当地近期出现的证据。无记录、地名未命中或任意历史日期不得被解释成该鸟不存在。v2 Web 预览使用本地名录与图文匹配，当前链路不调用季节分布核验。历史 v1 在线 eval 记录的失败不应包装成今日实测结果。[range_check.py](../../vibirding/tools/range_check.py) · [REPORT.md](../../evals/REPORT.md)
- 在产品中保留可溯源的原始笔记、照片来源和不确定性。新增权威断言前先核对资料的地区、日期、适用范围和原文。确认服务条款与图片权利后再重分发名录、照片或上游响应。审计未发现仓库许可证文件，仓库可见性、项目授权和外部数据再分发权限以用户说明及条款为准。避免把私人观察、地点与媒体发布到 PR、交接文档或演示环境。

## 已发现的规格与实现差异

- 需求 §4.2 和架构 §8.3 明示自然语言「最近 N 条」直接走 GET。目前输入页只有 parse 路径，列表 GET 实现在管理页及 API client。详见路线图的 P1 处置建议。
- 需求 §5.3 的早期表述提到单独展示未匹配照片，架构 §7 则确定可靠照片先自动生成草稿，再统一批量确认。当前实现遵循架构的组装和确认设计，前端显示照片来源草稿而未直接渲染 `unmatched_photos` 映射。产品呈现争议先对齐文档，保留确认边界。
- 需求早期提到解析可能包含 eBird 季节核验。当前 Web 使用 eBird 来源的本地名录与懂鸟，季节查询仍是 CLI 工具能力。
- 历史文档描述 v1 已打 tag，本地审计找不到 tag 引用。远端 tag 未单独核验。核对之前避免新建或重写历史 tag。磁盘上的需求文件名为小写 `docs/v2-requirements.md`，部分历史文档以全大写引用，跨平台按实际文件名读取。
