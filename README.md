# Vibirding · 观鸟速记 Agent

> 把一整篇观鸟笔记、照片或两者一起交给 Web 应用。先查看和编辑多条观测草稿，
> 再一次确认写入。也可以用 CLI 快速记录一条观测或查询个人历史。

一个**个人级**的单 agent + 工具循环项目。
循环、工具协议、权限、预算、可观测 trace、固定 eval。运行时大模型是 **DeepSeek**（OpenAI 兼容端点，手动函数调用）。

---

## 它解决什么问题

野外记录鸟况时你只想快速丢一句 `傍晚 葛西临海公园 家燕 十几只 低空飞`，
不想当场填表。Vibirding 把这句自然语言笔记：

- 抽成结构化字段（地点 / 日期 / 时段 / 种 / 数量 / 行为 / 原文…）；
- 拿不准种时，调**懂鸟**做图片鉴种、或调 **eBird** 取当地当季物种清单再挑种；
- 按"用户指定 > 图片鉴定 > 描述推断"的优先级裁决物种来源；
- 写入前**必须经你确认**，然后事务化保存到 PostgreSQL；
- 之后你可以直接问"我在某地记录过哪些鸟"，它查日志回答。

以上是 CLI 的单条流程。Web 把整篇笔记拆成草稿，逐张鉴别照片，以本地 eBird 名录中的
`species_id` 匹配图文。可识别且有明确物种的未匹配照片会生成待确认草稿。观察记录页支持筛选、
查看原图、编辑和删除。

---

## 功能亮点

- **三路鉴定 + 优先级裁决**：用户指定种名 / 图片鉴种（bird_id）/ 描述推断（经 range_check 核验），冲突时按规则打 flag。
- **eBird 季节/分布核验**：`range_check` 取该地近期实际记录的物种清单，把"开放式鸟类学问答"收敛成"清单内选择题"。
- **懂鸟视觉鉴种**：`bird_id` 对本地图片做鉴种（异步两步 + 轮询全封装在工具内）。
- **写入权限闸**：唯一的写工具 `append_log` 执行前必须过闸（真人 y/n/a，或 `--yes` 自动）。
- **预算与容错**：步数 + token 双上限、优雅收尾；工具失败统一归一化、不崩循环。
- **结构化 trace**：每一步落一行 JSONL，既是 debug 工具也是"这个 agent 想了什么"的回放。
- **两档 eval**：固定用例集一条命令出通过率（离线回归保险 / 在线真实质量）。

---

## 架构与数据流

CLI 围绕 `model → tool → model` 组织一个回合。所有工具按注册、校验、执行和归一化
`{ok, output}` 的流程运行。Web 使用独立的上传、解析预览、确认写入 API，与 CLI 共用 PostgreSQL。

```mermaid
flowchart TD
    U["乱糟糟的观鸟笔记<br/>(+ 可选本地图片路径)"] --> M
    subgraph LOOP["Agent 回合循环 (model → tool → model)"]
      M["DeepSeek 模型<br/>(手动函数调用)"]
    end
    M -->|按需调用只读工具| BID["bird_id<br/>懂鸟视觉鉴种"]
    M --> RC["range_check<br/>eBird 季节/分布核验"]
    M --> RL["read_log<br/>个人历史 / 弱先验"]
    BID -. 结果回填 .-> M
    RC -. 结果回填 .-> M
    RL -. 结果回填 .-> M
    M -->|整理出一条 Observation| GATE{"写入权限闸<br/>y / n / a"}
    GATE -->|允许| LOG[("PostgreSQL<br/>observations")]
    GATE --> SUM["给用户最终总结<br/>(每步落一行 trace)"]
```

| 工具          | 读/写     | 作用                                                   |
| ------------- | --------- | ------------------------------------------------------ |
| `read_log`    | read      | 查你自己的历史观测（个人弱先验）                       |
| `range_check` | read      | 该地近期 eBird 实际记录的物种清单（权威季节/分布核验） |
| `bird_id`     | read      | 本地图片 → 候选鸟种 + 置信度（懂鸟）                   |
| `append_log`  | **write** | 写入一条 Observation（**唯一过权限闸的工具**）         |

