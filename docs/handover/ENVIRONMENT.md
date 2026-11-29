# Vibirding 开发、测试与调试环境

命令以 Windows PowerShell 为例，从仓库根运行。现有工作区为 `D:\Files\CodePlace\Vibirding`，新机器优先使用用户提供的 checkout，或克隆 [Git 仓库](https://github.com/takko9ei/Vibirding) 的 `v2`。核对 [开发状态](DEVELOPMENT_STATUS.md) 中的本地未提交 3.11 与实际基线。

## 运行环境与首次初始化

- README 声明 Python 3.10+。当前机器的虚拟环境是 Python 3.14.0。依赖安装未在全部声称支持的 Python 版本逐一验证。
- 本机 Node 24.11.1、npm 11.6.2 跑过当前前端。新环境优先复用 Node 24。前端构建与测试工具的 Node 要求各异，不能单凭 Vite 的最低版本判断整套命令可用。
- Docker Desktop 或可用的 Docker Engine + Compose，使用 `postgres:16-alpine`，持久化 volume。Windows 本机核对 Docker Linux engine 可达和 5432 端口。

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
# 仅在尚无本地配置时复制模板，保留用户已有 .env。
if (!(Test-Path .env)) { Copy-Item .env.example .env }
docker compose up -d postgres
docker compose ps
.venv\Scripts\python.exe -m alembic upgrade head
.venv\Scripts\python.exe -m alembic current
```

迁移目标按当前仓库核对，审计基线包含 `0001`–`0003`。真正的物种名称联想和图文匹配需要待测库中有名录。已有可用名录时不必重新导入。新开发库如需要全量名录并已具备 eBird 配置与访问授权，运行 `.venv\Scripts\python.exe scripts/import_ebird_taxonomy.py`。这一步访问外网并写入名录。隔离自检自己注入样例。

```powershell
Set-Location frontend
npm ci
```

Windows 可直接调用虚拟环境 Python，便于规避激活脚本权限和误用系统解释器。其他系统使用 `.venv/bin/python`，路径分隔符和环境变量设法按对应 shell 调整。

## 启动与检查

从仓库根启动 PostgreSQL 后，在一个终端启动 FastAPI，在另一个终端启动 Vite。

```powershell
# 从仓库根，需先完成 migration。
.venv\Scripts\python.exe -m uvicorn vibirding.api.app:create_app --factory --host 127.0.0.1 --port 8000 --reload

# 第二个终端从仓库根执行。
Set-Location frontend
npm run dev
```

- FastAPI 的 OpenAPI 界面在 [本机 API 文档](http://127.0.0.1:8000/docs)。可先对 `GET /api/observations?limit=1` 做只读冒烟，空列表是正常响应。
- 首页 [记一笔](http://127.0.0.1:5173/) 与 [观察记录](http://127.0.0.1:5173/observations) 走相对路径。Vite 把 `/api` 与 `/media` 转发给 8000。浏览器页面入口 HTTP 200 仅检查前端入口。代理拒绝连接时检查 FastAPI、后端端口和 `VITE_API_TARGET`。生产构建的静态文件需要同源路由或反向代理设计才能使用后端。公开部署需要独立批准。
- CLI 帮助可运行 `.venv\Scripts\python.exe -m vibirding --help`。真实 CLI 例子为 `python -m vibirding "傍晚在公园看见三只家燕"`，需要模型凭证且会产生 API 调用。CLI 使用 `--verbose` 及 `data/traces/` 追踪。后端看 Uvicorn 日志及接口状态，前端看请求负载与响应。记录日志摘要时清理位置、笔记、媒体路径和凭证。

## 环境变量与费用

| 名称 | 用法与安全注入 |
| --- | --- |
| `DATABASE_URL` | SQLAlchemy 同步 PostgreSQL URL，使用 `postgresql+psycopg` 驱动。根 `.env.example` 有本机模板。离线测试仍需要可达 PostgreSQL、当前业务表和创建/清理测试 schema 的权限。 |
| `DEEPSEEK_API_KEY` | 真实 CLI 和默认 Web parse 服务使用。当前工厂首次构造解析服务会初始化 DeepSeek client，因此纯照片真实 Web parse 也需配置此 key，即使该请求不发送文本模型调用。 |
| `HHO_API_KEY` | 懂鸟真实照片识别。Web 上传本身可离线处理，解析照片时调用外部服务。样例和日志中的旧免费额度只属历史信息。 |
| `EBIRD_API_KEY` | 真名录导入及 v1 CLI 近期分布检查。v2 读本地名录、搜索和匹配不要求每次调用 eBird。 |
| `GEMINI_API_KEY` | 备用 Gemini provider/对应调试路径。默认不需配置。 |
| `VITE_API_TARGET` | 前端开发代理目标，可放前端本地 `.env`。它是地址，不放密钥。 |

优先通过授权的本机环境变量或秘密管理器注入后端凭证，也可用 Git 忽略的本地 `.env`。验证变量只报告存在与否，避免打印值和带密码的连接串。检查 `git status`、`git check-ignore .env frontend/.env` 和提交文件清单。保护本地媒体、测试材料和 trace。Compose 模板面向本机开发，注意其数据库端口映射与无认证 Web API 的暴露范围。不要用 `docker compose down -v` 做普通停机，它会删除数据库卷。

DeepSeek 真实调用可能按 token 计费。懂鸟按账户可用配额处理，重复 parse 会再次请求识别。eBird 依赖凭证、服务条款和可用配额。当前真实套餐、价格和余额均未核验。真实素材外发前确认用户允许和预算。离线检查使用本地替身，不需要这些 API key。

## 测试和构建

```powershell
# 仓库根。API 验收启动临时 Uvicorn，以替身提供模型与识别输出，
# 实际执行解析链路、数据库事务和媒体处理。
.venv\Scripts\python.exe evals/run_evals.py
.venv\Scripts\python.exe evals/run_v2_evals.py
.venv\Scripts\python.exe scripts/check_v2_api_acceptance.py
# 迁移或数据库结构变化时补跑。
.venv\Scripts\python.exe scripts/check_v2_db.py
```

专项脚本见 [STATUS.md](../STATUS.md)。`evals/run_evals.py --online` 需要真实服务并可能扣费，获得授权后再运行。数据库测试通过隔离 schema 和临时目录验证，硬中断后可能留下残留，按协作协议确认归属再处理。

```powershell
Set-Location frontend
npm test
npm run typecheck
npm run lint
npm run build
```

前端测试用 Vitest、Testing Library 和 jsdom，验证交互及请求意图。真实浏览器、真实 UI 对应用服务及 1024/736/360px 仍由 3.12 验收。沙箱如果拒绝本机 TCP，走最小范围本地网络审批。若看到 `connection refused` 或 Docker Linux engine 管道缺失，先确认进程服务和容器状态，再重跑。停止时只停止本任务启动的临时进程，保留数据库卷。
