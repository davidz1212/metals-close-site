"""将贵金属收盘日报以高清长图（PNG）推送到飞书。

飞书发送图片消息要求：
  1. 必须配置企业自建应用的 FEISHU_APP_ID + FEISHU_APP_SECRET（用于调用 im/v1/images 上传图片换取 image_key，需开通 im:resource 权限）；
  2. 接收端二选一（或同时配置）：
     - 群自定义机器人 Webhook：配置 FEISHU_WEBHOOK_URL（如开启签名校验，同时配置 FEISHU_WEBHOOK_SECRET）；
     - 自建应用机器人直发群/个人：配置 FEISHU_RECEIVE_ID 与 FEISHU_RECEIVE_ID_TYPE（chat_id / open_id / user_id，需开通 im:message:send_as_bot 权限并将机器人拉入群）。

用法：
  # 推送最新交易日日报到飞书（自动去重：同一报告日只推一次）
  python tools/push_feishu.py --date auto

  # 强制重推指定日期
  python tools/push_feishu.py --date 2026-11-20 --force

  # 仅本地生成预览图，不调用飞书接口
  python tools/push_feishu.py --date auto --dry-run --out preview.png
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import hmac
import json
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import config, db  # noqa: E402
from tools.render_poster import render_poster_png  # noqa: E402

FEISHU_API_BASE = "https://open.feishu.cn/open-apis"
STATE_FILE = config.DATA_DIR / ".feishu_last_pushed.json"
TZ8 = dt.timezone(dt.timedelta(hours=8))


def _load_state() -> dict:
    if not STATE_FILE.is_file():
        return {}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(report_date: str, lang: str, image_key: str, channels: list[str]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "report_date": report_date,
        "lang": lang,
        "image_key": image_key,
        "channels": channels,
        "pushed_at": dt.datetime.now(TZ8).isoformat(timespec="seconds"),
    }
    STATE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _get_tenant_access_token(client: httpx.Client, app_id: str, app_secret: str) -> str:
    resp = client.post(
        f"{FEISHU_API_BASE}/auth/v3/tenant_access_token/internal",
        json={"app_id": app_id, "app_secret": app_secret},
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != 0 or not data.get("tenant_access_token"):
        raise RuntimeError(f"获取 tenant_access_token 失败: code={data.get('code')} msg={data.get('msg')}")
    return str(data["tenant_access_token"])


def _upload_image(client: httpx.Client, token: str, png_bytes: bytes, filename: str) -> str:
    resp = client.post(
        f"{FEISHU_API_BASE}/im/v1/images",
        headers={"Authorization": f"Bearer {token}"},
        data={"image_type": "message"},
        files={"image": (filename, png_bytes, "image/png")},
        timeout=40,
    )
    resp.raise_for_status()
    data = resp.json()
    image_key = (data.get("data") or {}).get("image_key")
    if data.get("code") != 0 or not image_key:
        raise RuntimeError(f"上传图片到飞书失败: code={data.get('code')} msg={data.get('msg')}")
    return str(image_key)


def _webhook_sign(timestamp: str, secret: str) -> str:
    string_to_sign = f"{timestamp}\n{secret}".encode("utf-8")
    digest = hmac.new(string_to_sign, b"", digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def _send_via_webhook(client: httpx.Client, webhook_url: str, image_key: str, secret: str = "") -> None:
    payload: dict = {
        "msg_type": "image",
        "content": {"image_key": image_key},
    }
    if secret:
        ts = str(int(time.time()))
        payload["timestamp"] = ts
        payload["sign"] = _webhook_sign(ts, secret)
    resp = client.post(webhook_url, json=payload, timeout=20)
    resp.raise_for_status()
    data = resp.json()
    code = data.get("code", data.get("StatusCode", 0))
    if code != 0:
        raise RuntimeError(f"飞书 Webhook 发送失败: {data}")


def _send_via_bot_api(
    client: httpx.Client,
    token: str,
    receive_id: str,
    receive_id_type: str,
    image_key: str,
) -> None:
    resp = client.post(
        f"{FEISHU_API_BASE}/im/v1/messages",
        params={"receive_id_type": receive_id_type},
        headers={"Authorization": f"Bearer {token}"},
        json={
            "receive_id": receive_id,
            "msg_type": "image",
            "content": json.dumps({"image_key": image_key}, ensure_ascii=False),
        },
        timeout=20,
    )
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != 0:
        raise RuntimeError(f"飞书应用消息发送失败: code={data.get('code')} msg={data.get('msg')}")


def push_report(
    report_date: str = "auto",
    lang: str | None = None,
    window: str = "1y",
    force: bool = False,
    dry_run: bool = False,
    out_path: str | None = None,
) -> int:
    db.init_db()
    target = db.default_report_date() if report_date.strip().lower() == "auto" else report_date.strip()
    if not target:
        print("ERROR: 数据库中暂无可用报告，无法推送", file=sys.stderr)
        return 1

    settings = config.get_feishu_settings()
    use_lang = (lang or settings["lang"] or "zh").strip().lower()
    if use_lang not in {"zh", "en"}:
        use_lang = "zh"

    if not dry_run and not force and settings["dedup"]:
        last = _load_state()
        if last.get("report_date") == target and last.get("lang") == use_lang:
            print(f"SKIP: {target} ({use_lang}) 已于 {last.get('pushed_at')} 推送过，跳过重复发送（如需重推请加 --force）")
            return 0

    data = db.get_report(target)
    if not data:
        print(f"ERROR: 找不到日期 {target} 的报告", file=sys.stderr)
        return 1

    png_bytes = render_poster_png(data, lang=use_lang, window=window)
    if out_path:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(png_bytes)
        print(f"SAVED: {p} ({len(png_bytes)} bytes)")

    if dry_run:
        print(f"DRY-RUN OK: rendered {target} ({use_lang}, {len(png_bytes)} bytes)")
        return 0

    app_id = settings["app_id"]
    app_secret = settings["app_secret"]
    webhook_url = settings["webhook_url"]
    webhook_secret = settings["webhook_secret"]
    receive_id = settings["receive_id"]
    receive_id_type = settings["receive_id_type"]

    if not app_id or not app_secret:
        print(
            "ERROR: 缺少 FEISHU_APP_ID 或 FEISHU_APP_SECRET（飞书发图片必须先通过自建应用上传图片获取 image_key）",
            file=sys.stderr,
        )
        return 2
    if not webhook_url and not receive_id:
        print(
            "ERROR: 缺少接收目标：请配置 FEISHU_WEBHOOK_URL 或 FEISHU_RECEIVE_ID",
            file=sys.stderr,
        )
        return 2

    channels: list[str] = []
    with httpx.Client() as client:
        token = _get_tenant_access_token(client, app_id, app_secret)
        image_key = _upload_image(client, token, png_bytes, f"metals-close-{target}.png")
        if webhook_url:
            _send_via_webhook(client, webhook_url, image_key, webhook_secret)
            channels.append("webhook")
        if receive_id:
            _send_via_bot_api(
                client,
                token,
                receive_id,
                receive_id_type,
                image_key,
            )
            channels.append(f"bot:{receive_id_type}")

    _save_state(target, use_lang, image_key, channels)
    print(f"OK: pushed {target} ({use_lang}) via {','.join(channels)} image_key={image_key}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="将贵金属收盘日报渲染为 PNG 长图并推送到飞书")
    ap.add_argument("--date", default="auto", help="报告日期 YYYY-MM-DD，或 auto 取最新交易日")
    ap.add_argument("--lang", default=None, choices=("zh", "en"), help="图片语言，默认读取 FEISHU_PUSH_LANG")
    ap.add_argument("--window", default="1y", choices=("1y", "3y", "5y", "10y"))
    ap.add_argument("--force", action="store_true", help="忽略同日去重，强制重新推送")
    ap.add_argument("--dry-run", action="store_true", help="仅渲染图片，不调用飞书接口")
    ap.add_argument("--out", default=None, help="可选：将生成的 PNG 同时保存到本地路径")
    args = ap.parse_args()
    try:
        return push_report(
            report_date=args.date,
            lang=args.lang,
            window=args.window,
            force=args.force,
            dry_run=args.dry_run,
            out_path=args.out,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