> 把乱笔记整理成结构化字段**不是一个工具**，而是模型的本职——它推理后直接把结果填进 `append_log` 的参数里。

完整设计见 [docs/architecture.md](docs/architecture.md)（唯一事实来源）。

---

## 快速开始

### Compose 私有同源服务（B1/B2）

在有 Docker 和 Compose 的主机上，先按 [B2 接口设计](docs/interfaces/v3-b2-access.md)
启用 tailnet HTTPS、配置获准设备和 `tag:vibirding` 的 443 授权。将该节点的一次性注册密钥
写入 Git 忽略的根目录 `.env` 中的 `VIBIRDING_TAILSCALE_AUTHKEY`，再从仓库根目录运行：

```bash
docker compose --profile private up --build -d
docker compose --profile private exec tailscale tailscale serve status
```

获准的手机、平板和电脑使用 `serve status` 显示的同一个私有 HTTPS 地址打开应用。页面、构建资源、
API 和原图均经该入口。生产 Compose 不发布宿主机端口。注册成功后可从 `.env` 移除一次性注册密钥，
网关使用卷 `vibirding_tailscale_state` 中的节点状态重连。
首次启动会等待 PostgreSQL 的 TCP 健康检查，再由 Uvicorn 在监听 HTTP 前运行
`alembic upgrade head`（当前 `0005`）。空库会创建四张业务表；已有库只执行待应用的前向迁移。
`docker compose --profile private restart` 保留数据库和媒体卷，普通停机可用
`docker compose --profile private down`。从 B1 升级时先停止旧部署，再使用私有 profile 启动，确保移除旧端口映射。
数据库卷 `vibirding_postgres_data` 和媒体卷 `vibirding_media_data` 保存业务数据。
Compose 将媒体卷挂载到 `/app/media`。新照片只记录相对媒体根的哈希文件名。

变量由调用 shell 或 Git 忽略的根目录 `.env` 注入。Compose 只传递应用需要的变量。

| 变量 | 用途 |
| --- | --- |
| `VIBIRDING_BUILD_SHA` | 构建参数。发布时从干净的 checkout 注入实际提交 SHA，例如 `VIBIRDING_BUILD_SHA="$(git rev-parse HEAD)" docker compose --profile private up --build -d`。缺省时探针标记为 `development`，SHA 为 `null`。 |
| `POSTGRES_PASSWORD` | PostgreSQL 初始化口令。省略时使用 Compose 中已有的本地开发默认值。已有卷沿用创建时的数据库口令。 |
| `VIBIRDING_DATABASE_URL` | 可选的容器连接串覆盖，传入应用时名为 `DATABASE_URL`。默认使用 Compose 内网的 `postgres:5432`。若口令含 URL 保留字符，在覆盖值中使用百分号编码后的口令。宿主机直接运行应用则配置 `.env.example` 所示的 `DATABASE_URL`。 |
| `VIBIRDING_TAILSCALE_AUTHKEY`、`VIBIRDING_TAILSCALE_HOSTNAME` | 私有网关的首次注册密钥与节点名。节点名缺省为 `vibirding`。 |
| `DEEPSEEK_API_KEY`、`HHO_API_KEY`、`EBIRD_API_KEY` | 按现有业务需要注入，迁移、探针和页面加载无需这些凭证。需导入物种名录时可在配置 eBird 凭证后运行 `docker compose exec app python scripts/import_ebird_taxonomy.py`。 |

获准设备可在私有 HTTPS 地址访问 `/healthz` 和 `/readyz`。前者只检查应用存活，后者检查数据库连通性、
迁移版本和构建标识。网关未连通时可用 `docker compose exec app` 在容器内访问相应的 loopback 探针。
用 `docker compose --profile private ps` 和 `docker compose --profile private logs app postgres tailscale` 定位故障。

