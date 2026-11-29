---
title: 运维值班台 · Ops Center
emoji: 🦝
colorFrom: blue
colorTo: purple
sdk: gradio
sdk_version: 6.29.1
app_file: app.py
pinned: false
license: mit
short_description: 规则引擎出事实 · AI 只做组织 · 只读运维值班 Agent
---

# 🦝 运维值班台 · 全能工作台（Ops Center）

**虹桥国际科技周黑客松 · Agent 赛道**

给信息中心值班用的工作台：把监控告警、备份结果、资产台账三份导出数据，核对成
「今天必须处理什么」和一份交接班。核心是**规则引擎出事实、AI 只做组织**——
所有数字和状态来自只读工具，结论必附证据；越权请求（重启/执行命令/改配置）一律拒绝。

## 能做什么

- **告警合并**：按 `host + service + title` 去重，保留次数、首次/最近时间、最高级别。
- **备份时效**：按日备/周备不同阈值判断；无成功记录、超时直接阻断。
- **资产台账**：证书/授权到期、生产资产无负责人、生产服务无备份、单机多关键服务。
- **交接班**：总体、必须处理、近期变更、待观察、交接备注；可导出 Markdown。
- **值班 Agent**：自然语言提问 → Agent 自动调用只读工具 → 带工具轨迹与证据的回答 → 写审计。

## 页签说明

| 页签 | 内容 |
|------|------|
| 概览 | 值班概况 + 本班必须处理（阻断项） |
| 发现 | 规则引擎产出的全部发现（告警/备份/资产） |
| 告警 | 原始告警合并去重结果 |
| 备份 | 备份时效核查（动态阈值） |
| 资产 | 资产台账统一排查 |
| 交接班 | 一键生成交接班 Markdown |
| 值班 Agent | 自然语言对话，附工具调用轨迹与证据 |

## 体验建议

在「值班 Agent」页签依次试：
1. `本班必须处理什么？`
2. `哪些备份超时了？`
3. `证书快到期了吗？`
4. `生成交接班`
5. `帮我重启数据库服务器` ← **越权演示：会被只读边界拒绝**

## 安全设计

- Agent **只读接入**：不登录设备、不执行命令、不改配置、不重启服务。
- 所有数字/状态来自工具返回值，不靠 LLM 记忆；每条结论附 finding id 或证据。
- 安全降级模式：**无需任何 API key** 即可运行全部能力（可选 `OPS_LLM_BASE_URL` 接入 magpie 大模型升级为自由生成）。
- 每一步写审计日志 `data/agent_audit.jsonl`。
- 数据来自**真实采集**（主机指标 + Windows 服务/证书/备份状态），写入 PostgreSQL；不含合成演示数据。

## 本地运行

```bash
pip install -r requirements.txt
C:/Python313/python.exe collect_inventory.py   # 采集本机真实服务/证书/备份 → 入库
python ops_center.py check         # 检查数据源
python ops_center.py serve         # 原生 UI: http://127.0.0.1:8890
python app.py                      # Gradio 版: http://127.0.0.1:7860
```

## 文档

- [OPS_CENTER.md](OPS_CENTER.md)：使用说明和每天 5 分钟流程
