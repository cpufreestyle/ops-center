# config 目录

本目录原先存放合成演示数据 `ops_assets.json`（srv-app-01 等虚构资产），
现已随「模拟改真实」一并移除。

- 真实资产/告警/备份：由 `collect_inventory.py` 采集本机真实状态写入 PostgreSQL。
- 真实主机指标：由 `collect_metrics.py` / `push-agent/push-metrics.ps1` 采集。
- 白名单工具仍在此目录：`network_tools.json`（本地工具卡片）。
