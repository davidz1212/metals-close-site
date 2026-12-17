"""对外贵金属日报站点：FastAPI 入口。"""
from __future__ import annotations

import csv
import datetime as dt
import io
import logging
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth, config, db, mailer, paddle

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("metals-close")

app = FastAPI(title="Metals Close", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(config.WEB_DIR)), name="static")

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class CodeRequest(BaseModel):
    email: str = Field(max_length=254)
    lang: str = Field(default="zh", pattern="^(zh|en)$")


class VerifyRequest(BaseModel):
    email: str = Field(max_length=254)
    code: str = Field(min_length=4, max_length=10)


class SubscribeRequest(BaseModel):
    email: str = Field(max_length=254)
    lang: str = Field(default="zh", pattern="^(zh|en)$")
    plan: str = Field(default="yearly")


class FeishuSettingsRequest(BaseModel):
    enabled: bool | None = None
    times: str | None = Field(default=None, max_length=120)
    lang: str | None = Field(default=None, pattern="^(zh|en)$")
    dedup: bool | None = None
    app_id: str | None = Field(default=None, max_length=128)
    app_secret: str | None = Field(default=None, max_length=256)
    clear_app_secret: bool = False
    webhook_url: str | None = Field(default=None, max_length=512)
    clear_webhook_url: bool = False
    webhook_secret: str | None = Field(default=None, max_length=256)
    clear_webhook_secret: bool = False
    receive_id: str | None = Field(default=None, max_length=128)
    receive_id_type: str | None = Field(default=None, pattern="^(chat_id|open_id|user_id)$")


_TZ8 = dt.timezone(dt.timedelta(hours=8))
_AUTO_THREAD_STARTED = False


def _run_auto_update(slot_label: str, target_date: str = "auto", cme_only: bool = False) -> None:
    cmd = [sys.executable, str(config.BASE_DIR / "tools" / "build_daily_snapshot.py"), "--date", target_date]
    if cme_only:
        cmd.append("--cme-only")
    else:
        cmd.append("--ingest")
    log_path = config.DATA_DIR / "auto_update.log"
    max_attempts = 1 if cme_only else 3
    retry_delay = 90
    for attempt in range(1, max_attempts + 1):
        ts = dt.datetime.now(_TZ8).isoformat(timespec="seconds")
        attempt_tag = f" attempt={attempt}/{max_attempts}" if max_attempts > 1 and attempt > 1 else ""
        log.info("auto_update[%s date=%s%s] starting ...", slot_label, target_date, attempt_tag)
        try:
            proc = subprocess.run(cmd, cwd=str(config.BASE_DIR), capture_output=True, text=True, timeout=180)
            entry = (
                f"\n=== {ts} [{slot_label} date={target_date}{attempt_tag}] exit={proc.returncode} ===\n"
                f"{proc.stdout}{proc.stderr}"
            )
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(entry)
            if proc.returncode == 0:
                log.info("auto_update[%s date=%s] finished OK", slot_label, target_date)
                return
            log.warning("auto_update[%s date=%s%s] exited with code %s", slot_label, target_date, attempt_tag, proc.returncode)
        except Exception as exc:
            log.error("auto_update[%s date=%s%s] failed: %s", slot_label, target_date, attempt_tag, exc)
            try:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("a", encoding="utf-8") as fh:
                    fh.write(f"\n=== {ts} [{slot_label} date={target_date}{attempt_tag}] exception ===\n{exc}\n")
            except Exception:
                pass
        if attempt < max_attempts:
            time.sleep(retry_delay)


def _cme_pdf_signature() -> tuple:
    cme_dir = config.DATA_DIR / "cme"
    if not cme_dir.is_dir():
        return ()
    return tuple(sorted((p.name, int(p.stat().st_mtime), p.stat().st_size) for p in cme_dir.glob("*.pdf")))


