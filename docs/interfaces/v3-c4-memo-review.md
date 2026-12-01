# v3 C4 memo 整理与确认接口

本设计细化 [架构 §6.23](../architecture.md#623-c4-memo-整理与确认入库契约)。

## 整理

```text
POST /api/parse
{mode: "memo_review", text, media_ids[], reference_date?}
-> 200 MemoReviewPreview
```

预览包含原文 `raw_text` 和以下 `MemoReviewSource` 字段。

| 字段 | 用途 |
| --- | --- |
| `mode`、`memo_status` | 固定模式 `memo_review`，C3 解析状态 `parsed / unparsed` |
| `trip`、`media_ids` | C3 共享上下文、时间锚和原始附件顺序 |
| `draft_observations`、`unmatched_photos`、`warnings`、`job_status` | §6.7 初始组装结果及待确认标记 |
| `excerpts` | 文本草稿 ID 到 `{start, end}` 的映射，按 Unicode 码位截取完整原文 |
| `context_sources` | `obs_date / place / time_of_day` 到原文范围的映射，省略无字面来源的字段 |
| `photos[]` | 每图的 `photo_id / url / original_filename / species_label / confidence / status / client_draft_id / warning`。归属为初始匹配或自动草稿 ID，未指派为 null |

照片状态沿用 `PhotoMatchPlan`。自动草稿从 `unmatched_photos` 和 `photos[]` 查原图。模型
降级返回逐字原文和 C3 提示，草稿、来源范围和逐图结果为空。C4 工作稿可逐条编辑，以同一草稿
ID 关联初始候选和原文范围。

## 确认与恢复

```text
POST /api/memo-reviews/confirmations
{confirmed: true, client_token, observations[], preview}        # 首次
{confirmed: true, client_token, observations[], previous_token}  # 续办
-> 201 BatchWriteResult

GET /api/memo-reviews/confirmations/{client_token}
-> 200 {client_token, raw_text, status, source, observations[], result,
        available_media_ids[], previous_token, continued_by}
```

结构错误返回 422，确认值为 false 或工作稿集合不符返回 400。首次预览必须已解析，原文范围和
草稿 ID 必须有效，源照片列表须按附件顺序且与数据库媒体元数据一致。服务保存本次浏览器提交的
来源快照，并校验其内部和媒体引用的一致性。上一确认不存在时返回 404，令牌改载荷或已有
后继批次时返回 409。Web 从失败项恢复时按上次确认的可用媒体快照清理照片引用并保留其他
编辑内容。续办提交时按数据库当前的媒体归属校验。

首次确认和续办完成前都可使用 URL `/?memo_confirmation=<client_token>` 定位提交结果。
未提交时查询返回 404。收到响应前保留本机原请求，明确重试时原样提交。
查询和重放都无需调用 provider。后续编辑或删除观测不改变提交时的快照或重放结果。

## 验收夹具

- T-03 固定参考日，备忘含「昨天」、共享地点与时段、两个种及两条同种候选。离线照片桩覆盖
  唯一匹配、同种歧义及未识别照片。编辑日期、地点与物种并移派照片，核对初始来源、当前归属、
  原文与工作稿的对应关系及零观测写入。
- T-04 在同一预览中提交可写与不可写项，真实 loopback HTTP 在提交后截断响应。独立客户端
  读回已提交状态并原样重放，核对成功 UUID 唯一、失败草稿及附件仍可用。修复失败项并明确用新
  令牌确认。另验证事务级回滚、竞争续办和旧 v2 调用。真实 provider 调用为零。

## 本机验收结果

PostgreSQL 16.15 一次性实例、Uvicorn、Vite 和 Chromium。1024、736、360px 各通过 C4
4/4 和既有浏览器 5/5，360px 为模拟触控。真实 Docker 部署、tailnet 与物理设备未验证。

| 回归 | 结果 |
| --- | --- |
| T-03、T-04 API | 9/9、12/12 |
| v1/v2 离线 eval、API 总验收、迁移 | 13/13、6/6、47/47、36/36（head 0005） |
| 前端 | Vitest 31/31，类型检查、lint、构建通过 |
| v2 服务 2.1–2.5 | 文本拆分 29/29、照片预处理 26/26、名录匹配 43/43、批量写入 35/35、未匹配照片 30/30 |
| v2 API 专项 | 上传 33/33、解析 38/38、确认 50/50、读取 42/42、编辑 33/33、物种 21/21 |
| 旧 delete 自检 | 指定基线 `15af3e1` 与 C4 各 28/28 |
| C2、C3 | T-05 11/11、T-06 17/17、T-07 6/6，S-01 9/9 |
| D3 | T-15 8/8、T-16 11/11、旧包迁移与回滚 5/5，回填 9/9、复核 8/8、浏览器复核 3/3 |
| B2、B3、B4 | 本机入口 40/40、诊断 40/40、备份与恢复 32/32 |
