"""SQLite 持久化层：报告快照、订阅邮箱、验证码、Webhook 事件。"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from . import config

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
    report_date TEXT PRIMARY KEY,
    weekday TEXT,
    mode TEXT,
    payload TEXT NOT NULL,
    heatmap TEXT,
    ratio_history TEXT,
    curves TEXT,
    verification TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reports_date ON reports(report_date DESC);

CREATE TABLE IF NOT EXISTS subscribers (
    email TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'active',
    expires_at TEXT,
    paddle_subscription_id TEXT,
    source TEXT,
    note TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL,
    code_hash TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    consumed INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    ip TEXT
);
CREATE INDEX IF NOT EXISTS idx_codes_email ON auth_codes(email, created_at DESC);

CREATE TABLE IF NOT EXISTS webhook_events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT,
    event_type TEXT NOT NULL,
    detail TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_metrics (
    report_date TEXT NOT NULL,
    metric_key TEXT NOT NULL,
    value REAL,
    display TEXT,
    unit TEXT,
    as_of TEXT,
    source TEXT,
    quality TEXT,
    mode TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (report_date, metric_key)
);
CREATE INDEX IF NOT EXISTS idx_metrics_key_date ON daily_metrics(metric_key, report_date DESC);

CREATE TABLE IF NOT EXISTS daily_summary (
    report_date TEXT PRIMARY KEY,
    weekday TEXT,
    mode TEXT,
    gold_close REAL,
    gold_day_pct REAL,
    silver_close REAL,
    silver_day_pct REAL,
    gold_silver_ratio REAL,
    ratio_pr_10y REAL,
    shanghai_gold_usd REAL,
    shanghai_gold_premium_pct REAL,
    shanghai_silver_usd REAL,
    shanghai_silver_premium_pct REAL,
    india_gold_usd REAL,
    india_gold_premium_pct REAL,
    india_silver_usd REAL,
    india_silver_premium_pct REAL,
    comex_registered_moz REAL,
    comex_eligible_moz REAL,
    shfe_silver_moz REAL,
    sge_silver_moz REAL,
    lbma_silver_moz REAL,
    cftc_oi_moz REAL,
    oi_to_registered REAL,
    comex_notices_mtd_moz REAL,
    comex_notices_daily_moz REAL,
    gdx_close REAL,
    gdx_day_pct REAL,
    sil_close REAL,
    sil_day_pct REAL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_summary_date ON daily_summary(report_date DESC);

CREATE TABLE IF NOT EXISTS series_points (
    series_name TEXT NOT NULL,
    point_date TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (series_name, point_date)
);
CREATE INDEX IF NOT EXISTS idx_series_name_date ON series_points(series_name, point_date DESC);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(config.DB_PATH), timeout=15, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def connection() -> Iterator[sqlite3.Connection]:
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with connection() as conn:
        conn.executescript(SCHEMA)
        _backfill_structured_in_conn(conn)


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", "").replace("$", "").replace("%", "").replace("x", "").replace("×", "")
    if not s or s in {"-", "–", "—", "暂缺"}:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _field_num(fields: dict[str, Any], key: str) -> float | None:
    f = fields.get(key)
    if not isinstance(f, dict):
        return None
    v = _to_float(f.get("value"))
    if v is not None:
        return v
    return _to_float(f.get("display"))


def _sync_structured_in_conn(
    conn: sqlite3.Connection,
    report_date: str,
    payload: dict,
    *,
    heatmap: dict | None = None,
    ratio_history: dict | None = None,
    curves: dict | None = None,
    now: str,
) -> None:
    fields = payload.get("fields") or {}
    mode = payload.get("mode")
    weekday = payload.get("weekday")

    # 1. 展平写入 daily_metrics 长表
    metric_rows = []
    for key, f in fields.items():
        if not isinstance(f, dict):
            continue
        num_val = _to_float(f.get("value"))
        if num_val is None:
            num_val = _to_float(f.get("display"))
        metric_rows.append((
            report_date,
            str(key),
            num_val,
            None if f.get("display") is None else str(f.get("display")),
            None if f.get("unit") is None else str(f.get("unit")),
            None if f.get("as_of") is None else str(f.get("as_of")),
            None if f.get("source") is None else str(f.get("source")),
            None if f.get("quality") is None else str(f.get("quality")),
            mode,
            now,
        ))
    if metric_rows:
        conn.executemany(
            """INSERT INTO daily_metrics
               (report_date, metric_key, value, display, unit, as_of, source, quality, mode, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(report_date, metric_key) DO UPDATE SET
                 value=excluded.value, display=excluded.display, unit=excluded.unit,
                 as_of=excluded.as_of, source=excluded.source, quality=excluded.quality,
                 mode=excluded.mode, updated_at=excluded.updated_at""",
            metric_rows,
        )

    # 2. 写入 daily_summary 每日宽表
    pr_10y = None
    if isinstance(heatmap, dict):
        w10 = (heatmap.get("windows") or {}).get("10y") or {}
        pr_10y = _to_float(w10.get("percentile"))
    cftc_oi_moz = None
    if isinstance(curves, dict):
        d_stats = (curves.get("delivery") or {}).get("stats") or {}
        cftc_oi_moz = _to_float(d_stats.get("current"))

    conn.execute(
        """INSERT INTO daily_summary (
               report_date, weekday, mode,
               gold_close, gold_day_pct, silver_close, silver_day_pct,
               gold_silver_ratio, ratio_pr_10y,
               shanghai_gold_usd, shanghai_gold_premium_pct,
               shanghai_silver_usd, shanghai_silver_premium_pct,
               india_gold_usd, india_gold_premium_pct,
               india_silver_usd, india_silver_premium_pct,
               comex_registered_moz, comex_eligible_moz,
               shfe_silver_moz, sge_silver_moz, lbma_silver_moz,
               cftc_oi_moz, oi_to_registered,
               comex_notices_mtd_moz, comex_notices_daily_moz,
               gdx_close, gdx_day_pct, sil_close, sil_day_pct,
               updated_at
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(report_date) DO UPDATE SET
               weekday=excluded.weekday, mode=excluded.mode,
               gold_close=excluded.gold_close, gold_day_pct=excluded.gold_day_pct,
               silver_close=excluded.silver_close, silver_day_pct=excluded.silver_day_pct,
               gold_silver_ratio=excluded.gold_silver_ratio, ratio_pr_10y=excluded.ratio_pr_10y,
               shanghai_gold_usd=excluded.shanghai_gold_usd, shanghai_gold_premium_pct=excluded.shanghai_gold_premium_pct,
               shanghai_silver_usd=excluded.shanghai_silver_usd, shanghai_silver_premium_pct=excluded.shanghai_silver_premium_pct,
               india_gold_usd=excluded.india_gold_usd, india_gold_premium_pct=excluded.india_gold_premium_pct,
               india_silver_usd=excluded.india_silver_usd, india_silver_premium_pct=excluded.india_silver_premium_pct,
               comex_registered_moz=excluded.comex_registered_moz, comex_eligible_moz=excluded.comex_eligible_moz,
               shfe_silver_moz=excluded.shfe_silver_moz, sge_silver_moz=excluded.sge_silver_moz, lbma_silver_moz=excluded.lbma_silver_moz,
               cftc_oi_moz=excluded.cftc_oi_moz, oi_to_registered=excluded.oi_to_registered,
               comex_notices_mtd_moz=excluded.comex_notices_mtd_moz, comex_notices_daily_moz=excluded.comex_notices_daily_moz,
               gdx_close=excluded.gdx_close, gdx_day_pct=excluded.gdx_day_pct,
               sil_close=excluded.sil_close, sil_day_pct=excluded.sil_day_pct,
               updated_at=excluded.updated_at""",
        (
            report_date, weekday, mode,
            _field_num(fields, "gold.tvc_close"), _field_num(fields, "gold.day"),
            _field_num(fields, "silver.tvc_close"), _field_num(fields, "silver.day"),
            _field_num(fields, "ratio.value"), pr_10y,
            _field_num(fields, "bench.gold_shanghai"), _field_num(fields, "bench.gold_shanghai_premium"),
            _field_num(fields, "bench.silver_shanghai"), _field_num(fields, "bench.silver_shanghai_premium"),
            _field_num(fields, "bench.gold_india"), _field_num(fields, "bench.gold_india_premium"),
            _field_num(fields, "bench.silver_india"), _field_num(fields, "bench.silver_india_premium"),
            _field_num(fields, "vault.comex_registered"), _field_num(fields, "vault.comex_eligible"),
            _field_num(fields, "vault.shfe"), _field_num(fields, "vault.sge"), _field_num(fields, "vault.lbma"),
            cftc_oi_moz, _field_num(fields, "comex.oi_to_registered"),
            _field_num(fields, "comex.notices_total"), _field_num(fields, "comex.latest_report"),
            _field_num(fields, "miners.gdx"), _field_num(fields, "miners.gdx_day"),
            _field_num(fields, "miners.sil"), _field_num(fields, "miners.sil_day"),
            now,
        ),
    )

    # 3. 写入 series_points 历史曲线点位表
    pt_rows: list[tuple[str, str, float, str, str]] = []
    if isinstance(ratio_history, dict):
        for p in ratio_history.get("series") or []:
            d_s, v_s = p.get("date"), _to_float(p.get("ratio"))
            if d_s and v_s is not None:
                pt_rows.append(("ratio_history", str(d_s), v_s, "ratio", now))
    if isinstance(curves, dict):
        for cname, sname in (("vault", "lbma_vault"), ("delivery", "cftc_oi")):
            cv = curves.get(cname) or {}
            unit = str(cv.get("unit") or "Moz")
            for p in cv.get("points") or []:
                d_s, v_s = p.get("label"), _to_float(p.get("value"))
                if d_s and v_s is not None:
                    pt_rows.append((sname, str(d_s), v_s, unit, now))
    if pt_rows:
        conn.executemany(
            """INSERT INTO series_points (series_name, point_date, value, unit, updated_at)
               VALUES (?,?,?,?,?)
               ON CONFLICT(series_name, point_date) DO UPDATE SET
                 value=excluded.value, unit=excluded.unit, updated_at=excluded.updated_at""",
            pt_rows,
        )


def _backfill_structured_in_conn(conn: sqlite3.Connection) -> None:
    """将已有 reports 中尚未同步到 daily_summary 的历史报告自动展平入库。"""
    missing = conn.execute(
        """SELECT r.report_date, r.payload, r.heatmap, r.ratio_history, r.curves
           FROM reports r
           LEFT JOIN daily_summary s ON r.report_date = s.report_date
           WHERE s.report_date IS NULL
           ORDER BY r.report_date ASC"""
    ).fetchall()
    if not missing:
        return
    now = _now()
    for row in missing:
        try:
            payload = json.loads(row["payload"])
            heatmap = json.loads(row["heatmap"]) if row["heatmap"] else None
            ratio_history = json.loads(row["ratio_history"]) if row["ratio_history"] else None
            curves = json.loads(row["curves"]) if row["curves"] else None
            _sync_structured_in_conn(
                conn,
                row["report_date"],
                payload,
                heatmap=heatmap,
                ratio_history=ratio_history,
                curves=curves,
                now=now,
            )
        except Exception:
            continue


def _dumps(obj: Any) -> str | None:
    return None if obj is None else json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _merge_preserve_real_fields(old_payload: dict | None, new_payload: dict) -> dict:
    """防覆盖保护：更新已有 REAL 报告时，若新字段为 unavailable 而旧库已有真实值，保留旧值不覆盖。"""
    if not isinstance(old_payload, dict) or not isinstance(new_payload, dict):
        return new_payload
    if old_payload.get("mode") == "MOCK":
        return new_payload
    old_fields = old_payload.get("fields")
    new_fields = new_payload.get("fields")
    if not isinstance(old_fields, dict) or not isinstance(new_fields, dict):
        return new_payload
    real_qualities = {"real", "real-derived"}
    merged_fields = dict(new_fields)
    preserved: list[str] = []
    for k, old_v in old_fields.items():
        if not isinstance(old_v, dict) or old_v.get("quality") not in real_qualities:
            continue
        new_v = merged_fields.get(k)
        is_new_missing = (
            not isinstance(new_v, dict)
            or new_v.get("quality") == "unavailable"
            or (new_v.get("value") is None and str(new_v.get("display") or "").strip() in {"", "—", "–"})
        )
        if is_new_missing:
            merged_fields[k] = old_v
            preserved.append(k)
    if not preserved:
        return new_payload
    out = dict(new_payload)
    out["fields"] = merged_fields
    return out


def upsert_report(
    report_date: str,
    payload: dict,
    *,
    heatmap: dict | None = None,
    ratio_history: dict | None = None,
    curves: dict | None = None,
    verification: dict | None = None,
) -> bool:
    if not DATE_RE.match(report_date):
        raise ValueError("report_date must be YYYY-MM-DD")
    now = _now()
    with connection() as conn:
        existing = conn.execute(
            "SELECT created_at, payload, heatmap, ratio_history, curves, verification FROM reports WHERE report_date=?",
            (report_date,),
        ).fetchone()
        existed = bool(existing)
        created_at = existing["created_at"] if existed else now
        if existed and existing["payload"]:
            try:
                old_payload = json.loads(existing["payload"])
            except Exception:
                old_payload = None
            payload = _merge_preserve_real_fields(old_payload, payload)
            if heatmap is None and existing["heatmap"]:
                heatmap = json.loads(existing["heatmap"])
            if ratio_history is None and existing["ratio_history"]:
                ratio_history = json.loads(existing["ratio_history"])
            if curves is None and existing["curves"]:
                curves = json.loads(existing["curves"])
            if verification is None and existing["verification"]:
                verification = json.loads(existing["verification"])
        conn.execute(
            """INSERT INTO reports
               (report_date, weekday, mode, payload, heatmap, ratio_history, curves, verification, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(report_date) DO UPDATE SET
                 weekday=excluded.weekday, mode=excluded.mode, payload=excluded.payload,
                 heatmap=excluded.heatmap, ratio_history=excluded.ratio_history,
                 curves=excluded.curves, verification=excluded.verification,
                 updated_at=excluded.updated_at""",
            (
                report_date,
                payload.get("weekday"),
                payload.get("mode"),
                _dumps(payload),
                _dumps(heatmap),
                _dumps(ratio_history),
                _dumps(curves),
                _dumps(verification),
                created_at,
                now,
            ),
        )
        _sync_structured_in_conn(
            conn,
            report_date,
            payload,
            heatmap=heatmap,
            ratio_history=ratio_history,
            curves=curves,
            now=now,
        )
    return bool(existed)


def list_report_dates() -> list[str]:
    with connection() as conn:
        rows = conn.execute(
            "SELECT report_date FROM reports ORDER BY report_date DESC"
        ).fetchall()
    return [r["report_date"] for r in rows]


def get_report(report_date: str) -> dict | None:
    if not DATE_RE.match(report_date):
        return None
    with connection() as conn:
        row = conn.execute("SELECT * FROM reports WHERE report_date=?", (report_date,)).fetchone()
    if not row:
        return None
    return {
        "report_date": row["report_date"],
        "weekday": row["weekday"],
        "mode": row["mode"],
        "snapshot": json.loads(row["payload"]),
        "heatmap": json.loads(row["heatmap"]) if row["heatmap"] else None,
        "ratio_history": json.loads(row["ratio_history"]) if row["ratio_history"] else None,
        "curves": json.loads(row["curves"]) if row["curves"] else None,
        "verification": json.loads(row["verification"]) if row["verification"] else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def default_report_date(today: str | None = None) -> str | None:
    """默认展示"前一个收盘日"：不晚于今天的最新报告日。"""
    today = today or datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    dates = list_report_dates()
    if not dates:
        return None
    eligible = [d for d in dates if d <= today]
    return eligible[0] if eligible else dates[0]


def upsert_subscriber(
    email: str,
    *,
    status: str = "active",
    expires_at: str | None = None,
    paddle_subscription_id: str | None = None,
    source: str = "manual",
    note: str | None = None,
) -> None:
    email = email.strip().lower()
    now = _now()
    with connection() as conn:
        conn.execute(
            """INSERT INTO subscribers
               (email,status,expires_at,paddle_subscription_id,source,note,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(email) DO UPDATE SET
                 status=excluded.status,
                 expires_at=COALESCE(excluded.expires_at, subscribers.expires_at),
                 paddle_subscription_id=COALESCE(excluded.paddle_subscription_id, subscribers.paddle_subscription_id),
                 source=excluded.source, note=excluded.note, updated_at=excluded.updated_at""",
            (email, status, expires_at, paddle_subscription_id, source, note, now, now),
        )


def is_subscriber_active(email: str) -> bool:
    email = email.strip().lower()
    with connection() as conn:
        row = conn.execute(
            "SELECT status, expires_at FROM subscribers WHERE email=?", (email,)
        ).fetchone()
    if not row or row["status"] != "active":
        return False
    if row["expires_at"]:
        try:
            expiry = datetime.fromisoformat(row["expires_at"].replace("Z", "+00:00"))
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            return expiry > datetime.now(timezone.utc)
        except ValueError:
            return False
    return True


def subscriber_info(email: str) -> dict | None:
    email = email.strip().lower()
    with connection() as conn:
        row = conn.execute("SELECT * FROM subscribers WHERE email=?", (email,)).fetchone()
    return dict(row) if row else None


def last_code_request(email: str) -> int | None:
    with connection() as conn:
        row = conn.execute(
            "SELECT created_at FROM auth_codes WHERE email=? ORDER BY id DESC LIMIT 1",
            (email.strip().lower(),),
        ).fetchone()
    return int(row["created_at"]) if row else None


def create_code(email: str, code_hash: str, ttl: int, ip: str | None) -> int:
    email = email.strip().lower()
    now = int(time.time())
    with connection() as conn:
        cur = conn.execute(
            """INSERT INTO auth_codes (email,code_hash,expires_at,attempts,consumed,created_at,ip)
               VALUES (?,?,?,?,?,?,?)""",
            (email, code_hash, now + ttl, 0, 0, now, ip),
        )
        return int(cur.lastrowid)


def verify_code(email: str, code_hash: str) -> str:
    """返回 ok / expired / attempts / invalid / consumed。"""
    email = email.strip().lower()
    now = int(time.time())
    with connection() as conn:
        row = conn.execute(
            """SELECT * FROM auth_codes WHERE email=? AND consumed=0
               ORDER BY id DESC LIMIT 1""",
            (email,),
        ).fetchone()
        if not row:
            return "invalid"
        if row["expires_at"] < now:
            return "expired"
        if row["attempts"] >= config.CODE_MAX_ATTEMPTS:
            return "attempts"
        if row["code_hash"] != code_hash:
            conn.execute(
                "UPDATE auth_codes SET attempts=attempts+1 WHERE id=?", (row["id"],)
            )
            return "invalid"
        conn.execute("UPDATE auth_codes SET consumed=1 WHERE id=?", (row["id"],))
        return "ok"


def record_webhook_event(event_id: str, event_type: str, payload: str) -> bool:
    """返回 False 表示事件已处理过（幂等）。"""
    with connection() as conn:
        exists = conn.execute(
            "SELECT 1 FROM webhook_events WHERE event_id=?", (event_id,)
        ).fetchone()
        if exists:
            return False
        conn.execute(
            "INSERT INTO webhook_events (event_id,event_type,payload,created_at) VALUES (?,?,?,?)",
            (event_id, event_type, payload, _now()),
        )
        return True


def log_event(email: str | None, event_type: str, detail: str | None = None) -> None:
    with connection() as conn:
        conn.execute(
            "INSERT INTO events (email,event_type,detail,created_at) VALUES (?,?,?,?)",
            (email, event_type, detail, _now()),
        )


def query_daily_summary(start: str | None = None, end: str | None = None, limit: int = 500) -> list[dict]:
    clauses: list[str] = []
    params: list[Any] = []
    if start and DATE_RE.match(start):
        clauses.append("report_date >= ?")
        params.append(start)
    if end and DATE_RE.match(end):
        clauses.append("report_date <= ?")
        params.append(end)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"SELECT * FROM daily_summary {where} ORDER BY report_date DESC LIMIT ?"
    params.append(max(1, min(limit, 5000)))
    with connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def query_metrics(metric_key: str | None = None, start: str | None = None, end: str | None = None, limit: int = 1000) -> list[dict]:
    if not metric_key:
        with connection() as conn:
            rows = conn.execute(
                "SELECT metric_key, COUNT(*) AS cnt, MIN(report_date) AS first_date, MAX(report_date) AS last_date "
                "FROM daily_metrics GROUP BY metric_key ORDER BY metric_key ASC"
            ).fetchall()
        return [dict(r) for r in rows]
    clauses = ["metric_key = ?"]
    params: list[Any] = [metric_key]
    if start and DATE_RE.match(start):
        clauses.append("report_date >= ?")
        params.append(start)
    if end and DATE_RE.match(end):
        clauses.append("report_date <= ?")
        params.append(end)
    sql = f"SELECT * FROM daily_metrics WHERE {' AND '.join(clauses)} ORDER BY report_date DESC LIMIT ?"
    params.append(max(1, min(limit, 5000)))
    with connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def query_series(series_name: str, start: str | None = None, end: str | None = None, limit: int = 5000) -> list[dict]:
    clauses = ["series_name = ?"]
    params: list[Any] = [series_name]
    if start:
        clauses.append("point_date >= ?")
        params.append(start)
    if end:
        clauses.append("point_date <= ?")
        params.append(end)
    sql = f"SELECT point_date, value, unit FROM series_points WHERE {' AND '.join(clauses)} ORDER BY point_date ASC LIMIT ?"
    params.append(max(1, min(limit, 10000)))
    with connection() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def counts() -> dict[str, int]:
    with connection() as conn:
        return {
            "reports": int(conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0]),
            "daily_summary": int(conn.execute("SELECT COUNT(*) FROM daily_summary").fetchone()[0]),
            "daily_metrics": int(conn.execute("SELECT COUNT(*) FROM daily_metrics").fetchone()[0]),
            "series_points": int(conn.execute("SELECT COUNT(*) FROM series_points").fetchone()[0]),
            "subscribers": int(conn.execute("SELECT COUNT(*) FROM subscribers").fetchone()[0]),
        }