def _cme_pdf_target_dates() -> list[str]:
    """提取 data/cme/*.pdf 中 COMEX 5000 SILVER 涉及的日期，与库中已有日期求交集，并包含库中最新日。"""
    existing = set(db.list_report_dates())
    targets: set[str] = set()
    latest = db.default_report_date()
    if latest:
        targets.add(latest)
    cme_dir = config.DATA_DIR / "cme"
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        PdfReader = None
    if PdfReader and cme_dir.is_dir():
        for pdf_path in sorted(cme_dir.glob("*.pdf")):
            try:
                txt = "\n".join((pg.extract_text() or "") for pg in PdfReader(str(pdf_path)).pages)
            except Exception:
                continue
            sec_matches = list(
                re.finditer(
                    r"COMEX\s+5000\s+SILVER\s+FUTURES(.*?)(?=EXCHANGE:|CONTRACT:|MICRO\s+SILVER|\Z)",
                    txt,
                    re.I | re.S,
                )
            )
            if not sec_matches:
                continue
            sec_txt = "\n".join(m.group(1) for m in sec_matches)
            for m_str in re.findall(r"(\d{2}/\d{2}/\d{4})", sec_txt):
                mm, dd, yyyy = m_str.split("/")
                iso = f"{yyyy}-{mm}-{dd}"
                if iso in existing:
                    targets.add(iso)
    return sorted(targets) or ["auto"]


def _run_feishu_push(slot_label: str, target_date: str = "auto", force: bool = False) -> None:
    cmd = [sys.executable, str(config.BASE_DIR / "tools" / "push_feishu.py"), "--date", target_date]
    if force:
        cmd.append("--force")
    log_path = config.DATA_DIR / "feishu_push.log"
    ts = dt.datetime.now(_TZ8).isoformat(timespec="seconds")
    log.info("feishu_push[%s date=%s] starting ...", slot_label, target_date)
    try:
        proc = subprocess.run(cmd, cwd=str(config.BASE_DIR), capture_output=True, text=True, timeout=120)
        entry = f"\n=== {ts} [{slot_label} date={target_date}] exit={proc.returncode} ===\n{proc.stdout}{proc.stderr}"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(entry)
        if proc.returncode == 0:
            log.info("feishu_push[%s date=%s] finished OK", slot_label, target_date)
        else:
            log.warning("feishu_push[%s date=%s] exited with code %s", slot_label, target_date, proc.returncode)
    except Exception as exc:
        log.error("feishu_push[%s date=%s] failed: %s", slot_label, target_date, exc)


def _auto_update_loop() -> None:
    done_slots: set[str] = set()
    done_push_slots: set[str] = set()
    last_cme_sig = _cme_pdf_signature()
    while True:
        try:
            now_utc = dt.datetime.now(dt.timezone.utc)
            if config.AUTO_UPDATE:
                for slot_id in config.match_schedule_slots(config.AUTO_UPDATE_TIMES, now_utc):
                    if slot_id not in done_slots:
                        done_slots.add(slot_id)
                        if len(done_slots) > 40:
                            done_slots = set(sorted(done_slots)[-20:])
                        _run_auto_update(slot_id, "auto")
            feishu = config.get_feishu_settings()
            if feishu["enabled"]:
                for slot_id in config.match_schedule_slots(feishu["times"], now_utc):
                    if slot_id not in done_push_slots:
                        done_push_slots.add(slot_id)
                        if len(done_push_slots) > 40:
                            done_push_slots = set(sorted(done_push_slots)[-20:])
                        _run_feishu_push(slot_id, "auto")
            if config.AUTO_UPDATE:
                cur_cme_sig = _cme_pdf_signature()
                if cur_cme_sig and cur_cme_sig != last_cme_sig:
                    last_cme_sig = cur_cme_sig
                    for d in _cme_pdf_target_dates():
                        _run_auto_update("cme-pdf-drop", d, cme_only=True)
        except Exception as exc:
            log.error("auto_update_loop error: %s", exc)
        time.sleep(30)


