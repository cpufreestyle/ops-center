-- 自动生成：把现有 CSV 演示数据灌入 ops_center 库
-- 重新生成：python make_seed.py
BEGIN;

-- assets <- assets.csv
TRUNCATE assets;
INSERT INTO assets (id, name, type, ip, host, port, owner, vendor, env, criticality, expires, last_change) VALUES ('srv-app-01', '统计业务应用服务器', 'server', '10.20.1.11', NULL, NULL, '信息中心', '华为', '生产', '高', NULL, '2026-11-15 22:10:00+08'::timestamptz);
INSERT INTO assets (id, name, type, ip, host, port, owner, vendor, env, criticality, expires, last_change) VALUES ('srv-db-01', '统计业务数据库服务器', 'server', '10.20.1.21', NULL, NULL, '信息中心', '华为', '生产', '高', NULL, '2026-11-15 22:00:00+08'::timestamptz);
INSERT INTO assets (id, name, type, ip, host, port, owner, vendor, env, criticality, expires, last_change) VALUES ('srv-web-01', '统计门户 Web 服务器', 'server', '10.20.1.31', NULL, NULL, '信息中心', '浪潮', '生产', '高', NULL, NULL);
INSERT INTO assets (id, name, type, ip, host, port, owner, vendor, env, criticality, expires, last_change) VALUES ('srv-backup-01', '备份服务器', 'server', '10.20.1.41', NULL, NULL, '信息中心', '华为', '生产', '高', NULL, NULL);
INSERT INTO assets (id, name, type, ip, host, port, owner, vendor, env, criticality, expires, last_change) VALUES ('srv-file-01', '文件与附件服务器', 'server', '10.20.1.51', NULL, NULL, NULL, '浪潮', '生产', '中', NULL, NULL);
INSERT INTO assets (id, name, type, ip, host, port, owner, vendor, env, criticality, expires, last_change) VALUES ('svc-report', '联网直报服务', 'service', '10.20.1.11', 'srv-app-01', 8080, '业务一处', 'XX 软件', '生产', '高', NULL, '2026-11-15 23:30:00+08'::timestamptz);
INSERT INTO assets (id, name, type, ip, host, port, owner, vendor, env, criticality, expires, last_change) VALUES ('svc-portal', '统计门户', 'service', '10.20.1.31', 'srv-web-01', 443, '信息中心', '自研', '生产', '高', NULL, NULL);
INSERT INTO assets (id, name, type, ip, host, port, owner, vendor, env, criticality, expires, last_change) VALUES ('svc-etl', '数据抽取任务', 'service', '10.20.1.11', 'srv-app-01', 9000, '信息中心', 'XX 软件', '生产', '高', NULL, NULL);
INSERT INTO assets (id, name, type, ip, host, port, owner, vendor, env, criticality, expires, last_change) VALUES ('db-stat', '统计业务数据库', 'database', '10.20.1.21', 'srv-db-01', 5432, '信息中心', NULL, '生产', '高', NULL, NULL);
INSERT INTO assets (id, name, type, ip, host, port, owner, vendor, env, criticality, expires, last_change) VALUES ('cert-portal', '统计门户 TLS 证书', 'certificate', NULL, 'srv-web-01', NULL, '信息中心', NULL, '生产', '高', '2026-11-23 00:00:00'::timestamptz, NULL);
INSERT INTO assets (id, name, type, ip, host, port, owner, vendor, env, criticality, expires, last_change) VALUES ('cert-api', '数据交换 API 证书', 'certificate', NULL, 'srv-app-01', NULL, '信息中心', NULL, '生产', '中', '2027-03-01 00:00:00'::timestamptz, NULL);
INSERT INTO assets (id, name, type, ip, host, port, owner, vendor, env, criticality, expires, last_change) VALUES ('license-report', '报表软件授权', 'license', NULL, NULL, NULL, '信息中心', NULL, '生产', '中', '2026-12-31 00:00:00'::timestamptz, NULL);

-- alerts <- alerts.csv
TRUNCATE alerts;
INSERT INTO alerts (id, time, host, service, severity, title, message) VALUES ('a-001', '2026-11-16 21:40:12+08'::timestamptz, 'srv-db-01', 'db-stat', 'critical', '磁盘使用率 92%', '/data 使用率 92%，剩余 38GB；已连续 2 小时超过 90%');
INSERT INTO alerts (id, time, host, service, severity, title, message) VALUES ('a-002', '2026-11-16 21:42:03+08'::timestamptz, 'srv-app-01', 'svc-report', 'critical', '健康检查 502', 'http://10.20.1.11:8080/health 连续 5 次返回 502');
INSERT INTO alerts (id, time, host, service, severity, title, message) VALUES ('a-003', '2026-11-16 21:43:30+08'::timestamptz, 'srv-app-01', 'svc-report', 'warning', '健康检查 502', '同一服务重复告警：502 已持续 90 秒');
INSERT INTO alerts (id, time, host, service, severity, title, message) VALUES ('a-004', '2026-11-16 21:45:00+08'::timestamptz, 'srv-app-01', 'svc-etl', 'warning', '抽取任务耗时超过阈值', '日终抽取任务 21:00 启动，当前已运行 45 分钟（阈值 30 分钟）');
INSERT INTO alerts (id, time, host, service, severity, title, message) VALUES ('a-005', '2026-11-16 21:47:20+08'::timestamptz, 'srv-web-01', 'svc-portal', 'warning', '证书将在 7 天内到期', '统计门户 TLS 证书 expires=2026-11-23');
INSERT INTO alerts (id, time, host, service, severity, title, message) VALUES ('a-006', '2026-11-16 21:49:10+08'::timestamptz, 'srv-file-01', 'srv-file-01', 'info', '文件服务器 CPU 85%', '持续 10 分钟高于 80%，未影响服务');

-- backups <- backups.csv
TRUNCATE backups;
INSERT INTO backups (id, name, type, host, path, schedule, last_success, target, env, owner, criticality) VALUES ('backup-db', '统计业务库全量备份', 'backup', 'srv-db-01', '/backup/db/full', '每日 02:00', '2026-11-13 02:12:00+08'::timestamptz, 'srv-backup-01', '生产', '信息中心', '高');
INSERT INTO backups (id, name, type, host, path, schedule, last_success, target, env, owner, criticality) VALUES ('backup-file', '文件服务器增量备份', 'backup', 'srv-file-01', '/backup/file/incr', '每日 03:00', '2026-11-16 02:05:00+08'::timestamptz, 'srv-backup-01', '生产', '信息中心', '中');
INSERT INTO backups (id, name, type, host, path, schedule, last_success, target, env, owner, criticality) VALUES ('backup-app', '应用配置周备份', 'backup', 'srv-app-01', '/backup/app/config', '每周日 04:00', '2026-11-08 04:20:00+08'::timestamptz, 'srv-backup-01', '生产', '信息中心', '中');
INSERT INTO backups (id, name, type, host, path, schedule, last_success, target, env, owner, criticality) VALUES ('backup-oa', '办公系统数据库备份', 'backup', 'srv-oa-01', '/backup/oa', '每日 01:30', NULL, 'srv-backup-01', '生产', NULL, '中');

COMMIT;
