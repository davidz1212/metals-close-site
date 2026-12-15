# Metals Close · 项目归档与运维交接文档

- **归档日期**：2026-12-15
- **项目定位**：轻量级自托管金银公开数据采集、SQLite 归档、Web 可视化与飞书长图推送工具（FastAPI + SQLite + 零框架静态前端）。
- **本地工作区**：`D:\WorkBuddy\workfiles\metals-close-site`
- **NAS 部署镜像目录**：`D:\WorkBuddy\workfiles\metals-close-site\nas-deploy` → SMB 挂载 `V:\metals-close`（NAS 宿主机路径 `/vol1/1000/docker/metals-close`）
- **服务端口**：容器内 `8765` → NAS 宿主机 `8790`

---

## 1. 归档基线状态（已验证）

截至 2026-12-15 对 `V:\metals-close\data\` 的实测快照：

| 项目 | 当前实测值 |
|---|---|
| `reports` 表记录数 | 21 条（覆盖 `2026-11-13` 至 `2026-12-14`，无美盘交易日缺失） |
| `daily_summary` 表记录数 | 21 条 |
| `daily_metrics` 表记录数 | 1,184 条 |
| `series_points` 表记录数 | 2,627 条 |
| `subscribers` 表记录数 | 1 条 |
| 飞书定时推送配置（`feishu_settings.json`） | `enabled: true`、`times: ["ET:18:40"]`、`lang: "zh"`、`dedup: true` |
| 代码同步状态 | 根目录、`nas-deploy/`、`V:\metals-close\` 代码已一致（保留 NAS 侧 `data/` 与 `.env` 不覆盖） |

> **待确认项**：若尚未在 NAS 宿主机执行过最新一次镜像重建，请运行第 6 节的重建命令，确保运行中容器加载了最新的 `backend/db.py` 字段保护与 `--cme-only` 监听逻辑。

---

## 2. 系统架构与核心模块

```text
metals-close-site/
├── server.py                      # Uvicorn 入口（监听 PORT=8765）
├── backend/
│   ├── app.py                     # FastAPI 路由、后台定时采集/飞书推送调度、CME PDF 30s 监听
│   ├── config.py                  # 环境变量加载、美东 ET/北京 CST 时间换算、飞书 JSON 配置读写
│   ├── db.py                      # SQLite 初始化、日报写入与字段保护(_merge_preserve_real_fields)、结构化表同步
│   ├── auth.py / mailer.py / paddle.py  # 邮箱验证码登录与 Paddle 订阅模块
├── tools/
│   ├── build_daily_snapshot.py    # 公开源抓取与指标计算；支持 --cme-only 离线增量刷新
│   ├── render_poster.py           # 服务端 Pillow 竖版日报 PNG 渲染（支持中/英、日期口径脚注）
│   ├── push_feishu.py             # 飞书图片上传(im/v1/images) + Webhook/应用机器人推送
│   ├── ingest.py                  # 批量导入 data/seed/*.json 到 SQLite
│   └── seed_subscriber.py         # 订阅白名单管理
├── web/
│   ├── index.html                 # 主页面（含右上角「飞书推送」配置入口）
│   ├── app.js                     # 数据渲染、交互折线图（金银比默认 1Y）、飞书设置弹窗逻辑
│   ├── share.js                   # 浏览器端 Canvas 2x 长图导出
│   ├── i18n.js / styles.css       # 中英文文案与样式
└── nas-deploy/
    ├── Dockerfile                 # Python 3.13-slim + fonts-wqy-zenhei（中文字体）
    └── docker-compose.yml         # 端口 8790:8765，挂载 ./data:/app/data