| 现象 | 定位 |
| --- | --- |
| 容器内两个探针均无法连接 | 应用尚未监听。检查 Compose 服务状态及以下启动日志。 |
| 就绪探针 `503 db_unavailable` 或启动日志 `status=db_unavailable` | 数据库无法访问。运行中的应用仍可通过存活探针，启动阶段的连接失败会终止启动。Compose 等待 PostgreSQL 健康期间可先看 PostgreSQL 日志。 |
| 启动日志 `status=migration_failed` | 应用已连接数据库，迁移或迁移后的版本校验失败。启动终止。运行中的就绪探针也会报告 `503 migration_not_at_head`，表明库版本与代码 head 不一致。 |

直接在源码目录运行同源服务时，先按下节安装 Python 依赖并配置 `DATABASE_URL`，再从仓库根目录运行。

```bash
(cd frontend && npm ci && npm run build)
python -m uvicorn vibirding.api.deployment:create_service_app --factory --host 127.0.0.1 --port 8000
```

B1 本机验收使用 Node/npm 生成构建产物，由真实 Uvicorn 同源提供，并用
`dpkg -x` 从缓存包解包的 PostgreSQL 16.15 在 `/var/tmp` 启动一次性 loopback 实例，验证空库、
离线整理与确认、停库及重启。`docker build` 和 `docker compose up` 的真实容器验证待在有
Docker 的主机上补做。

### 查找 Web 故障（B3）

| 类别 | 页面或 API 的表现 | 恢复操作 |
| --- | --- | --- |
| Web | 已打开的页面提示无法连接 Web 服务。网关可能返回 502，应用内故障返回 500 `web/failed`。 | 检查页面连接和服务进程，查看 `/healthz`，服务恢复后重试。 |
| DB | 页面提示数据库暂时无法访问。业务 API 与就绪探针返回 503 `db_unavailable`。 | 稍后重试，持续失败时检查 PostgreSQL 和 `/readyz`。遇到 `migration_failed` 或 `migration_not_at_head` 时检查迁移和构建版本。 |
| 模型 | 整理返回 502 `model/failed`，提示模型配置、请求失败或返回格式无效。 | 先重试整理。配置或格式问题持续时检查模型服务。已上传照片可以继续用于整理，纯照片整理不依赖 DeepSeek。 |
| 识别 | 预览仍返回 200，整理提示标出识别失败的照片。没有草稿时页面也会显示。 | 检查照片或稍后重新整理，也可以补充文字说明物种。其他草稿仍可确认。 |

从页面错误提示复制「请求 ID」，或在浏览器开发者工具的 Network 面板里查看该次请求响应头
`X-Request-ID`。用 `docker compose logs app | grep -F "request_id=<ID>"` 查找关联日志，
本地运行则在 Uvicorn 输出中查找。整理请求可对应 `parse`、模型及识别阶段，确认对应 `confirm`。
连接中断时页面仍显示发出的 ID。若没有对应应用日志，检查网关和启动状态。每次 HTTP
请求使用各自的 ID，页面重试确认会复用同一批次令牌。

应用日志使用固定阶段、类别、状态、耗时、HTTP 状态和关联 ID。需要代理时仅透传 ID 和记录这些字段，
关闭含请求路径、查询串或正文的访问日志与调试日志。Vite 原生 `DEBUG=vite:proxy` 会记录 URL，
仅用于合成数据调试。CLI 原文回显与 agent trace 已登记为
独立后续工作。B4 的备份清单留在受保护备份包内。

B3 用 Node 24.22.1、npm 10.9.4、Python 3.12.3、真实 Uvicorn、Vite、Chromium 及
从缓存 Debian 包解包的 PostgreSQL 16.15 在本机等价验收。构建前端后，用解包安装目录下的
`initdb` 和 `pg_ctl` 运行下列脚本。它会启动并清理一次性 loopback 数据库、媒体目录和 Web
进程，保留故障输出供审查。沿用系统 PostgreSQL 二进制时可直接指向对应的 `bin` 目录。
脚本另需 Python Playwright、Chromium 和 Pillow。

