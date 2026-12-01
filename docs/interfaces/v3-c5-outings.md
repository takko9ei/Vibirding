# v3 C5 经历接口

契约以 [架构 §6.24](../architecture.md#624-c5-经历聚合与回看契约) 为准。

## 创建与确认

```text
POST /api/outings
{outing_id: UUID, title: str, place?: str | null, obs_date?: "YYYY-MM-DD" | null}
-> 201 OutingSummary

POST /api/memo-reviews/confirmations
{confirmed: true, client_token, observations[], preview, outing_id?: UUID | null}
-> 201 BatchWriteResult
```

经历由用户创建和选择。创建重试沿用同一 UUID 和字段。确认时选定经历的请求和结果一起提交。
续办保持 C4 请求形状，从上一批继承 memo；每次提交仍有自己的 session 和确认快照。
首次 session 是备忘原文来源，由外键保护。

```text
经历 A
  memo 甲 → 首次确认 session 甲 → 观测甲、照片甲
          → 续办确认 session 甲-2 → 续办观测、续办照片
  memo 乙 → 首次确认 session 乙 → 观测乙、照片乙
经历 B（可与 A 同日同地）
  memo 丙 → 确认 session 丙 → 观测丙
旧确认 session → 原确认结果、观测、照片
无 session 的旧观测 → 观察记录详情
已上传未认领的照片 → 保留原件，等待既有整理流程
```

批次照片随原 session 回看。删除单条观测依然执行 §6.14，保留原批次照片。

## 读取

```text
GET /api/outings
-> 200 {items: OutingSummary[]}

GET /api/outings/{outing_id}
-> 200 OutingDetail
```

| 类型 | 字段 |
| --- | --- |
| `OutingSummary` | `outing_id, created_at, title, place, obs_date` |
| `OutingDetail` | `OutingSummary` 全部字段、`memos: OutingMemo[]`、`observations: OutingObservation[]`、`species: OutingSpecies[]` |
| `OutingMemo` | `memo_id, raw_text, sessions: OutingSession[]`。备忘初次批次及各批次依 `created_at, session_id` 升序展示，原文取首次提交。 |
| `OutingSession` | `session_id, created_at, status, photos: ObservationPhoto[]` |
| `OutingObservation` | §6.12 `ObservationSummary` 加 `session_id` 与 `date_issue: "missing" | "invalid" | null` |
| `OutingSpecies` | `species_id, canonical_chinese_name` |

观测链接使用 `/observations?observation_id=<UUID>`，物种链接使用
`/observations?species_id=<UUID>`。观察记录页把缺失或非法日期显示为「日期未知」，既有过滤
仍使用 §6.18 的文本日期条件。

## 验收夹具

- T-14 在经历 A 中用两个不同 memo 的首次确认录入两个批次和各自照片，另测同一 memo 的
  失败续办、确认重放、拒绝后重新提交及删除后的原图回看。验证经历 B 为同日同地独立经历，
  旧批次和无 session 旧观测仍能在观察记录单独打开，未认领上传独立保留。
- T-08 用两次同地出行及异地观测覆盖同种三日，再添加该种未知日期记录。别名使用同一
  物种 ID，另有未确认记录。打开 A 只见本趟成员及去重物种，点击物种进入既有完整记录查询。
  逐项核对所有匹配记录的日期、地点及详情，验证未知日期提示。
- 迁移保留 `0005` 旧批次、观测、照片和确认快照。带 C5 数据降级后保留旧表原有字段及关系，
  再升级不会重建分组。隔离备份覆盖新增表及关系。
- 浏览器使用现有 Uvicorn/Vite/Playwright 路径覆盖 1024、736、360px，包含生产同源深链注册。
  provider 全程使用离线桩。

## 本机验收结果

使用解包的 PostgreSQL 16.15 和隔离测试库，Uvicorn、Vite 与 Playwright Chromium 通过
loopback 联调。API 总验收将 `NO_PROXY` 与 `no_proxy` 限定到本机。360px 的主要操作使用
模拟触控。所有测试使用合成数据、原件和离线 provider 桩，真实 provider 调用为 0。
实际 Docker 构建和 Compose 部署、tailnet 与物理设备未验证。

| 项目 | 结果 |
| --- | --- |
| T-14 | API 10/10，浏览器 6/6 |
| T-08 | API 4/4，浏览器 3/3 |
| 三档浏览器 | 1024、736、360px 各 C5 3/3、既有套件 5/5 |
| v1/v2 固定离线 eval | 13/13、6/6 |
| API 总验收 | 47/47 |
| 迁移 | 42/42，head `0006`，完成 `0005 → 0006 → 0005 → 0006` 及空库升级 |
| 前端 | Vitest 单 worker 31/31，类型检查、lint、构建通过 |
| 旧删除自检 | 28/28，沿用原脚本 |
| v2 服务专项 | 文本 29/29、照片预处理 26/26、名录匹配 43/43、批量写入 35/35、未匹配照片 30/30 |
| v2 API 专项 | 上传 33/33、预览 38/38、确认 50/50、读取 42/42、编辑 33/33、物种 21/21 |
| 既有自检 | S1 28/28、S3 19/19、S4 30/30、S5 38/38、S6 24/24、孤儿媒体 13/13 |
| C1/C2 | C1 基线对比 Web 25/25、CLI 12/12，T-05 11/11、T-06 17/17、T-07 6/6 |
| C3/C4 | S-01 金标准 9/9，T-03 API 9/9、T-04 API 12/12、C4 三档浏览器 12/12 |
| D3 | T-15 8/8、T-16 11/11，旧包迁移与回滚 5/5，回填 9/9、复核 8/8、浏览器复核 3/3 |
| B2/B3/B4 | 私有入口本机等价 44/44，诊断及生产同源 40/40，加密备份与恢复 34/34 |
