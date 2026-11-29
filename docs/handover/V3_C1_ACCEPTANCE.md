# v3 C1 观测读服务验收

分支 `codex/v3-c1`，基线 `codex/v3-b3` @ `c54db27`。以下命令从仓库根执行，`python`
为 `.venv/bin/python`。原始输出及两个 JSON 快照保存在本机 `/var/tmp/vibirding-c1.3FlHuQ`。

## 本机环境

Python 3.12.3、Node 24.22.1、npm 10.9.4。用 `dpkg -x` 从 `/var/cache/apt/archives/`
解包 PostgreSQL 16.15、客户端以及 `libllvm17t64`、`libpq5`。用 `initdb -U c1 -A trust
--no-locale --encoding=UTF8` 初始化一次性数据目录，`pg_ctl` 以非 root 用户启动，数据库仅监听
`127.0.0.1` 的临时端口。`DATABASE_URL` 指向该实例。B3 脚本使用相同二进制再建独立的临时实例，
用真实 Uvicorn 验证空库迁移和同源托管。浏览器验收使用本地 Playwright Chromium 与 Vite。
子进程取消真实密钥注入，设置 `PYTHON_DOTENV_DISABLED=1`、`NO_PROXY=127.0.0.1,localhost`
及同值的 `no_proxy`。数据、图片和 B3 哨兵均为合成夹具，真实 provider 调用为 **0**。
`$run` 为证据目录，`$pg_bin` 为 `$run/pg/usr/lib/postgresql/16/bin`，`LD_LIBRARY_PATH` 为
`$run/pg/usr/lib/x86_64-linux-gnu`，`PLAYWRIGHT_BROWSERS_PATH` 为本机已有的 Chromium 缓存。

## 回归命令与结果

| 验收 | 实跑命令 | 结果 |
| --- | --- | --- |
| 一次性数据库迁移 | `python -m alembic upgrade head`、`python -m alembic current` | 0001→0004，`0004 (head)` |
| v1 离线 eval | `python evals/run_evals.py` | **13/13**（100%） |
| v2 固定 eval | `python evals/run_v2_evals.py` | **6/6**，清理检查通过 |
| API 总验收 | `python scripts/check_v2_api_acceptance.py` | **47/47**，Uvicorn 和夹具清理通过 |
| API 3.4 | `python scripts/check_v2_observation_reads_api.py` | **42/42**，GET 零数据库写入 |
| 前端测试 | `cd frontend && npm run test` | **28/28**，3 个文件 |
| TypeScript | `cd frontend && npm run typecheck` | `tsc -b` 通过 |
| 前端 lint | `cd frontend && npm run lint` | `oxlint` 通过 |
| 前端构建 | `cd frontend && npm run build` | Vite 8.2.2 构建通过，转换 39 个模块 |
| 浏览器三档 | `python scripts/check_v2_frontend_acceptance.py` | 1024、736、360px 各 **5/5**，共 **15/15**。布局断点、键盘焦点、触控模拟、筛选及清理通过 |
| B1 探针及同源冒烟 | `python scripts/check_v3_b3_diagnostics.py --pg-bin "$pg_bin" --output-dir "$run/b3"` | 同次运行中 **14 项标记 B1 的检查全部通过**，含存活/就绪、空库迁移、两页/JS/媒体同源和 DB/应用重启后数据保留 |
| B3 诊断 | 同上 | **40/40**，10 个哨兵扫描 8 份输出，命中 0；真实 provider HTTP 尝试 0 |

上述命令退出码均为 0。清理前用 `psql` 核对公共 schema 的版本和数据，结果为 `0004`，
`observations`、`sessions`、`photos`、`species` 分别为 0 行，其余非系统 schema 数量为 0。
一次性 PostgreSQL 已停止。

## 对比方法与结果

将 `git archive c54db27` 解包到 `$run/baseline`。两次分别导入
B3 和 C1 的应用代码，用同一脚本、同一个 PostgreSQL 实例、各自隔离的临时 schema 写入同样的
110 条观测和两条名录记录。日期含 NULL、空文本、能落入区间的坏日期和区间外坏日期。记录 A
的时间戳晚于 B、C，但插入序号更早，B 与 C 同时间戳。