```bash
LD_LIBRARY_PATH="$pg_root/usr/lib/x86_64-linux-gnu" .venv/bin/python scripts/check_v3_b3_diagnostics.py \
  --pg-bin "$pg_root/usr/lib/postgresql/16/bin" --output-dir /var/tmp/vibirding-b3-diagnostics
```

脚本使用合成输入与 provider 桩。当前主机无 Docker，真实容器构建、`docker compose up`
和部署网关仍待目标环境验证。

### 手动整包备份与换机恢复（B4）

备份包含数据库、笔记原文、登记照片的原始字节和关联。包外只有加密文件。命令使用
`DATABASE_URL` 和 `VIBIRDING_MEDIA_DIR`，媒体根未配置时使用仓库的 `media/`。
在源码环境中把 PostgreSQL 16 的 `pg_dump`、`pg_restore` 和 GnuPG 的 `gpg`、`gpgconf`
加入 `PATH`。运行命令时还需要一个可隐藏输入的交互终端。
以下两条命令分别在源环境和目标环境中执行。

```bash
.venv/bin/python scripts/backup.py export /path/to/backup/vibirding.tar.gpg
.venv/bin/python scripts/backup.py restore /path/to/backup/vibirding.tar.gpg
```

导出可在 Web 运行时执行。它持有媒体维护锁，等待正在提交的上传，期间新的上传发布和清理会等待。
数据库清单和 dump 读取同一快照。请暂停数据库迁移，以及任何直接修改媒体目录的操作。
将输出放在媒体根以外有写权限的目录。已有同名文件会保留。
导出目录与目标媒体卷需支持硬链接和目录同步，以发布完整文件。

恢复请在换机或隔离环境使用一套新的、尚未执行迁移的空 PostgreSQL 16 数据库与空媒体根。
使用目标数据库所有者执行恢复。该角色需要 `CREATEDB` 权限和对同实例 `postgres` 数据库的
连接权限，以建立并清理验证库。
运行前停用目标 Web、CLI 写入、清理及其他操作该库和媒体卷的进程。用运行 Web 服务的系统账号
执行恢复，以便服务读取恢复出的原件。媒体根的父目录须已存在。
使用可信来源、与当前 Alembic head 兼容的包。恢复完成后启动指向目标库和新媒体根的服务，
通过 `/readyz`、观测详情和原图核对结果。换根时保留旧照片行，系统先查新根下以哈希命名的原件，
找不到时才尝试核验历史绝对路径。

Compose 运行方式如下。导出在源主机运行。恢复在新主机或独立 Compose 项目执行，先仅启动
PostgreSQL 并使用未初始化的数据库和媒体卷。以下示例依赖重建后的 B4 镜像和一个已经存在的
宿主机备份目录。该目录需授权容器 UID/GID `10001` 写入导出文件，并能读取待恢复的文件。

```bash
backup_dir=/absolute/path/to/private/backup-directory
docker compose run --rm -v "$backup_dir:/backups" app \
  python scripts/backup.py export /backups/vibirding.tar.gpg

docker compose up -d --wait postgres
docker compose run --rm --no-deps -v "$backup_dir:/backups:ro" app \
  python scripts/backup.py restore /backups/vibirding.tar.gpg
docker compose up -d app
```

导出输入两次口令，恢复输入一次。口令只在终端隐藏输入并经管道传给 GnuPG。将口令存到自己选用的
密码管理器是一个保管办法。换机时从选定的保管处取回对应包的口令。**如果遗失口令，该包无法恢复。**
GnuPG 提供标准 OpenPGP AES-256 对称加密和完整性校验。本地与镜像使用相同工具和包格式。
操作期间用 `TMPDIR`（默认系统临时目录）下权限受限的目录存放明文和工作文件，需为 dump、
原件及归档预留空间。恢复还需要 PostgreSQL 验证库及目标库的空间。