```

---

## 3. 定时调度与美东夏/冬令时机制

调度器位于 `backend/app.py`，时间换算逻辑位于 `backend/config.py`（基于 `zoneinfo.ZoneInfo("America/New_York")` 与 `Asia/Shanghai` 自动判断美国 DST）：

| 任务 | 默认配置 | 美东夏令时 (EDT) 对应北京时间 | 美东冬令时 (EST) 对应北京时间 | 日志文件 |
|---|---|---|---|---|
| 每日自动采集 | `ET:18:30,17:30` | `06:30` + `17:30` | `07:30` + `17:30` | `data/auto_update.log` |
| 飞书长图推送 | `ET:18:40` | `06:40` | `07:40` | `data/feishu_push.log` |
| CME PDF 监听 | 每 30 秒轮询 `data/cme/*.pdf` | 文件新增/修改即触发 | 文件新增/修改即触发 | `data/auto_update.log` |

- `GET /api/health` 会实时返回当前美东是否夏令时（`us_dst` / `us_tz`）以及换算后的北京时间表。

---

## 4. SQLite 数据库结构与查询 API

数据库路径：`data/site.db`（WAL 模式）。共 8 张表：

1. **核心业务与结构化数据表**
   - `reports`：按 `report_date` 主键存储完整日报 JSON 与元数据。
   - `daily_summary`：每日一行宽表（金银收盘价/涨跌幅、金银比、GDX/SIL、上海/印度本地价与溢价、COMEX/SHFE/SGE/LBMA 库存、CFTC OI、交割手数等）。
   - `daily_metrics`：长表（`(report_date, metric_key)` 维度，含数值、涨跌幅、数据状态 `real`/`real-derived`/`unavailable` 与 `as_of`）。
   - `series_points`：历史时序点（如金银比、LBMA 月度库存、CFTC 周度持仓）。
2. **账户与系统表**：`subscribers`、`auth_codes`、`webhook_events`、`events`。

**只读数据调用接口**（供后续脚本或内网系统直接拉取）：
- `GET /api/reports/dates`：全部已入库报告日期列表
- `GET /api/reports/{report_date}`：单日完整日报 JSON
- `GET /api/data/summary`：结构化每日宽表查询
- `GET /api/data/metrics`：按指标键名/日期范围查询长表
- `GET /api/data/series/{series_name}`：历史时序曲线查询
- `GET /api/health`：健康检查、表行数统计、调度与飞书配置状态

**写入保护机制**：
- `backend/db.py` 的 `_merge_preserve_real_fields()` 会在 `upsert_report()` 时比对新旧记录：若库内已有 `real` / `real-derived` 字段而新数据为 `unavailable`，自动保留旧值，防止历史重跑时因上游滚动历史窗口过期（如 IBJA 官网仅保留近约 4 个交易日）导致数据丢失。

---

## 5. 飞书推送与 CME 报表日常操作

### 5.1 飞书推送配置
- 优先读取 `data/feishu_settings.json`（网页右上角「飞书推送」弹窗修改并保存后即时生效，无需重启容器），未配置项回退到 `.env`。
- 推送流程：`tools/render_poster.py` 渲染 PNG → 飞书自建应用凭证调用 `im/v1/images` 换取 `image_key` → 通过群 Webhook 或应用机器人发送图片消息。
- 接口：`GET /api/settings/feishu`、`PUT /api/settings/feishu`、`POST /api/settings/feishu/test`。

### 5.2 CME 交割通知 PDF 更新
- 从 CME 官网下载 `MetalsIssuesAndStopsMTDReport.pdf`，直接**覆盖**放入 `V:\metals-close\data\cme\`（对应容器内 `/app/data/cme/`）。
- 后台监听检测到文件 `mtime/size` 变化后，30 秒内自动以 `--cme-only` 模式刷新对应日期的 `comex.notices_total`、`comex.latest_report` 与 `quality.stress_score`（耗时 <1 秒，不发外网请求，不影响其他行情字段）。
- 解析器已使用 `re.finditer` 合并跨页拆分的 `COMEX 5000 SILVER FUTURES` 区块（兼容 `DLV635-T` 跨页表头重复格式）。

---

## 6. NAS 常用运维命令（fnOS）

在 NAS 宿主机进入部署目录 `/vol1/1000/docker/metals-close` 执行：

```bash
# 1. 重建并重启容器（代码更新后生效）
docker compose up -d --build --force-recreate

# 2. 健康检查（查看记录数、定时槽、飞书开关状态）
curl -s http://127.0.0.1:8790/api/health

# 3. 查看容器运行日志与后台任务日志
docker logs --tail 50 metals-close
tail -n 50 data/auto_update.log
tail -n 50 data/feishu_push.log

# 4. 手动全量补采指定日期
docker compose exec -T metals-close python tools/build_daily_snapshot.py --date 2026-12-14 --ingest

# 5. 仅离线刷新 CME 交割数据（秒级）
docker compose exec -T metals-close python tools/build_daily_snapshot.py --date 2026-12-14 --cme-only --ingest

# 6. 手动触发一次飞书推送（测试）
docker compose exec -T metals-close python tools/push_feishu.py --date latest
```

---

## 7. 已知局限与遗留数据说明

1. **历史库内已知缺口（不影响日常新数据）**：
   - `2026-11-16`：无 11 月 CME PDF，当日交割通知为 `unavailable`。
   - `2026-11-16`、`11-27`、`11-30`、`12-01`、`12-02`：印度 IBJA 本地价为 `NULL`（上游官网仅保留最近约 4 个交易日）。
   - `series_points` 中 `lbma_vault` 当前最新月份为 `2026-10`（共 36 个月），`2026-11` 尚未拉取到（待上游发布或后续排查解析逻辑）。
2. **采集耗时特征**：单日全量采集耗时主要取决于外部 HTTP 接口串行响应（Yahoo Finance / SGE / SHFE / IBJA / MetalCharts / CFTC），约数十秒；仅更新 CME PDF 时走 `--cme-only` 可在 1 秒内完成。
3. **Git 换行符提示**：仓库 `.gitattributes` 当前为 `* text=auto`，Windows 下若编辑器提示 LF 转 CRLF 警告，属于跨平台正常提示；若后续需强制仓库统一 LF，可改为 `* text=auto eol=lf`（Linux Docker 容器运行脚本如 `tools/entrypoint.sh` 需保持 LF）。
4. **代码同步约定**：本地修改代码后需同步至 `nas-deploy/` 及 `V:\metals-close\`，同步时**严禁覆盖** `V:\metals-close\data\` 与 `V:\metals-close\.env`。
