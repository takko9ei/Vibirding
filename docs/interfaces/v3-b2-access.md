# v3 B2 私有访问接口

契约以[架构 §6.22](../architecture.md#622-b2-私有入口访问控制契约)为准。B2 落实
[Q-03 与 T-21](../handover/V3_AUDIT_AND_PLAN.md)，由私网网关授权设备访问整站。

## 请求路径

授权设备 → tailnet 的 TCP 443 → Tailscale Serve → 容器网络命名空间内的 `127.0.0.1:8000`。
网关转发根路径和全部子路径，保留请求主机、原始 HTTPS 协议、方法以及媒体请求头。
数据库通过 Compose 内网连接。原图仍由 `/media/<hash>.jpg` 读取，URL 和照片哈希不承担授权职责。
获准设备使用相同 HTTPS 地址打开页面、刷新深链、调用 API 和加载原图。

| 入口 | 获准设备 | 无授权设备 |
| --- | --- | --- |
| `GET /`、`/observations?observation_id=…`、`/life-list`、`/assets/…` | 页面或资源正常加载 | 网关拒绝 |
| `GET /api/observations`、`/api/observations/{id}`、`/api/life-list` | 返回已有数据 | 网关拒绝 |
| `GET`、`HEAD /media/<hash>.jpg`（含 Range、条件请求） | 200、206 或 304 按既有契约返回 | 网关拒绝 |
| `POST /api/media`、`POST /api/observations`、`PATCH` / `DELETE /api/observations/{id}` | 保持现有状态码与写入语义。同一台获准设备上的跨源网页发起写入时返回 403 | 网关拒绝，数据库与媒体保持原状 |
| `POST /api/parse`、`POST /api/life-list/review/confirm` | 沿用现有整理和复核契约 | 网关拒绝 |
| `/docs`、`/openapi.json`、`/healthz`、`/readyz` | 沿用现有接口 | 网关拒绝 |

私网拒绝可能表现为无法解析、无法建立连接或网关 401/403。验证时先从获准设备请求同一实际存在的资源，
再从未获准设备重复请求。网关前的拒绝无需出现应用的 `X-Request-ID`。

## 网关策略

部署前在 tailnet 中启用 MagicDNS 和 HTTPS。给网关分配 `tag:vibirding`，签发该标签的一次性、非临时节点注册密钥。
在现有策略中合并如下配置，替换示例来源为获准设备的 Tailscale 地址。配置中的源也可使用已经限定设备访问的身份组。
Tailscale 的规则按允许权限并集生效。清除覆盖此网关节点的宽泛允许规则（例如默认 `*` 到 `*`），只授予目标 TCP 443。
该标签不要授予 Funnel 能力。配置好策略后再启动 README 所示的私有服务。
见 [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) 与 [Grants 语法](https://tailscale.com/docs/reference/syntax/grants)。

```jsonc
{
  "tagOwners": { "tag:vibirding": ["autogroup:admin"] },
  "grants": [
    {
      "src": ["100.64.10.20", "100.64.10.21"],
      "dst": ["tag:vibirding"],
      "ip": ["tcp:443"]
    }
  ]
}
```

若设备会以 Tailscale IPv6 地址发起连接，将其获准地址一并列入策略。用真实 IPv4/IPv6 地址运行访问检查。
生产环境只启用根路径 HTTPS 代理，关闭公开 Funnel、其他端口转发和直连容器网段的外部路由。
部署主机和 Docker 管理权限属于可信边界。源码开发叠加配置只用于本机且不接入私网网关。

生产应用对浏览器写请求校验 `Origin`（如有）和 `Sec-Fetch-Site`，在路由与请求体解析前拒绝跨源写入。
源由请求的 HTTPS 协议和 `Host` 确定。Uvicorn 只采信 loopback 代理提交的转发信息，Serve 保留 `Host` 并设置 HTTPS 协议。
生产响应使用 `Cache-Control: private, no-store` 和 `Cross-Origin-Resource-Policy: same-origin`，禁止
缓存保留私有响应及其他来源嵌入媒体原件。探针沿用 `Cache-Control: no-store`。

## T-21 验收步骤

1. 用独立的测试部署和合成数据。从获准手机上传 JPEG 并确认一条记录。记下设备、同源地址、观测 UUID、
   媒体 URL 和原件 SHA-256。用另一获准设备读回列表、详情、原件，校验原始字节。刷新详情深链，
   核对资源请求仍然同源，并编辑一次后从手机读回。
2. 从未加入 tailnet 的设备，以及已加入但无 TCP 443 授权的设备，重放上表中的读取和合成写请求。
   原图分别直接 `GET`、`HEAD`、带 `Range: bytes=0-7` 和带授权响应 `ETag` 的 `If-None-Match` 请求。
   写请求使用与授权样例同样结构的有效载荷。确认每项都由网关拒绝，再用获准设备查证记录和媒体无变化。
3. 对照 `docker compose ps`，查询 `docker compose --profile private port app 8000` 和
   `docker compose port postgres 5432`，确认没有已发布端口。分别从 LAN 与未授权 tailnet 设备尝试访问部署主机、
   网关节点的 `8000` 和 `5432`，比对 IPv4/IPv6 可达性。执行
   `docker compose --profile private exec tailscale tailscale serve status`，检查只有私有 HTTPS 根路由，
   无 Funnel 或独立媒体转发。停掉网关后，远程入口必须不可达。
4. 启动生产服务后，从同一台获准设备的一个外部网页发送跨源写请求，预期 403 且无副作用。
   恢复并重启服务后，从第二台设备再次读取同一 UUID、编辑结果与原件，确认持久性。

`python scripts/check_v3_b2_access.py --port <隔离 PostgreSQL 端口>` 使用本机构建产物、真实 Uvicorn、
模拟网关授权和临时数据库执行可复跑的等价验收。脚本沿用 B4 浏览器验收脚本的 PostgreSQL 夹具，
需安装 Python Playwright 和 Pillow。真实 tailnet 策略、容器网络及手机和平板另在部署环境按上表核对。