口令错误、缺件、哈希不符、版本不符或目标已有业务数据时，命令退出非零。先核对口令、包来源、
版本及目标设置，再重试；损坏包应换用另一份经验证的副本。目标恢复事务明确失败时，命令回收本次
新发布的原件。若进程中断，保持目标停用并核验数据库。目标仍为空时，可用同一包重试，匹配的
已发布原件会复用。如果硬中断在媒体根遗留 `.restore-*` 临时文件，确认恢复进程已停且目标库为空后，
移出这些临时文件再重试。提交结果无法确认时保留媒体，核对目标版本、表计数和原图后再启动服务。

B4 的本机演练使用两个从缓存 Debian 包解出的 PostgreSQL 16.15 loopback 实例、GnuPG、合成笔记
及 JPEG、真实 Uvicorn/Vite/Chromium 和离线识别桩。真实 provider 调用为 0。本机无 Docker，
镜像构建、`docker compose up` 及上述容器命令待在有 Docker 的主机实跑。

**恢复旧包到 D3。** 格式 1 的 `0004` 包须先用 B4 基线 `1821d36` 的
`python scripts/backup.py restore <包路径>` 恢复到新的空数据库及媒体根。
随后在 D3 源码目录将 `DATABASE_URL` 指向该恢复库，执行
`python -m alembic upgrade head`，确认 revision 为 `0005` 后启动 D3。D3 导出的
`0005` 包直接用 D3 的恢复命令。还原时保留原始展示标签、UUID、笔记和照片关联。

### 源码开发

需要 Python 3.10+ 和本地 PostgreSQL。使用 Compose 时需要 Docker。启动 Web 前端还需要
Node.js（本轮使用 24）和 npm。

```bash
git clone <this-repo> && cd Vibirding
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# Linux/macOS:        source .venv/bin/activate
pip install -r requirements.txt

# PowerShell: Copy-Item .env.example .env
# Linux/macOS: cp .env.example .env
# 编辑 .env，或直接通过环境注入 DATABASE_URL
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d postgres
python -m alembic upgrade head
python scripts/import_ebird_taxonomy.py
```