```bash
python scripts/check_v3_c1_observation_queries.py --source "$run/baseline" --output "$run/baseline.json"
python scripts/check_v3_c1_observation_queries.py --compare "$run/baseline.json" --output "$run/c1.json"
cmp "$run/baseline.json" "$run/c1.json"
```

每一轮独立断言 Web 的 HTTP 状态、完整错误体、`items` 信封和逐条 UUID 顺序。真实 CLI
`main()` 使用可回显 `read_log` 结果的 `MockClient`，逐条核对退出码和 stdout，trace 输出路径
统一为夹具路径。C1 再与 B3 比较每个完整响应体和 CLI stdout。**两轮各为 Web 25/25、CLI
12/12，`cmp` 退出 0。** 列表成功时条数为 `items` 数组长度，两个版本均只有该字段。以下用
夹具名代指 UUID，数字区间按显示方向逐条展开。

### Web

| 条件 | B3 | C1 |
| --- | --- | --- |
| 地点 `河湾`，含时间戳逆序夹具 | F E D C B A | F E D C B A |
| 地点与标签前后空白 | B A | B A |
| 地点 `%_` 字面量 | H | H |
| `2026-09-01` 至 `2026-09-30` | G E C B A | G E C B A |
| `河湾` 与日期区间 | E C B A | E C B A |
| 展示标签 `同名鸟` | G B A | G B A |
| `同名鸟` 加 A/G 的 `species_id` | G B A | G B A |
| 无规范 ID 的自由标签 | C | C |
| 缺日期，无日期界限 | D | D |
| 缺日期，有日期下界 | 空 | 空 |
| 坏日期，无日期界限 | F E | F E |
| 坏日期，有日期下界 | F E | F E |
| 坏日期，有日期上下界 | E | E |
| 空日期，有日期上界 | H | H |
| 无命中 | 空 | 空 |
| 默认 limit | N102 至 N083，共 20 | N102 至 N083，共 20 |
| 地点与标签都是空白 | N102 至 N083，共 20 | N102 至 N083，共 20 |
| `limit=1` | N102 | N102 |
| `limit=100` | N102 至 N003，共 100 | N102 至 N003，共 100 |
| `limit=2&offset=0` | N102 N101 | N102 N101 |
| `limit=2&offset=2` | N102 N101 | N102 N101 |
| `limit=0` | 422，格式文案 | 422，格式文案 |
| `limit=101` | 422，格式文案 | 422，格式文案 |
| 参数日期 `2026-02-30` | 422，格式文案 | 422，格式文案 |
| 反向日期区间 | 400，日期范围文案 | 400，日期范围文案 |

错误信封均为 `category=web`、`status=rejected`。格式文案为「请求格式不正确，请检查输入后重试。」
日期范围文案为「查询条件无效，请检查日期范围后重试。」

### CLI

| 条件 | B3 输出行顺序 | C1 输出行顺序 |
| --- | --- | --- |
| 地点 `河湾` | A B C D E F | A B C D E F |
| 地点 ` 河湾 ` | 空 | 空 |
| 地点 `%_` 字面量 | H | H |
| 日期 `2026-09-01..2026-09-30` | A B C E G | A B C E G |
| 自由标签 | C | C |
| 地点加无分隔符日期 | A B C D E F | A B C D E F |
| 地点加两端空白的 `..` | A B C E F | A B C E F |
| `..` 保留空日期文本 | H | H |
| 地点加宽松单边下界 | B C E F | B C E F |
| 地点加宽松单边上界 | A C | A C |
| 无标签行与空标签条件 | 空 | 空 |
| 反向日期范围 | 空 | 空 |

## 缺口与尚未验证项

- B3 列表实际只按 `sequence_no DESC`，与审计 §2.1 中的时间戳描述有出入。C1 保留实测顺序，
  新旧排序分歧已用夹具 A、B、C 锁定。
- `species_id` 和 `offset` 在 HTTP 上是未知参数，两者的对比验证的是忽略行为。游标执行、规范 ID
  组合筛选、URL 深链留给 C2。B3 与 C1 的列表均无总数元数据。
- 当前主机无 Docker。真实 `docker build`、`docker compose up` 和目标部署网关仍待验证。360px
  使用 Chromium 模拟触控，物理设备与真实 provider 属于另行验收范围。