@app.on_event("startup")
def startup() -> None:
    global _AUTO_THREAD_STARTED
    db.init_db()
    if config.PUBLIC_ACCESS:
        log.info("PUBLIC_ACCESS=on: reports are open without login/subscription (LAN test mode).")
    elif not config.resend_configured() and not config.DEV_MODE:
        log.warning("Resend is not configured and DEV_MODE is off: sign-in emails will be disabled.")
    if config.DEV_MODE and not config.PUBLIC_ACCESS:
        log.warning("DEV_MODE=on: verification codes are returned in API responses. NEVER use in production.")
    if not _AUTO_THREAD_STARTED:
        _AUTO_THREAD_STARTED = True
        threading.Thread(target=_auto_update_loop, name="auto-update", daemon=True).start()
        if config.AUTO_UPDATE:
            au = config.describe_schedule_slots(config.AUTO_UPDATE_TIMES)
            log.info(
                "AUTO_UPDATE=on: slots=%s (US %s -> Beijing %s)",
                ",".join(config.AUTO_UPDATE_TIMES),
                au["us_tz"],
                ",".join(x["beijing_time"] for x in au["slots"]),
            )
        feishu = config.get_feishu_settings()
        if feishu["enabled"]:
            fs = config.describe_schedule_slots(feishu["times"])
            log.info(
                "FEISHU_PUSH=on: slots=%s (US %s -> Beijing %s, configured=%s)",
                ",".join(feishu["times"]),
                fs["us_tz"],
                ",".join(x["beijing_time"] for x in fs["slots"]),
                config.feishu_configured(),
            )
    log.info("DB=%s reports=%s", config.DB_PATH, db.counts()["reports"])


@app.get("/")
def index() -> FileResponse:
    return FileResponse(str(config.WEB_DIR / "index.html"))


@app.get("/api/health")
def health() -> dict:
    feishu = config.get_feishu_settings()
    return {
        "ok": True,
        "counts": db.counts(),
        "resend_configured": config.resend_configured(),
        "paddle_configured": config.paddle_configured(),
        "dev_mode": config.DEV_MODE,
        "public_access": config.PUBLIC_ACCESS,
        "auto_update": config.AUTO_UPDATE,
        "auto_update_times": config.AUTO_UPDATE_TIMES,
        "auto_update_schedule": config.describe_schedule_slots(config.AUTO_UPDATE_TIMES),
        "feishu_push_enabled": feishu["enabled"],
        "feishu_configured": config.feishu_configured(),
        "feishu_push_times": feishu["times"],
        "feishu_push_schedule": config.describe_schedule_slots(feishu["times"]),
    }


@app.get("/api/public/status")
def public_status() -> dict:
    """登录前可访问：仅暴露默认日期、开放模式和价格，不泄露任何报告数据。"""
    return {
        "default_date": db.default_report_date(),
        "dates_count": len(db.list_report_dates()),
        "plan": paddle.plan_info("zh"),
        "plan_en": paddle.plan_info("en"),
        "paddle_configured": config.paddle_configured(),
        "resend_configured": config.resend_configured(),
        "dev_mode": config.DEV_MODE,
        "public_access": config.PUBLIC_ACCESS,
        "auto_update": config.AUTO_UPDATE,
    }


@app.get("/api/reports/dates")
def report_dates(email: str = Depends(auth.current_email)) -> dict:
    return {"dates": db.list_report_dates(), "default": db.default_report_date()}


@app.get("/api/reports/{report_date}")
def report(report_date: str, email: str = Depends(auth.current_email)) -> dict:
    if not DATE_RE.match(report_date):
        raise HTTPException(status_code=400, detail="invalid_date")
    data = db.get_report(report_date)
    if not data:
        raise HTTPException(status_code=404, detail="report_not_found")
    return data


@app.post("/api/auth/code")
def request_code(body: CodeRequest, request: Request) -> dict:
    email = auth.normalize_email(body.email)
    if not db.is_subscriber_active(email):
        raise HTTPException(status_code=403, detail="no_active_subscription")
    last = db.last_code_request(email)
    if last is not None and int(time.time()) - last < config.CODE_COOLDOWN_SECONDS:
        raise HTTPException(status_code=429, detail="too_many_requests")

    code = auth.new_code()
    db.create_code(email, auth.code_digest(email, code), config.CODE_TTL_SECONDS, request.client.host if request.client else None)
    sent = False
    if config.resend_configured():
        try:
            sent = mailer.send_login_code(email, code, body.lang)
        except RuntimeError as exc:
            log.error("send code failed: %s", exc)
            raise HTTPException(status_code=502, detail="mail_send_failed") from exc

    db.log_event(email, "code_requested", "sent" if sent else "dev_mode" if config.DEV_MODE else "not_sent")
    result = {
        "ok": True,
        "expires_in": config.CODE_TTL_SECONDS,
        "sent": sent,
        "dev_mode": config.DEV_MODE,
    }
    if config.DEV_MODE and not config.resend_configured():
        result["dev_code"] = code
    return result


