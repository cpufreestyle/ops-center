-- ============================================================
-- 主机监控指标表（局域网 Windows 采集）
-- 一台机器一次采集 = 一行；同一主机保留最近一次作为最新状态
-- 执行：psql -U postgres -d ops_center -f schema_metrics.sql
-- ============================================================

CREATE TABLE IF NOT EXISTS metrics (
  id          serial PRIMARY KEY,
  host        varchar(128) NOT NULL,
  ip          varchar(64),
  collected_at timestamptz NOT NULL DEFAULT now(),
  cpu_pct     numeric(5,1),
  mem_used_pct numeric(5,1),
  mem_total_gb numeric(8,2),
  mem_free_gb  numeric(8,2),
  uptime_hours numeric(10,1),
  disks       jsonb,            -- [{"device":"C:","used_pct":89.1,"free_gb":22.0}, ...]
  raw         jsonb             -- 采集器原始输出，便于排查
);

CREATE INDEX IF NOT EXISTS idx_metrics_host ON metrics(host);
CREATE INDEX IF NOT EXISTS idx_metrics_time ON metrics(collected_at DESC);

-- 每台主机最新一条
CREATE OR REPLACE VIEW metrics_latest AS
SELECT DISTINCT ON (host)
  host, ip, collected_at, cpu_pct, mem_used_pct,
  mem_total_gb, mem_free_gb, uptime_hours, disks
FROM metrics
ORDER BY host, collected_at DESC;

-- 只读账号可见
GRANT SELECT ON metrics TO ops_ro;
GRANT SELECT ON metrics_latest TO ops_ro;
