# 运维值班台

给信息中心值班用的小工具：把主机指标、告警、备份、资产台账的真实运行状态，变成“今天必须处理什么”和一份交接班。

## 它解决什么

- 告警重复：同一 host + service + title 合并，保留次数、首次/最近时间、最高级别。
- 备份超时：按日备/周备不同阈值判断，无成功记录直接阻断。
- 资产风险：证书/授权到期、生产资产无负责人、生产服务无备份、单机多关键服务。
- 交接班：自动生成总体、必须处理、近期变更、待观察、交接备注。

## 日常使用

推荐用真实采集（见下节「真实数据采集」），无需手工导出 CSV：

```bash
C:/Python313/python.exe collect_inventory.py   # 采集本机真实服务/证书/备份 → 入库
C:/Python313/python.exe ops_center.py serve    # 打开值班台 UI（默认读库 db:ops_center）
```

仍支持 CSV 导入模式（把导出的 CSV 放进 `data/inbox/`，刷新或重跑 `report` 即生效）：

```bash
python3 ops_center.py check         # 检查表头
python3 ops_center.py report        # 打印今天的交接班
python3 ops_center.py report --out ~/Desktop/值班交接-$(date +%F).md
```

每天 5 分钟：

1. 运行一次 `collect_inventory.py`（或交给计划任务自动跑）刷新真实台账。
2. 运行 `report --out` 生成交接班 Markdown。
3. 需要看界面时运行 `serve`，逐条点“确认”，审计写入 `data/ops_audit.jsonl`。

想用另一套数据测试，不改 `data/inbox/`：

```bash
OPS_DATA_DIR=./data/test-inbox python3 ops_center.py report
OPS_DATA_DIR=./data/test-inbox python3 ops_center.py serve --port 8891
```

## 数据格式

见 [data/inbox/README.md](data/inbox/README.md)。

## 边界

- 只读：不登录、不执行、不改现有系统；采集 + 规则判断 + 人工确认。
- 本地：默认 `127.0.0.1:8890`（`--port` 或 `OPS_HTTP_PORT` 可改；`start-opscenter.ps1` 用 8893），数据库经 `OPS_DB_DSN` 只读账号接入。
- 可审计：UI 的“确认”写入 `data/ops_audit.jsonl`；值班 Agent 每步写入 `data/agent_audit.jsonl`。

## 真实数据采集

值班台当前主数据来自**真实采集**（非合成）。采集器 `collect_inventory.py` 调用 Windows
PowerShell/WMI 读取本机真实状态，写入 PostgreSQL 的 `assets` / `alerts` / `backups` 三表；
值班台首页、规则引擎与值班 Agent 均即时读库反映真实状态。

运行：

```bash
C:/Python313/python.exe collect_inventory.py            # 采集并入库
C:/Python313/python.exe collect_inventory.py --dry-run  # 只打印，不入库
```

凭据经环境变量传入（`collect_inventory.py` 与 `ops_center.py` 都会自动加载同目录 `.env`，
`.env` 已在 `.gitignore`）：

- `OPS_DB_WRITE_DSN`：写账号（采集写入三表、`/api/metrics/push` 写 metrics）。
- `OPS_DB_DSN`：只读账号（值班台/Agent 读取；写 DSN 未设时写操作回退到它）。

### 各表字段来源

时间类字段统一由 `_parse_ps_time()` 归一化为 ISO 字符串（支持 PowerShell 的
`/Date(epoch_ms)/` 与普通 ISO 两种形态）。

#### assets（真实资产台账）

| 字段 | 服务器 (type=server) | 服务 (type=service) | 证书 (type=certificate) |
|------|----------------------|---------------------|-------------------------|
| id | `srv-{主机名小写}` | `svc-{服务名小写}` | `cert-{指纹前12位}` |
| name | `{主机名}（本机 {OS名}）` | Win32_Service.DisplayName | 证书 Subject |
| type | `server` | `service` | `certificate` |
| ip | `127.0.0.1` | `127.0.0.1` | 空 |
| host | `$env:COMPUTERNAME` | `$env:COMPUTERNAME` | `$env:COMPUTERNAME` |
| port | NULL | NULL | NULL |
| owner | 信息中心 | 信息中心 | 信息中心 |
| vendor | OS 名首词（如 `Microsoft`） | 空 | 证书存储路径（`Cert:\...`） |
| env | 本机 | 本机 | 本机 |
| criticality | high | normal | high |
| expires | NULL | NULL | **证书 NotAfter（真实到期时间）** |
| last_change | 系统上次启动时间 | NULL | NULL |

来源：服务器/服务来自 `Win32_OperatingSystem` + `Win32_Service`（`StartMode='Auto' AND State='Running'`）；
证书来自 `Cert:\CurrentUser\My` 与 `Cert:\LocalMachine\My` 中所有有 `NotAfter` 的条目。

