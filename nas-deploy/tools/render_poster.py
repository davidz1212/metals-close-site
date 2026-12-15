"""服务端竖版日报高清长图生成器（纯 Pillow，复刻 web/share.js 的版式与配色）。

用法：
  python tools/render_poster.py --date auto --lang zh --out preview.png
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import math
import os
import re
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend import db  # noqa: E402

C = {
    "bg": "#0E0F11",
    "panel": "#16171A",
    "line": "#2A2B30",
    "lineSoft": "#232429",
    "gold": "#D4AF37",
    "goldDim": "#8A7330",
    "ink": "#E9E9EC",
    "sub": "#C9CAD0",
    "muted": "#8E9098",
    "faint": "#6E7076",
    "up": "#4ADE80",
    "down": "#F87171",
    "blue": "#7FB2D9",
    "white": "#FFFFFF",
}

I18N: dict[str, dict[str, str]] = {
    "zh": {
        "brand_sub": "金银数据采集 · 可视化图表",
        "title": "贵金属收盘日报",
        "card_caliber_real": "COMEX 连续",
        "gold": "黄金",
        "silver": "白银",
        "ratio": "金银比",
        "day": "当日",
        "week_spot": "1 周 · 现货",
        "week_real": "近 1 周",
        "month_tvc": "1 月 · TVC",
        "month_real": "近 1 月",
        "friday_range": "周五现货区间 · CCE",
        "session_range": "当日波动区间",
        "tvc_prior": "TVC 前收",
        "prior_close": "前收盘",
        "month_ago": "1 个月前",
        "quarter_ago": "1 个季度前",
        "half_year_ago": "半年前",
        "year_ago": "1 年前 · 现货",
        "year_ago_real": "1 年前",
        "heat_title": "金银比 · 历史百分位排名",
        "heat_1y": "近 1 年",
        "heat_3y": "近 3 年",
        "heat_5y": "近 5 年",
        "heat_10y": "近 10 年",
        "heat_pr": "百分位排名 PR",
        "heat_range": "最小值 {min} · Q1 {q1} · 中位数 {med} · Q3 {q3} · 最大值 {max}",
        "bench_title": "印度与上海贵金属基准价",
        "local_market": "本地市场",
        "usd_per_oz": "美元/盎司",
        "vs_tvc": "相对 TVC 收盘",
        "vs_comex": "相对 COMEX 收盘",
        "silver_india": "白银 / 印度",
        "silver_shanghai": "白银 / 上海",
        "gold_india": "黄金 / 印度",
        "gold_shanghai": "黄金 / 上海",
        "vault_title": "实物白银库存",
        "vault_col": "金库",
        "latest": "最新",
        "change": "变动",
        "d30": "30 日",
        "vault_comex_reg": "COMEX 注册",
        "vault_comex_eligible": "COMEX 合格",
        "vault_shfe": "上期所 · 上海",
        "vault_sge": "上金所 · 上海*",
        "vault_lbma": "LBMA · 伦敦",
        "comex_title": "COMEX 交割观察",
        "oi_to_reg": "持仓量 / 注册库存",
        "reg_to_oi": "注册库存 / 持仓量",
        "notices_total": "{m} 月交割通知累计",
        "latest_report": "最新交割报告",
        "curve_vault_title": "实物白银库存 · 变化曲线",
        "curve_delivery_title": "交割观察 · 持仓量变化曲线",
        "miners_title": "矿股 vs 金属",
        "gdx": "GDX / 金矿股",
        "sil": "SIL / 银矿股",
        "etf_ratio": "1 年 ETF / 金属价格比",
        "footer_sources": "数据来源",
        "footer_sources_text": "主价取 TradingView TVC 收盘；1 周现货基准来自 Ausecure；本地基准价来自 IBJA / 上金所；库存来自 CCE / 上期所 / LBMA；ETF 取美东 16:00。",
        "footer_sources_real": "Yahoo Finance（GC=F / SI=F / GDX / SIL / CNY=X / INR=X）；上海黄金交易所（SGE 每日行情与行情周报）；上海期货交易所（SHFE 白银仓单日报/周报）；印度金银珠宝协会（IBJA 官网 PM 基准价）；CFTC 分类持仓公开 API；LBMA 伦敦金库月度持仓数据；MetalCharts.org 免费周度 CSV（署名许可）。",
        "date_suffix": "统计截至美东收盘",
        "meta_line": "数据统计截至 {rdate} 美东收盘  |  报告更新于 {updated}（北京时间）",
        "meta_line_no_upd": "数据统计截至 {rdate} 美东收盘",
        "latest_report_asof": "最新交割日（{asof}）",
        "footer_update_note": "统计与更新说明：主行情（黄金、白银、金银比、矿股 ETF）统计截至 {rdate} 美东收盘；库存（COMEX / 上期所 / 上金所 / LBMA）、CFTC 持仓及 CME 交割通知因交易所发布频率不同（日/周/月），均取截至报告日已公开的最新一期数据。本报告于 {updated}（北京时间）更新。",
        "footer_update_note_no_upd": "统计与更新说明：主行情（黄金、白银、金银比、矿股 ETF）统计截至 {rdate} 美东收盘；库存（COMEX / 上期所 / 上金所 / LBMA）、CFTC 持仓及 CME 交割通知因交易所发布频率不同（日/周/月），均取截至报告日已公开的最新一期数据。",
        "footer_disclaimer": "免责声明：本工具仅用于公开第三方数据的自动化采集、统计计算与可视化图表展示，不涉及任何金融业务、证券期货咨询或买卖指引，不构成任何投资或决策建议。",
        "below_dollar": "收于 {n} 美元下方",
        "above_dollar": "站上 {n} 美元",
        "flat": "基本持平",
        "slight": "小幅",
        "notable": "明显",
        "large": "大幅",
        "higher": "走高",
        "lower": "回落",
    },
    "en": {
        "brand_sub": "Metals Data · Visualization",
        "title": "Precious Metals Close",
        "card_caliber_real": "COMEX Cont.",
        "gold": "GOLD",
        "silver": "SILVER",
        "ratio": "GOLD/SILVER RATIO",
        "day": "Day",
        "week_spot": "1W · Spot",
        "week_real": "1W",
        "month_tvc": "1M · TVC",
        "month_real": "1M",
        "friday_range": "Friday Spot Range · CCE",
        "session_range": "Session Range",
        "tvc_prior": "TVC Prior",
        "prior_close": "Prior Close",
        "month_ago": "1 Month Ago",
        "quarter_ago": "1 Quarter Ago",
        "half_year_ago": "6 Months Ago",
        "year_ago": "1 Year Ago · Spot",
        "year_ago_real": "1 Year Ago",
        "heat_title": "Gold/Silver Ratio · Percentile Rank",
        "heat_1y": "1Y",
        "heat_3y": "3Y",
        "heat_5y": "5Y",
        "heat_10y": "10Y",
        "heat_pr": "Percentile PR",
        "heat_range": "Min {min} · Q1 {q1} · Median {med} · Q3 {q3} · Max {max}",
        "bench_title": "India & Shanghai Local Benchmarks",
        "local_market": "Local Market",
        "usd_per_oz": "USD/oz",
        "vs_tvc": "vs TVC Close",
        "vs_comex": "vs COMEX Close",
        "silver_india": "Silver / India",
        "silver_shanghai": "Silver / Shanghai",
        "gold_india": "Gold / India",
        "gold_shanghai": "Gold / Shanghai",
        "vault_title": "Physical Silver Vaults",
        "vault_col": "Vault",
        "latest": "Latest",
        "change": "Change",
        "d30": "30D",
        "vault_comex_reg": "COMEX Registered",
        "vault_comex_eligible": "COMEX Eligible",
        "vault_shfe": "SHFE · Shanghai",
        "vault_sge": "SGE · Shanghai*",
        "vault_lbma": "LBMA · London",
        "comex_title": "COMEX Delivery Watch",
        "oi_to_reg": "OI / Registered",
        "reg_to_oi": "Registered / OI",
        "notices_total": "{m} MTD Delivery Notices",
        "latest_report": "Latest Report",
        "curve_vault_title": "Physical Silver Vaults · History",
        "curve_delivery_title": "Delivery Watch · Open Interest",
        "miners_title": "Miners vs Metals",
        "gdx": "GDX / Gold Miners",
        "sil": "SIL / Silver Miners",
        "etf_ratio": "1Y ETF / Metal Ratio",
        "footer_sources": "Sources",
        "footer_sources_text": "TradingView TVC close; Ausecure 1W spot; IBJA / SGE local benchmarks; CCE / SHFE / LBMA vaults; ETFs at 16:00 ET.",
        "footer_sources_real": "Yahoo Finance (GC=F / SI=F / GDX / SIL / CNY=X / INR=X); SGE daily & weekly vault reports; SHFE silver warehouse reports; IBJA PM 999 rates; CFTC COT Disaggregated API; LBMA London Vault Holdings; MetalCharts.org weekly CSV (attribution).",
        "date_suffix": "As of US Close",
        "meta_line": "Data through {rdate} (US Close)  |  Updated {updated} (UTC+8)",
        "meta_line_no_upd": "Data through {rdate} (US Close)",
        "latest_report_asof": "Latest Report ({asof})",
        "footer_update_note": "Coverage & Update Note: Prices (Gold, Silver, Ratio, Miners) reflect the {rdate} US close. Vault stocks (COMEX / SHFE / SGE / LBMA), CFTC OI, and CME delivery notices follow their respective daily/weekly/monthly release schedules and show the latest available figures as of the report date. Updated {updated} (UTC+8).",
        "footer_update_note_no_upd": "Coverage & Update Note: Prices (Gold, Silver, Ratio, Miners) reflect the {rdate} US close. Vault stocks (COMEX / SHFE / SGE / LBMA), CFTC OI, and CME delivery notices follow their respective daily/weekly/monthly release schedules and show the latest available figures as of the report date.",
        "footer_disclaimer": "Disclaimer: For public data aggregation and visualization only. Not financial advice or investment recommendation.",
        "below_dollar": "closes below ${n}",
        "above_dollar": "tops ${n}",
        "flat": "little changed",
        "slight": "slightly",
        "notable": "notably",
        "large": "sharply",
        "higher": "higher",
        "lower": "lower",
    },
}

WEEKDAY_ZH = {
    "MONDAY": "周一",
    "TUESDAY": "周二",
    "WEDNESDAY": "周三",
    "THURSDAY": "周四",
    "FRIDAY": "周五",
    "SATURDAY": "周六",
    "SUNDAY": "周日",
}
MONTHS_EN = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


def _hex_rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha)


def _find_font_path(bold: bool = False, serif: bool = False) -> str | None:
    env_key = "MC_POSTER_FONT_BOLD" if bold else ("MC_POSTER_FONT_SERIF" if serif else "MC_POSTER_FONT")
    env_val = os.environ.get(env_key, "").strip()
    if env_val and Path(env_val).is_file():
        return env_val

    candidates: list[str] = []
    if serif:
        candidates += [
            r"C:\Windows\Fonts\simsun.ttc",
            "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
            "/usr/share/fonts/noto-cjk/NotoSerifCJK-Regular.ttc",
        ]
    if bold:
        candidates += [
            r"C:\Windows\Fonts\msyhbd.ttc",
            r"C:\Windows\Fonts\simhei.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        ]
    candidates += [
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for p in candidates:
        if Path(p).is_file():
            return p
    return None


class _FontCache:
    def __init__(self, scale: int = 2) -> None:
        self.scale = scale
        self.regular_path = _find_font_path(bold=False, serif=False)
        self.bold_path = _find_font_path(bold=True, serif=False) or self.regular_path
        self.serif_path = _find_font_path(bold=False, serif=True) or self.regular_path
        self._cache: dict[tuple[str, float], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}

    def get(self, size: float, bold: bool = False, serif: bool = False):
        style = "serif" if serif else ("bold" if bold else "regular")
        key = (style, size)
        if key not in self._cache:
            path = self.serif_path if serif else (self.bold_path if bold else self.regular_path)
            px = max(10, int(round(size * self.scale)))
            if path:
                try:
                    self._cache[key] = ImageFont.truetype(path, px)
                except Exception:
                    self._cache[key] = ImageFont.load_default()
            else:
                self._cache[key] = ImageFont.load_default()
        return self._cache[key]


def _t(lang: str, key: str, **kwargs: Any) -> str:
    s = I18N.get(lang, I18N["zh"]).get(key, key)
    for k, v in kwargs.items():
        s = s.replace("{" + k + "}", str(v))
    return s


def _num(field: dict[str, Any] | None) -> float | None:
    if not isinstance(field, dict):
        return None
    if field.get("value") is not None:
        try:
            return float(field["value"])
        except (TypeError, ValueError):
            pass
    disp = str(field.get("display") or "").replace(",", "").replace("$", "").replace("%", "").strip()
    try:
        return float(disp)
    except ValueError:
        return None


def _headline_for(fields: dict[str, Any], lang: str) -> str:
    names = {"gold": "黄金", "silver": "白银"} if lang == "zh" else {"gold": "Gold", "silver": "Silver"}

    def phrase(key: str, close: float | None, day: float | None) -> str | None:
        if close is None or day is None:
            return None
        if abs(day) < 0.05:
            return names[key] + ("" if lang == "zh" else " ") + _t(lang, "flat")
        if close < 100 and day < -1:
            return names[key] + ("" if lang == "zh" else " ") + _t(lang, "below_dollar", n=math.ceil(close))
        if close < 100 and day > 1:
            return names[key] + ("" if lang == "zh" else " ") + _t(lang, "above_dollar", n=math.floor(close))
        deg = _t(lang, "slight" if abs(day) < 0.5 else ("notable" if abs(day) < 2 else "large"))
        dr = _t(lang, "higher" if day > 0 else "lower")
        return f"{names[key]}{deg}{dr}" if lang == "zh" else f"{names[key]} {deg} {dr}"

    items = [
        ("gold", _num(fields.get("gold.tvc_close")), _num(fields.get("gold.day"))),
        ("silver", _num(fields.get("silver.tvc_close")), _num(fields.get("silver.day"))),
    ]
    items.sort(key=lambda x: abs(x[2] or 0.0), reverse=True)
    a = phrase(*items[0])
    b = phrase(*items[1])
    if not a or not b:
        return str((fields.get("meta.headline") or {}).get("display") or "")
    if lang == "zh":
        return f"{a}，{b}。"
    return f"{a[0].upper()}{a[1:]}; {b[0].lower()}{b[1:]}."


def _format_date_line(date_str: str, lang: str) -> str:
    if not date_str:
        return ""
    parts = date_str.split("-")
    if len(parts) != 3:
        return date_str
    if lang == "zh":
        return f"{parts[0]} 年 {int(parts[1])} 月 {int(parts[2])} 日"
    return f"{MONTHS_EN[int(parts[1]) - 1]} {int(parts[2])}, {parts[0]}"


def _weekday_text(data: dict[str, Any], lang: str) -> str:
    w = str(data.get("weekday") or "").upper()
    if not w and data.get("report_date"):
        try:
            w = dt.date.fromisoformat(data["report_date"]).strftime("%A").upper()
        except ValueError:
            w = ""
    if lang == "zh":
        return WEEKDAY_ZH.get(w, w)
    return w.capitalize()


def _format_updated_bj(data: dict[str, Any]) -> str:
    raw = str((data.get("snapshot") or {}).get("generated_at") or data.get("updated_at") or "").strip()
    if not raw:
        return ""
    try:
        ts = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=dt.timezone.utc)
        bj = ts.astimezone(dt.timezone(dt.timedelta(hours=8)))
        return bj.strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return raw[:16].replace("T", " ")


def _ratio_lookback(data: dict[str, Any], key: str, days: int) -> str:
    fields = (data.get("snapshot") or {}).get("fields") or {}
    v = (fields.get(key) or {}).get("display")
    if v and v not in {"–", "—"}:
        return str(v)
    hist = (data.get("ratio_history") or {}).get("series") or []
    report_date = data.get("report_date") or ""
    if not hist or not report_date:
        return "–"
    try:
        target = (dt.date.fromisoformat(report_date) - dt.timedelta(days=days)).isoformat()
    except ValueError:
        return "–"
    hit = None
    for item in hist:
        if item.get("date", "") <= target:
            hit = item
        else:
            break
    return f"{float(hit['ratio']):.2f}" if hit and hit.get("ratio") is not None else "–"


def _dir_color(field: dict[str, Any] | None) -> str:
    if not isinstance(field, dict):
        return C["ink"]
    if field.get("direction") == "up":
        return C["up"]
    if field.get("direction") == "down":
        return C["down"]
    s = str(field.get("display") or "")
    if s.startswith("+"):
        return C["up"]
    if s.startswith("-") or s.startswith("\u2212"):
        return C["down"]
    return C["ink"]


def _sample(pts: list[dict[str, Any]], max_n: int) -> list[dict[str, Any]]:
    if len(pts) <= max_n:
        return pts
    step = (len(pts) - 1) / (max_n - 1)
    return [pts[round(i * step)] for i in range(max_n)]


def render_poster_png(data: dict[str, Any], lang: str = "zh", window: str = "1y", scale: int = 2) -> bytes:
    """将完整报告 dict 渲染为 2x 高清竖版 PNG 字节流。"""
    lang = "en" if lang == "en" else "zh"
    snapshot = data.get("snapshot") or {}
    fields = snapshot.get("fields") or {}
    is_real = snapshot.get("mode") == "REAL"
    cal_tag = _t(lang, "card_caliber_real") if is_real else "TVC"

    def field(k: str) -> dict[str, Any]:
        return fields.get(k) or {}

    def disp(k: str) -> str:
        val = (fields.get(k) or {}).get("display")
        return str(val) if val not in (None, "") else "–"

    S = scale
    W = 800
    MAX_H = 3000
    PAD = 34
    IW = W - PAD * 2

    img = Image.new("RGBA", (W * S, MAX_H * S), _hex_rgba(C["bg"]))
    draw = ImageDraw.Draw(img, "RGBA")
    fc = _FontCache(scale=S)

    def text_w(txt: str, font) -> float:
        if not txt:
            return 0.0
        bbox = draw.textbbox((0, 0), txt, font=font)
        return (bbox[2] - bbox[0]) / S

    def txt(x: float, y: float, content: str, size: float, color: str, bold: bool = False, serif: bool = False, align: str = "left") -> None:
        font = fc.get(size, bold=bold, serif=serif)
        s_txt = str(content or "")
        anchor = "ls"
        if align == "right":
            anchor = "rs"
        elif align == "center":
            anchor = "ms"
        draw.text((x * S, y * S), s_txt, font=font, fill=_hex_rgba(color), anchor=anchor)

    def wrap_lines(content: str, max_w: float, font) -> list[str]:
        s_txt = str(content or "")
        if not s_txt:
            return []
        lines: list[str] = []
        line = ""
        for ch in s_txt:
            if ch == "\n":
                lines.append(line)
                line = ""
                continue
            test = line + ch
            if text_w(test, font) > max_w and line:
                lines.append(line)
                line = "" if ch == " " else ch
            else:
                line = test
        if line:
            lines.append(line)
        return lines

    def draw_wrapped(content: str, x: float, y: float, max_w: float, line_h: float, color: str, size: float, bold: bool = False) -> float:
        font = fc.get(size, bold=bold)
        lines = wrap_lines(content, max_w, font)
        for i, ln in enumerate(lines):
            draw.text((x * S, (y + i * line_h) * S), ln, font=font, fill=_hex_rgba(color), anchor="ls")
        return y + len(lines) * line_h

    def fill_card(x: float, y: float, w: float, h: float, r: float = 10) -> None:
        draw.rounded_rectangle(
            [x * S, y * S, (x + w) * S, (y + h) * S],
            radius=r * S,
            fill=_hex_rgba(C["panel"]),
            outline=_hex_rgba(C["line"]),
            width=max(1, S),
        )

    def hline(x1: float, y1: float, x2: float, color: str, width: float = 1.0) -> None:
        draw.line([(x1 * S, y1 * S), (x2 * S, y1 * S)], fill=_hex_rgba(color), width=max(1, int(round(width * S))))

    def dashed_hline(x1: float, y1: float, x2: float, color: tuple[int, int, int, int], dash: float = 4, gap: float = 4, width: float = 1.0) -> None:
        cx = x1
        w_px = max(1, int(round(width * S)))
        while cx < x2:
            nx = min(x2, cx + dash)
            draw.line([(cx * S, y1 * S), (nx * S, y1 * S)], fill=color, width=w_px)
            cx += dash + gap

    def draw_section_title(title: str, x: float, y: float) -> None:
        draw.rectangle([x * S, (y - 11) * S, (x + 2.5) * S, (y + 3) * S], fill=_hex_rgba(C["goldDim"]))
        txt(x + 10, y + 1, title, 14, C["ink"], bold=True)

    def draw_line_chart(x: float, y: float, w: float, h: float, points: list[dict[str, Any]], color: str, current_val: float | None) -> None:
        if not points or len(points) < 2:
            return
        pts = _sample(points, 240)
        vals = [float(p["value"]) for p in pts]
        lo, hi = min(vals), max(vals)
        if current_val is not None:
            lo = min(lo, float(current_val))
            hi = max(hi, float(current_val))
        pad = (hi - lo) * 0.12 or 1.0
        lo -= pad
        hi += pad
        x0, x1 = x + 6, x + w - 6
        y0, y1 = y + 10, y + h - 22

        def X(i: int) -> float:
            return x0 + (x1 - x0) * i / (len(pts) - 1)

        def Y(v: float) -> float:
            return y1 - (y1 - y0) * (v - lo) / (hi - lo)

        for r in (0.0, 0.5, 1.0):
            gy = y0 + (y1 - y0) * r
            dashed_hline(x0, gy, x1, _hex_rgba(C["line"]), dash=3, gap=4, width=1.0)

        # 半透明面积填充（单独透明层合成，避免覆盖背景与虚线网格）
        poly = [(X(i) * S, Y(float(p["value"])) * S) for i, p in enumerate(pts)]
        area_poly = poly + [(x1 * S, y1 * S), (x0 * S, y1 * S)]
        overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(overlay, "RGBA").polygon(area_poly, fill=_hex_rgba(color, 46))
        img.alpha_composite(overlay)

        # 折线
        draw.line(poly, fill=_hex_rgba(color), width=max(2, int(round(1.8 * S))), joint="curve")

        # 当前虚线与端点
        if current_val is not None:
            cy = Y(float(current_val))
            dashed_hline(x0, cy, x1, (233, 233, 236, 108), dash=4, gap=4, width=1.0)
            rad = 3.5 * S
            draw.ellipse(
                [x1 * S - rad, cy * S - rad, x1 * S + rad, cy * S + rad],
                fill=_hex_rgba(color),
                outline=_hex_rgba(C["bg"]),
                width=max(1, int(round(1.5 * S))),
            )

        idxs = [0, (len(pts) - 1) // 2, len(pts) - 1]
        for k, idx in enumerate(idxs):
            al = "left" if k == 0 else ("right" if k == 2 else "center")
            txt(X(idx), y + h - 5, str(pts[idx].get("label") or ""), 10, C["muted"], align=al)

    # ===== 1. 顶部品牌与标题 =====
    y = 34.0
    draw.rectangle([PAD * S, y * S, (PAD + 3.5) * S, (y + 18) * S], fill=_hex_rgba(C["gold"]))
    txt(PAD + 12, y + 13, f"METALS CLOSE  ·  {_t(lang, 'brand_sub')}", 12, C["gold"], bold=True)
    y += 48

    txt(PAD, y, _t(lang, "title"), 34, C["ink"], serif=True)
    y += 24

    wday = _weekday_text(data, lang)
    rdate = str(data.get("report_date") or "")
    date_line = _format_date_line(rdate, lang)
    if lang == "zh":
        main_date_txt = f"{date_line}（{wday}）  ·  {_t(lang, 'date_suffix')}"
    else:
        main_date_txt = f"{date_line} ({wday})  ·  {_t(lang, 'date_suffix')}"
    txt(PAD, y, main_date_txt, 12, C["gold"], bold=True)
    y += 18

    updated_bj = _format_updated_bj(data)
    meta_txt = (
        _t(lang, "meta_line", rdate=rdate, updated=updated_bj)
        if updated_bj
        else _t(lang, "meta_line_no_upd", rdate=rdate)
    )
    txt(PAD, y, meta_txt, 10.5, C["muted"])
    y += 22

    headline = _headline_for(fields, lang)
    y = draw_wrapped(headline, PAD, y, IW, 22, C["sub"], 14)
    y += 6
    hline(PAD, y, W - PAD, C["goldDim"], 1.0)
    y += 16

    # ===== 2. 三列主行情卡片（黄金 / 白银 / 金银比） =====
    gap = 12.0
    cw = (IW - gap * 2) / 3.0
    ch = 224.0
    week_lab = _t(lang, "week_real" if is_real else "week_spot")
    month_lab = _t(lang, "month_real" if is_real else "month_tvc")
    range_lab = _t(lang, "session_range" if is_real else "friday_range")
    prior_lab = _t(lang, "prior_close" if is_real else "tvc_prior")
    year_ago_lab = _t(lang, "year_ago_real" if is_real else "year_ago")

    def draw_metal_card(idx: int, title_key: str, prefix: str) -> None:
        cx = PAD + idx * (cw + gap)
        fill_card(cx, y, cw, ch)
        txt(cx + 14, y + 24, f"{_t(lang, title_key)} / {cal_tag} · USD/oz", 10.5, C["muted"], bold=True)
        txt(cx + 14, y + 58, disp(f"{prefix}.tvc_close"), 24, C["ink"])
        txt(cx + 14, y + 78, disp(f"{prefix}.change_abs"), 12, _dir_color(field(f"{prefix}.change_abs")), bold=True)

        py = y + 104
        cols = [
            (_t(lang, "day"), f"{prefix}.day"),
            (week_lab, f"{prefix}.week"),
            (month_lab, f"{prefix}.month"),
        ]
        for j, (lab, key) in enumerate(cols):
            bx = cx + 14 + j * ((cw - 28) / 3.0)
            txt(bx, py, lab, 9.5, C["faint"])
            txt(bx, py + 16, disp(key), 11.5, _dir_color(field(key)), bold=True)

        hline(cx + 14, y + 136, cx + cw - 14, C["line"], 1.0)
        txt(cx + 14, y + 156, range_lab, 10, C["faint"])
        txt(cx + 14, y + 176, disp(f"{prefix}.range_low"), 11.5, C["muted"])
        txt(cx + cw - 14, y + 176, disp(f"{prefix}.range_high"), 11.5, C["muted"], align="right")
        txt(cx + 14, y + 204, f"{prior_lab} {disp(f'{prefix}.prior_close')}", 10.5, C["faint"])

    draw_metal_card(0, "gold", "gold")
    draw_metal_card(1, "silver", "silver")

    # 金银比卡片
    rx = PAD + 2 * (cw + gap)
    fill_card(rx, y, cw, ch)
    txt(rx + 14, y + 24, f"{_t(lang, 'ratio')} / {cal_tag}", 10.5, C["muted"], bold=True)
    txt(rx + 14, y + 60, disp("ratio.value"), 28, C["ink"])
    txt(rx + 14, y + 80, disp("ratio.day"), 12, _dir_color(field("ratio.day")), bold=True)
    hline(rx + 14, y + 92, rx + cw - 14, C["line"], 1.0)

    lookbacks = [
        (_t(lang, "month_ago"), disp("ratio.month_ago")),
        (_t(lang, "quarter_ago"), _ratio_lookback(data, "ratio.quarter_ago", 90)),
        (_t(lang, "half_year_ago"), _ratio_lookback(data, "ratio.half_year_ago", 180)),
        (year_ago_lab, disp("ratio.year_ago")),
    ]
    for idx, (lk, lv) in enumerate(lookbacks):
        ky = y + 114 + idx * 26
        txt(rx + 14, ky, lk, 11.5, C["sub"])
        txt(rx + cw - 14, ky, lv, 11.5, C["ink"], align="right")
        if idx < len(lookbacks) - 1:
            hline(rx + 14, ky + 8, rx + cw - 14, C["lineSoft"], 1.0)
    y += ch + 14

    # ===== 3. 金银比百分位排名 + 历史走势图 =====
    heat = data.get("heatmap") or {}
    windows = heat.get("windows") or {}
    hw = windows.get(window) or windows.get("10y")
    if hw:
        hp_h = 266.0
        fill_card(PAD, y, IW, hp_h)
        draw_section_title(f"{_t(lang, 'heat_title')} · {_t(lang, 'heat_' + window)}", PAD + 16, y + 26)

        pct_val = float(hw.get("percentile") or 0.0)
        txt(PAD + 16, y + 74, f"{pct_val:.1f}%", 32, C["gold"])
        txt(PAD + 16, y + 94, f"{_t(lang, 'heat_pr')}{pct_val:.1f}", 11, C["muted"])

        # 渐变色带
        bx, bw, by, bh = PAD + 170, IW - 186, y + 58, 12
        stops = [
            (0.0, (44, 110, 155)),
            (0.25, (62, 158, 142)),
            (0.50, (201, 162, 39)),
            (0.75, (217, 114, 43)),
            (1.0, (192, 57, 43)),
        ]
        bar_w_px = int(round(bw * S))
        bar_h_px = int(round(bh * S))
        bar_img = Image.new("RGBA", (bar_w_px, bar_h_px), (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(bar_img)
        for px in range(bar_w_px):
            t_pos = px / max(1, bar_w_px - 1)
            for s_i in range(len(stops) - 1):
                p0, c0 = stops[s_i]
                p1, c1 = stops[s_i + 1]
                if p0 <= t_pos <= p1:
                    f = (t_pos - p0) / (p1 - p0)
                    col = tuple(int(c0[c] + (c1[c] - c0[c]) * f) for c in range(3)) + (255,)
                    bdraw.line([(px, 0), (px, bar_h_px)], fill=col)
                    break
        mask = Image.new("L", (bar_w_px, bar_h_px), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, bar_w_px - 1, bar_h_px - 1], radius=6 * S, fill=255)
        img.paste(bar_img, (int(round(bx * S)), int(round(by * S))), mask)

        mx = bx + bw * max(0.0, min(100.0, pct_val)) / 100.0
        draw.rectangle([(mx - 1) * S, (by - 6) * S, (mx + 1) * S, (by + 18) * S], fill=_hex_rgba(C["white"]))

        q1 = hw.get("p25") if hw.get("p25") is not None else hw.get("q1", 0)
        q3 = hw.get("p75") if hw.get("p75") is not None else hw.get("q3", 0)
        txt(
            bx,
            by + 30,
            _t(
                lang,
                "heat_range",
                min=f"{float(hw.get('min', 0)):.2f}",
                q1=f"{float(q1):.2f}",
                med=f"{float(hw.get('median', 0)):.2f}",
                q3=f"{float(q3):.2f}",
                max=f"{float(hw.get('max', 0)):.2f}",
            ),
            10.5,
            C["muted"],
        )

        start_date = str(hw.get("start") or "")
        hist_pts = [
            {"label": p["date"], "value": p["ratio"]}
            for p in ((data.get("ratio_history") or {}).get("series") or [])
            if p.get("date", "") >= start_date
        ]
        draw_line_chart(PAD + 14, y + 114, IW - 28, 138, hist_pts, C["gold"], heat.get("current"))
        y += hp_h + 14

    # ===== 4. 印度与上海基准价表格 =====
    bench_h = 186.0
    fill_card(PAD, y, IW, bench_h)
    draw_section_title(_t(lang, "bench_title"), PAD + 16, y + 26)
    vs_lab = _t(lang, "vs_comex" if is_real else "vs_tvc")
    txt(PAD + 16, y + 50, _t(lang, "local_market"), 10, C["faint"], bold=True)
    txt(PAD + IW - 160, y + 50, _t(lang, "usd_per_oz"), 10, C["faint"], bold=True, align="right")
    txt(PAD + IW - 16, y + 50, vs_lab, 10, C["faint"], bold=True, align="right")

    bench_rows = [
        ("silver_india", "bench.silver_india", "bench.silver_india_premium"),
        ("silver_shanghai", "bench.silver_shanghai", "bench.silver_shanghai_premium"),
        ("gold_india", "bench.gold_india", "bench.gold_india_premium"),
        ("gold_shanghai", "bench.gold_shanghai", "bench.gold_shanghai_premium"),
    ]
    for idx, (rk, pk, prem_k) in enumerate(bench_rows):
        ry = y + 76 + idx * 26
        hline(PAD + 16, ry - 18, PAD + IW - 16, C["lineSoft"], 1.0)
        txt(PAD + 16, ry, _t(lang, rk), 12, C["sub"])
        txt(PAD + IW - 160, ry, disp(pk), 12, C["ink"], align="right")
        txt(PAD + IW - 16, ry, disp(prem_k), 12, _dir_color(field(prem_k)), align="right")
    y += bench_h + 14

    # ===== 5. 实物白银库存 + COMEX 交割观察 =====
    g2w1 = round((IW - gap) * 0.54)
    g2w2 = IW - gap - g2w1
    g2h = 216.0

    fill_card(PAD, y, g2w1, g2h)
    draw_section_title(f"{_t(lang, 'vault_title')} (Moz)", PAD + 16, y + 26)
    txt(PAD + 16, y + 50, _t(lang, "vault_col"), 10, C["faint"], bold=True)
    txt(PAD + g2w1 - 120, y + 50, _t(lang, "latest"), 10, C["faint"], bold=True, align="right")
    txt(PAD + g2w1 - 62, y + 50, _t(lang, "change"), 10, C["faint"], bold=True, align="right")
    txt(PAD + g2w1 - 14, y + 50, _t(lang, "d30"), 10, C["faint"], bold=True, align="right")

    v_rows = [
        ("vault_comex_reg", "vault.comex_registered", "vault.comex_registered_chg", "vault.comex_registered_d30"),
        ("vault_comex_eligible", "vault.comex_eligible", "vault.comex_eligible_chg", "vault.comex_eligible_d30"),
        ("vault_shfe", "vault.shfe", "vault.shfe_chg", None),
        ("vault_sge", "vault.sge", "vault.sge_chg", None),
        ("vault_lbma", "vault.lbma", None, "vault.lbma_d30"),
    ]
    for idx, (vk, cur_k, chg_k, d30_k) in enumerate(v_rows):
        vy = y + 76 + idx * 27
        hline(PAD + 16, vy - 18, PAD + g2w1 - 14, C["lineSoft"], 1.0)
        txt(PAD + 16, vy, _t(lang, vk), 11.5, C["sub"])
        txt(PAD + g2w1 - 120, vy, disp(cur_k), 11.5, C["ink"], align="right")
        txt(PAD + g2w1 - 62, vy, disp(chg_k) if chg_k else "–", 11.5, _dir_color(field(chg_k)) if chg_k else C["faint"], align="right")
        txt(PAD + g2w1 - 14, vy, disp(d30_k) if d30_k else "–", 11.5, _dir_color(field(d30_k)) if d30_k else C["faint"], align="right")

    cx2 = PAD + g2w1 + gap
    fill_card(cx2, y, g2w2, g2h)
    draw_section_title(_t(lang, "comex_title"), cx2 + 16, y + 26)
    txt(cx2 + 16, y + 72, disp("comex.oi_to_registered"), 28, C["gold"])
    txt(cx2 + g2w2 / 2 + 6, y + 72, disp("comex.registered_to_oi"), 28, C["ink"])
    txt(cx2 + 16, y + 90, _t(lang, "oi_to_reg"), 10, C["faint"])
    txt(cx2 + g2w2 / 2 + 6, y + 90, _t(lang, "reg_to_oi"), 10, C["faint"])
    hline(cx2 + 16, y + 106, cx2 + g2w2 - 16, C["line"], 1.0)

    txt(cx2 + 16, y + 132, disp("comex.notices_total"), 12, C["ink"], bold=True)
    txt(cx2 + g2w2 / 2 + 6, y + 132, disp("comex.latest_report"), 12, C["ink"], bold=True)

    m_num = int(rdate.split("-")[1]) if len(rdate.split("-")) == 3 else 1
    m_disp = str(m_num) if lang == "zh" else MONTHS_EN[m_num - 1][:3]
    txt(cx2 + 16, y + 148, _t(lang, "notices_total", m=m_disp), 10, C["faint"])
    cme_asof = field("comex.latest_report").get("as_of") or field("comex.notices_total").get("as_of")
    latest_lab = _t(lang, "latest_report_asof", asof=cme_asof) if cme_asof else _t(lang, "latest_report")
    txt(cx2 + g2w2 / 2 + 6, y + 148, latest_lab, 10, C["faint"])

    stress = re.sub(r"<br\s*/?>", " ", disp("quality.stress_score"))
    draw_wrapped(stress, cx2 + 16, y + 174, g2w2 - 32, 15, C["faint"], 10)
    y += g2h + 14

    # ===== 6. 两条历史曲线并排（LBMA 库存 + CFTC 持仓） =====
    curves = data.get("curves") or {}
    if curves.get("vault") or curves.get("delivery"):
        mcw = (IW - gap) / 2.0
        mch = 166.0
        for key, title_k, color, cx in (
            ("vault", "curve_vault_title", C["gold"], PAD),
            ("delivery", "curve_delivery_title", C["blue"], PAD + mcw + gap),
        ):
            cv = curves.get(key)
            if not cv:
                continue
            fill_card(cx, y, mcw, mch)
            draw_section_title(_t(lang, title_k), cx + 14, y + 24)
            st = cv.get("stats") or {}
            cur_v = float(st.get("current") or 0.0)
            txt(cx + mcw - 14, y + 24, f"{cur_v:.2f} {cv.get('unit') or ''}".strip(), 11, C["sub"], bold=True, align="right")
            draw_line_chart(cx + 10, y + 36, mcw - 20, 120, cv.get("points") or [], color, cur_v)
        y += mch + 14

    # ===== 7. 矿股 vs 金属 =====
    min_h = 98.0
    fill_card(PAD, y, IW, min_h)
    draw_section_title(_t(lang, "miners_title"), PAD + 16, y + 24)
    half_w = IW / 2.0
    for idx, tk, pk, dk, mk, rk in (
        (0, "gdx", "miners.gdx", "miners.gdx_day", "miners.gold_day", "miners.gdx_ratio_1y"),
        (1, "sil", "miners.sil", "miners.sil_day", "miners.silver_day", "miners.sil_ratio_1y"),
    ):
        mx = PAD + 16 + idx * half_w
        if idx == 1:
            draw.line(
                [(PAD + half_w) * S, (y + 38) * S, (PAD + half_w) * S, (y + min_h - 14) * S],
                fill=_hex_rgba(C["line"]),
                width=max(1, S),
            )
        txt(mx, y + 48, _t(lang, tk), 11.5, C["sub"])
        p_txt = disp(pk)
        txt(mx, y + 70, p_txt, 16, C["ink"], bold=True)
        pw = text_w(p_txt, fc.get(16, bold=True))

        d_txt = disp(dk)
        txt(mx + pw + 8, y + 70, d_txt, 12, _dir_color(field(dk)), bold=True)
        dw = text_w(d_txt, fc.get(12, bold=True))

        txt(mx + pw + dw + 20, y + 70, disp(mk), 11, C["muted"])
        r_lab = _t(lang, "etf_ratio") + " "
        txt(mx, y + 88, r_lab, 10.5, C["faint"])
        rw = text_w(r_lab, fc.get(10.5))
        txt(mx + rw, y + 88, disp(rk), 10.5, _dir_color(field(rk)))
    y += min_h + 16

    # ===== 8. 页脚来源与免责声明 =====
    hline(PAD, y, W - PAD, C["line"], 1.0)
    y += 18
    upd_note = (
        _t(lang, "footer_update_note", rdate=rdate, updated=updated_bj)
        if updated_bj
        else _t(lang, "footer_update_note_no_upd", rdate=rdate)
    )
    y = draw_wrapped(upd_note, PAD, y, IW, 15, C["muted"], 10)
    y += 4
    src_text = _t(lang, "footer_sources_real" if is_real else "footer_sources_text")
    sep = "：" if lang == "zh" else ": "
    y = draw_wrapped(f"{_t(lang, 'footer_sources')}{sep}{src_text}", PAD, y, IW, 15, C["faint"], 10)
    y += 4
    y = draw_wrapped(_t(lang, "footer_disclaimer"), PAD, y, IW, 15, C["faint"], 10)
    y += 14

    txt(PAD, y, f"METALS CLOSE  ·  {rdate}", 11, C["goldDim"], bold=True)
    txt(W - PAD, y, "MetalCharts.org / Yahoo / SGE / SHFE / IBJA / CFTC / LBMA", 11, C["faint"], align="right")

    final_h = min(MAX_H, math.ceil(y + 28))
    cropped = img.crop((0, 0, W * S, final_h * S)).convert("RGB")
    buf = io.BytesIO()
    cropped.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def main() -> int:
    ap = argparse.ArgumentParser(description="生成贵金属收盘日报竖版高清 PNG 长图")
    ap.add_argument("--date", default="auto", help="报告日期 YYYY-MM-DD，或 auto 取最新日期")
    ap.add_argument("--lang", default="zh", choices=("zh", "en"))
    ap.add_argument("--window", default="1y", choices=("1y", "3y", "5y", "10y"))
    ap.add_argument("--out", required=True, help="输出 PNG 文件路径")
    args = ap.parse_args()

    db.init_db()
    target = db.default_report_date() if args.date.strip().lower() == "auto" else args.date.strip()
    if not target:
        print("ERROR: 数据库中暂无可用报告", file=sys.stderr)
        return 1
    data = db.get_report(target)
    if not data:
        print(f"ERROR: 找不到日期 {target} 的报告", file=sys.stderr)
        return 1

    png_bytes = render_poster_png(data, lang=args.lang, window=args.window)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(png_bytes)
    print(f"OK: rendered {target} ({args.lang}) -> {out_path} ({len(png_bytes)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
