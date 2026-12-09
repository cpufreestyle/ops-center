-- ============================================================
-- 运维值班台 · 外部数据库 · 建库脚本
-- 数据库：PostgreSQL（小浣熊数据库面板原生支持）
-- 字段与 ops-center 现有 CSV 一一对应，不新增字段
-- 执行：psql -U postgres -f schema.sql
-- ============================================================

-- 1) 建库（psql 里用 \c 连接；本文件按「先建库再 \c ops_center」执行）
--    若用超级用户一键执行，可先： CREATE DATABASE ops_center;

-- 2) 建只读角色：值班台/小浣熊统一用它，只能 SELECT
DO $$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ops_ro') THEN
    CREATE ROLE ops_ro WITH LOGIN PASSWORD 'CHANGE_ME_OPSRO';
  END IF;
END
$$;

-- ============================================================
-- 表 1：assets 资产台账（12 字段，对齐 assets.csv）
-- ============================================================
CREATE TABLE IF NOT EXISTS assets (
  id           varchar(64)  PRIMARY KEY,
  name         varchar(128) NOT NULL,
  type         varchar(32)  NOT NULL,
  ip           varchar(64),
  host         varchar(128),
  port         integer,
  owner        varchar(64),
  vendor       varchar(64),
  env          varchar(32),
  criticality  varchar(16),
  expires      timestamptz,
  last_change  timestamptz
);

-- ============================================================
-- 表 2：alerts 告警（8 字段，对齐 alerts.csv）
-- ============================================================
CREATE TABLE IF NOT EXISTS alerts (
  id        varchar(64) PRIMARY KEY,
  time      timestamptz NOT NULL,
  host      varchar(128),
  service   varchar(128),
  severity  varchar(16) CHECK (severity IN ('critical','warning','info')),
  title     varchar(256),
  message   text
);

-- ============================================================
-- 表 3：backups 备份（11 字段，对齐 backups.csv）
-- ============================================================
CREATE TABLE IF NOT EXISTS backups (
  id            varchar(64) PRIMARY KEY,
  name          varchar(128) NOT NULL,
  type          varchar(32),
  host          varchar(128),
  path          varchar(256),
  schedule      varchar(64),
  last_success  timestamptz,
  target        varchar(128),
  env           varchar(32),
  owner         varchar(64),
  criticality   varchar(16)
);

-- ============================================================
-- 索引：常见查询路径
-- ============================================================
CREATE INDEX IF NOT EXISTS idx_alerts_time    ON alerts(time DESC);
CREATE INDEX IF NOT EXISTS idx_alerts_sev     ON alerts(severity);
CREATE INDEX IF NOT EXISTS idx_alerts_host    ON alerts(host);
CREATE INDEX IF NOT EXISTS idx_backups_host   ON backups(host);
CREATE INDEX IF NOT EXISTS idx_assets_env     ON assets(env);

-- ============================================================
-- 表 4：ip_inventory IP 地址台账明细（12 字段，对齐 IP 地址表 202209 sheet）
-- 与 assets 的关系：assets 是「值班视图」（核心字段喂规则引擎），
-- ip_inventory 是「审计明细」（保留 IP 表原始列，供盘点/追溯）。
-- 两表以 ip 关联；本表由 xls_to_inventory.py 从 .xls 全量生成。
-- ============================================================
CREATE TABLE IF NOT EXISTS ip_inventory (
  ip             varchar(64)  PRIMARY KEY,
  form_factor    varchar(64),   -- 设备形态：台式机/笔记本/服务器…（原表无表头列）
  purchase_date  varchar(32),   -- 购入日期（原表整列为空，留字段备用）
  model          varchar(256),  -- 设备型号
  asset_tag      varchar(128),  -- 固定资产编号
  info_tag       varchar(128),  -- 信息委编号
  room           varchar(128),  -- 所在房间
  user_name      varchar(64),   -- 人员（user 是保留字，故用 user_name）
  mac            varchar(64),   -- MAC 地址
  disk_sn        varchar(128),  -- 硬盘编号
  host_sn        varchar(128),  -- 主机编号
  os_license     varchar(64),   -- 系统授权：正版win7/非正版…（原表无表头列）
  department     varchar(128),  -- 部门/用途：法规科/办公室/服务器…（原表无表头列）
  notes          varchar(256)   -- 备注：原高纯电脑/空置在机房…（原表无表头列）
);

CREATE INDEX IF NOT EXISTS idx_ipinv_user   ON ip_inventory(user_name);
CREATE INDEX IF NOT EXISTS idx_ipinv_room   ON ip_inventory(room);

-- ============================================================
-- 只授予 ops_ro 只读权限（四张表 SELECT）
-- ============================================================
GRANT USAGE ON SCHEMA public TO ops_ro;
GRANT SELECT ON assets, alerts, backups, ip_inventory TO ops_ro;