#### alerts（真实告警）

自动启动但当前已停止的服务 → 每条生成一条 `warning` 告警。

| 字段 | 来源 |
|------|------|
| id | `a-svc-{服务名小写}` |
| time | 采集时刻（真实当前时间） |
| host | `$env:COMPUTERNAME` |
| service | Win32_Service.Name |
| severity | 固定 `warning` |
| title | `自动启动服务已停止：{DisplayName}` |
| message | 说明服务启动类型为自动但状态为 Stopped，需核查 |

来源：`Win32_Service`（`StartMode='Auto' AND State='Stopped'`），并过滤掉
更新器/一次性噪声服务（正则 `_NOISE_SERVICE_PAT`：update/edge/google/onedrive 等）。

#### backups（真实备份）

| 字段 | 来源 |
|------|------|
| id | `backup-windows` |
| name | `{主机名} Windows 备份/还原（wbengine={状态}, VSS卷影={数量}）` |
| type | `backup` |
| host | `$env:COMPUTERNAME` |
| path | 空 |
| schedule | `按需/系统托管` |
| last_success | 最近一次系统还原点的 CreationTime（无还原点则为 NULL → 规则引擎判为阻断） |
| target | `本机还原点/VSS` |
| env / owner / criticality | 本机 / 信息中心 / high |

来源：`Win32_Service`（匹配 wbengine/VSS/SQLWriter/backup）取备份引擎状态；
`Win32_ShadowCopy` 计数；`Get-ComputerRestorePoint` 取还原点时间。

> 注：主机 CPU/内存/磁盘指标（`metrics` / `metrics_latest` 视图）由
> `collect_metrics.py` 与 `push-agent/push-metrics.ps1` 采集，来源为
> `Win32_Processor` / `Win32_OperatingSystem` / `Win32_LogicalDisk`。

### 计划任务配置

`push-agent/` 提供两个计划任务安装器（都需管理员权限）：

| 任务 | 安装器 | 频率 | 作用 |
|------|--------|------|------|
| `OpsCenter-CollectInventory` | `install-inventory-task.bat`（调 `.ps1`） | 每天 09:00 | 刷新真实资产/告警/备份台账 |
| `OpsCenter-PushMetrics` | `install-push-task.bat`（调 `.ps1`） | 每分钟 | 推送本机主机指标到 `/api/metrics/push` |

安装（管理员 PowerShell）：

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File push-agent\install-inventory-task.ps1
```

两个安装器都优先用 pwsh 7，回退 powershell 5.1；采集脚本优先用 `C:\Python313\python.exe`
（已装 psycopg2）。卸载：

```bash
schtasks /Delete /TN OpsCenter-CollectInventory /F
schtasks /Delete /TN OpsCenter-PushMetrics /F
```

### 数据口径与脱敏

- 所有数据均来自本机真实系统查询，无任何合成/演示记录；库不可达时才回退 CSV，仍无数据则为空（不使用合成样例）。
- `owner` 默认统一为「信息中心」；对外演示/提交前仍建议替换主机名、单位名等内网信息。
- 只读边界不变：值班台/Agent 仅 SELECT；写入仅限采集器与 `/api/metrics/push`。

## 值班 Agent 与 magpie 大模型

值班 Agent（`agent_loop.py`）采用**规则路由 + 可插拔 LLM** 双层架构：

1. **工具层**：根据意图路由到 `agent_tools.py` 的只读工具，从 PostgreSQL 查真实数据。
2. **组织层**：将工具返回结果交给 LLM 做自然语言组织（结论先行 + 证据 + 建议）。

LLM 端点通过 `.env` 三个变量配置（已在 `.gitignore`，不入库）：

| 变量 | 说明 |
|------|------|
| `OPS_LLM_BASE_URL` | OpenAI 兼容端点，如 `http://172.16.20.248:3425/v1` |
| `OPS_LLM_MODEL` | 模型名，如 `auto/glm-5.3-flash`（magpie 聚合网关中实测可用的模型）|
| `OPS_LLM_API_KEY` | 网关鉴权 key（写入 .env，不在代码中出现）|

**静默降级**：LLM 不可达/超时/429 限流时，自动回退到本地模板组织（数字仍来自真实工具，只是语言更模板化）。无需 API key 也能完整运行。

magpie 网关是多模型聚合（当前 109 个可用模型），通过 `/v1/models` 可查全列表；
实测 `group/gpt-router` 返回 410 Gone，`auto/glm-5.3-flash` 稳定可用。

## 测试

```bash
python3 -m unittest tests.test_ops_center -v
```

`check` 会校验表头、告警级别、时间格式、资产类型和到期日；数据源有问题会直接标出来。