@app.post("/api/auth/verify")
def verify_code(body: VerifyRequest) -> JSONResponse:
    email = auth.normalize_email(body.email)
    result = db.verify_code(email, auth.code_digest(email, body.code.strip()))
    if result != "ok":
        raise HTTPException(status_code=400, detail=f"code_{result}")
    token = auth.make_session(email)
    db.log_event(email, "login_success")
    response = JSONResponse({"ok": True, "email": email})
    auth.set_session_cookie(response, token)
    return response


@app.post("/api/auth/logout")
def logout() -> JSONResponse:
    response = JSONResponse({"ok": True})
    auth.clear_session_cookie(response)
    return response


@app.get("/api/me")
def me(email: str = Depends(auth.current_email)) -> dict:
    if config.PUBLIC_ACCESS:
        return {
            "email": email,
            "subscribed": True,
            "public_access": True,
            "status": "public",
            "expires_at": None,
        }
    sub = db.subscriber_info(email)
    return {
        "email": email,
        "subscribed": db.is_subscriber_active(email),
        "public_access": False,
        "status": sub["status"] if sub else None,
        "expires_at": sub["expires_at"] if sub else None,
    }


@app.post("/api/subscribe/checkout")
def subscribe(body: SubscribeRequest) -> dict:
    email = auth.normalize_email(body.email)
    result = paddle.create_subscription_checkout(email, body.lang, body.plan)
    db.log_event(email, "checkout_attempt", "configured" if result.get("configured") else "not_configured")
    return result


@app.post("/api/webhooks/paddle")
async def paddle_webhook(request: Request) -> dict:
    return await paddle.handle_webhook(request)


@app.get("/api/settings/feishu")
def get_feishu_settings_api(email: str = Depends(auth.current_email)) -> dict:
    return config.public_feishu_settings()


@app.put("/api/settings/feishu")
def save_feishu_settings_api(body: FeishuSettingsRequest, email: str = Depends(auth.current_email)) -> dict:
    try:
        config.save_feishu_settings(body.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.log_event(email, "feishu_settings_saved")
    return {"ok": True, "settings": config.public_feishu_settings()}


@app.post("/api/settings/feishu/test")
def test_feishu_push_api(email: str = Depends(auth.current_email)) -> dict:
    cmd = [sys.executable, str(config.BASE_DIR / "tools" / "push_feishu.py"), "--date", "auto", "--force"]
    try:
        proc = subprocess.run(cmd, cwd=str(config.BASE_DIR), capture_output=True, text=True, timeout=60)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"test_push_failed: {exc}") from exc
    out = (proc.stdout or proc.stderr or "").strip()
    db.log_event(email, "feishu_test_push", f"exit={proc.returncode}")
    if proc.returncode != 0:
        return {"ok": False, "detail": out or f"exit={proc.returncode}"}
    return {"ok": True, "detail": out or "OK"}


@app.get("/api/data/summary")
def data_summary(
    start: str | None = None,
    end: str | None = None,
    limit: int = 500,
    format: str = "json",
    email: str = Depends(auth.current_email),
):
    rows = db.query_daily_summary(start=start, end=end, limit=limit)
    if format.lower() == "csv":
        buf = io.StringIO()
        if rows:
            writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        return Response(
            content="\ufeff" + buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="metals-close-summary.csv"'},
        )
    return {"count": len(rows), "rows": rows}


@app.get("/api/data/metrics")
def data_metrics(
    key: str | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int = 1000,
    email: str = Depends(auth.current_email),
) -> dict:
    rows = db.query_metrics(metric_key=key, start=start, end=end, limit=limit)
    return {"key": key, "count": len(rows), "rows": rows}


@app.get("/api/data/series/{series_name}")
def data_series(
    series_name: str,
    start: str | None = None,
    end: str | None = None,
    limit: int = 5000,
    email: str = Depends(auth.current_email),
) -> dict:
    if series_name not in {"ratio_history", "lbma_vault", "cftc_oi"}:
        raise HTTPException(status_code=400, detail="invalid_series")
    rows = db.query_series(series_name, start=start, end=end, limit=limit)
    return {"series": series_name, "count": len(rows), "points": rows}