源码开发叠加文件仅将 PostgreSQL 发布到宿主机 loopback，私有部署使用主 Compose 文件。
宿主机 Alembic、CLI 和测试可通过该端口连接数据库。Docker Engine 28.0.0 之前的版本可能允许
同一二层网段访问发布到 loopback 的端口。[Docker 端口发布文档](https://docs.docker.com/engine/network/port-publishing/)

Compose 启动本地 PostgreSQL，Alembic 升级至 `0005`。名录导入命令使用 `EBIRD_API_KEY`
访问 eBird，并幂等更新 PostgreSQL。运行离线验收时由脚本加载名录样例，可跳过该导入。
`python scripts/import_ebird_taxonomy.py --dry-run` 使用相同名录下载与校验，读取本地名录并报告
预计新增、更新和跳过的数量，全程无数据库写入。
`DATABASE_URL` 的本机示例见 `.env.example`。

**启动 Web API**。

```bash
python -m uvicorn vibirding.api.app:create_app --factory --reload
```

启动后可打开 <http://127.0.0.1:8000/docs>，在交互文档中使用 `POST /api/media` 上传
`photo`。当前只接受不超过 2 MiB 的 JPEG；文件按内容哈希去重，并可通过响应里的
`/media/<hash>.jpg` 地址读取。命令行也可以这样上传：

```bash
curl.exe -F "photo=@D:\path\bird.jpg;type=image/jpeg" http://127.0.0.1:8000/api/media
```

上传得到 `media_id` 后，可以在交互文档中调用 `POST /api/parse`：

```json
{
  "text": "今天在井之头公园看到3只灰喜鹊和两只鸬鹚",
  "media_ids": ["上传接口返回的 media_id"]
}
```

它会同步完成文本拆分、照片鉴种、物种名录匹配并返回确认前预览。这个接口不会写入观测；
真实图文解析需要在 `.env` 配置 `DEEPSEEK_API_KEY`，带照片时还需要 `HHO_API_KEY`。

检查并按需编辑返回的 `draft_observations` 后，调用 `POST /api/observations`：

```json
{
  "text": "原始整篇笔记",
  "media_ids": ["本批次的全部 media_id"],
  "observations": ["/api/parse 返回并经用户确认的草稿对象"],
  "confirmed": true,
  "client_token": "489cf9f4-11c2-4312-9595-de3a54bc998f"
}
```

只有 JSON 布尔值 `true` 会触发写入。接受确认后返回 201；`created` 列出成功记录，`failed`
列出逐条失败原因，因此部分失败不会丢掉已经成功的记录。
一次确认使用一个新 UUID。响应丢失或超时后，用同一令牌原样重试会返回原批次结果。同令牌携带
不同内容返回 409。旧客户端可以省略令牌，此时每次请求独立写入。

写入后可以直接读取最近记录，不经过大模型：

```text
GET /api/observations?limit=10
GET /api/observations?place=井之头&species=灰喜鹊&date_from=2026-09-01&date_to=2026-09-30
GET /api/observations/<observation_id>
```

列表按最新记录优先，返回照片数量和缩略图 URL；详情另外返回全部照片以及该记录所属 session
的整篇原始笔记和当前 `version`。查询只读取 PostgreSQL，不消耗 DeepSeek、懂鸟或 eBird API 配额。

管理页提交详情中的 `version` 和需要修改的字段：

```http
PATCH /api/observations/<observation_id>
Content-Type: application/json

{
  "version": 1,
  "place": "葛西临海公园",
  "obs_date": "2026-09-05",
  "count": 7,
  "behavior": "潜水觅食"
}
```

成功返回更新后的完整详情，版本加一。旧版本返回 409，请刷新记录后重新编辑。编辑不会改变
记录 ID、创建时间、来源、session 或照片归属；不传的
字段保持原值，可空字段传 `null` 才会被清除。

删除单条记录使用：

```text
DELETE /api/observations/<observation_id>
```

成功返回空响应 `204 No Content`。删除 observation 不会删除它所属的 session、照片元数据或
磁盘图片；照片只会解除与该 observation 的关联，媒体 URL 仍可访问。

本地 POSIX 环境可运行 `python scripts/cleanup_orphan_media.py`，查看媒体根目录中无数据库
引用且已过 24 小时宽限期的文件。报告包含路径、大小和原因，传入 `--apply` 才执行删除。

编辑表单的物种联想直接查询本地名录：

```text
GET /api/species?q=乌鸦
GET /api/species?q=Corvus&limit=10
```

它会搜索规范中文名、科学名和别名，并按完全匹配、前缀匹配、子串匹配排序。默认最多返回
20 条，不调用 eBird 网络，因此不会消耗 API 配额。

**API key（在 `.env` 里配）**：

| 变量               | 是否必需              | 用途                                     | 申请                             |
| ------------------ | --------------------- | ---------------------------------------- | -------------------------------- |
| `DEEPSEEK_API_KEY` | **必需**              | 运行时大模型                             | <https://platform.deepseek.com/> |
| `EBIRD_API_KEY`    | range_check/名录导入需要 | eBird 季节分布与物种名录              | <https://ebird.org/api/keygen>   |
| `HHO_API_KEY`      | CLI 或 Web 带照片解析时需要 | 懂鸟视觉鉴种 | <https://ai.open.hhodata.com/>   |

**跑一条**（记得从仓库根、用 venv 的 python）：

```bash
python -m vibirding "傍晚葛西临海公园家燕十几只在低空飞"
```

**离线 eval**（不需要任何 API key 或外部网络，但需要本地 PostgreSQL）：

```bash
python evals/run_evals.py     # 离线 eval，应 13/13
python evals/run_v2_evals.py  # v2 批量解析与匹配 eval，应 6/6
```

**API 总体验收**（同样不调用外部 provider，但会启动一个临时 Uvicorn 服务）：

```bash
# Linux/macOS，从仓库根目录运行
NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost python scripts/check_v2_api_acceptance.py
```

该脚本使用独立临时数据库 schema 和媒体目录，通过真实 HTTP 走完上传、解析、确认、读取、
物种查询、编辑和删除；结束后会自动清理测试数据。

**启动本地网页（另开一个终端，先保持 FastAPI 正在运行）：**

```bash
cd frontend
npm ci
npm run dev
```

浏览器打开 <http://127.0.0.1:5173/>。网页开发服务器会把 `/api` 和 `/media` 自动转发给
`http://127.0.0.1:8000`；需要修改目标时，复制 `frontend/.env.example` 为 `.env` 后调整
`VITE_API_TARGET`。

当前“记一笔”页面已经可以选择多张 JPEG、输入整篇笔记、查看并编辑拆分草稿、调整照片归属，
再用唯一的“确认写入”按钮保存。解析失败会保留输入供重试；写入结果会分别列出成功项和失败
原因。

没有附图时，输入“最近 N 条”或“最近 N 条记录”（N 为 1–100）可在同页直接查阅历史，
只发列表 GET 请求。

`/observations` 管理页已经可以按物种、地点和日期筛选记录，查看全部关联照片与原始批次笔记，
并在页内编辑或删除。编辑物种时使用本地名录联想；删除前必须二次确认，而且只删除 observation，
不会删除照片文件或 session。列表、详情、编辑和删除错误都会保留在页面中供重试。

前端自动验收可在 `frontend/` 中运行：

```bash
npm test
npm run typecheck
npm run lint
npm run build
```

浏览器验收使用真实本地 Vite、FastAPI 和 PostgreSQL，覆盖 1024 / 736 / 360px。依赖安装和
复跑命令见[发布候选报告](docs/handover/DEVELOPMENT_STATUS.md#全量回归命令与结果)。

---

### 生涯清单（D3）

从顶部导航进入「生涯清单」。已确认且仍能关联到本地 eBird 名录的规范物种 ID 各计一次。
同种不同标签会归并；点物种名称查看全部计入该种的观测，点观测标签可打开原始记录。
首见和最近按合法的 `YYYY-MM-DD` 观测日期计算。身份已确认的缺日期或日期无效记录仍计种，
并可在「全部观测」找到。清单也会单独列出这些记录。

「身份待复核」表示旧记录的名录关联还需核实，或确认时名录已找不到提交的物种 ID。
「无法映射」表示记录没有可用的规范 ID。两组均不参与种数、首见或最近。升级时，旧记录有 ID
保留为待复核，无 ID 为无法映射，历史标签保持原样。人工复核操作与回填规则留待后续批准。
维护名录时，在导入记录中注明实际 eBird release 与来源。

API 为 `GET /api/life-list` 与 `GET /api/life-list/{species_id}`。Web 钻取地址为
`/life-list?species_id=<物种 UUID>`。

## 用法

统一入口 `python -m vibirding "<文本>" [选项]`。**记录**还是**查询**由模型自己判断，不用记子命令：

```bash
# 记录一条新观测（结尾会调 append_log 写盘，写前问你 y/n/a）
python -m vibirding "早上 葛西临海公园 大嘴乌鸦 3只"

# 查询历史（只调 read_log 读回、不写盘）
python -m vibirding "我在葛西临海公园记录过哪些鸟"

# 带一张本地图片做视觉鉴种
python -m vibirding "水元公园一只小鸟腹部橙红抖尾" --image bird.jpg
```

选项：

| 选项            | 作用                                    |
| --------------- | --------------------------------------- |
| `--image PATH`  | 附一张本地鸟类图片，交给 bird_id        |
| `-y, --yes`     | 自动同意写入，跳过确认（演示 / 脚本化） |
| `-v, --verbose` | 打印完整分步 trace（默认只打简洁结果）  |
| `--max-steps N` | 单回合步数预算（默认 6）                |

每次运行都会在 `data/traces/` 落一份 JSONL 轨迹，可事后回看每一步。

---

## Eval：通过率是量化出来的，不是"我试了下好像行"

固定用例集 13 条（`evals/tasks.yaml` 题目 + `evals/answers.yaml` 答案，**分文件防泄题**），一条命令出通过率：

| 档   | 命令                                 | 结果              | 含义                                                                                |
| ---- | ------------------------------------ | ----------------- | ----------------------------------------------------------------------------------- |
| 离线 | `python evals/run_evals.py`          | **13/13 = 100%**  | MockClient + 桩工具 + PostgreSQL 临时 schema；零外部网络/零 key → **回归保险** |
| 在线历史 | `python evals/run_evals.py --online` | **11/13 = 84.6%** | v1 S7 的历史实测，会调用真实服务 |

v2 固定离线用例由 `python evals/run_v2_evals.py` 执行，本轮为 **6/6**。

两条在线未过用例的逐条归因见 [evals/REPORT.md](evals/REPORT.md)。

---

## 设计取舍（几条代表性的）

- **手写 agent harness，不用 LangChain 等框架**——个人级单 agent，逻辑就一个回合循环；手写才能把每一步看懂、可控、可测。
- **写入类操作过权限闸，且闸在执行路径内**——写入是唯一不可逆操作，"未经同意绝不落盘"必须内建、不能事后补。
- **PostgreSQL 由 SQLAlchemy + Alembic 管理**——运行时用 ORM/repository 保持业务边界，数据库结构通过版本化 migration 演进。
- **季节核验是主 agent 调的普通工具，不是核验子 agent**——它只是"取一份数据"，单步无状态，工具契约已够，子 agent 会凭空加复杂度。

完整取舍记录见 [DECISIONS.md](DECISIONS.md)。

---

## 已知边界（诚实写）

- **用户指定种名时不必然做季节核验**：如"7 月的红嘴鸥"（反常）——模型可能直接采信用户种名而不调 range_check 标 `season_unusual`（eval t04）。
- **模糊量词不估值**："十几只 / 几只"这类会被留空，不折算成整数（eval t02）。
- **CLI 保持单条观测**，批量记录可使用 Web。
- **Web 解析同步执行**，照片鉴种会产生等待。确认响应丢失后，先在观察记录页核对是否已保存，再决定是否重试。
- **read_log 起步为空**：个人历史要攒；起步阶段鉴种主力是 bird_id + range_check。

---

## 项目结构

```
vibirding/          # 主包：cli 入口 + 循环 + 工具 + 记忆 + harness + llm 适配
├── cli.py          #   统一入口（python -m vibirding）
├── agent/          #   loop.py 回合循环 · prompt.py 系统提示
├── tools/          #   registry + read_log/range_check/bird_id/append_log
├── db/             #   SQLAlchemy session / ORM / repository
├── services/       #   文本/照片解析、名录匹配、预览组装、批量确认写入
├── api/            #   FastAPI 工厂与 3.1–3.7 HTTP 接口
├── memory/         #   log.py：保持 v1 append/query 外观
├── harness/        #   permissions / budget / trace
└── llm/            #   deepseek_client（运行时）· mock（离线）· client（Gemini 备用）
migrations/         # Alembic 数据库结构版本
evals/              # 固定用例 + run_evals.py 两档打分 + REPORT.md
scripts/            # check_sX/check_v2_db 自检 + 少量专项手动入口
docs/               # architecture.md（唯一事实来源）· STATUS.md（进度快照）
data/               # gitignore：运行时 JSONL trace（按需自动创建）
Dockerfile          # B1 前端构建和 Python 运行镜像
docker-compose.yml  # B1 应用和 PostgreSQL 全栈
frontend/           # Vite + React + TypeScript Web 应用
```

---

## v2 发布状态

存储、批量流程、Web API 和两页前端已完成。3.12 总体验收随 PR #1 合并至 `v2`（`622401d`）。
第 4 步的离线复验已完成，候选文档待 Muse 审查。验收命令、证据和遗留项见
[发布候选报告](docs/handover/DEVELOPMENT_STATUS.md)。完整切片状态见
[架构 §10](docs/architecture.md#10-唯一权威实施计划)。
