#!/usr/bin/env python3
"""
G06 拆解卡自动聚合与可视化报告生成器 (aggregate_patterns.py v2)
扫描 cards/*.json：
  1. 汇总公开互动指标（如有）、PySceneDetect 实测切镜节奏 (ASL)、画幅、钩子类型、G06 模式分布与高频标签
  2. 嵌入本地关键帧缩略图（若存在），生成可交互筛选的高信息密度分析看板
  3. 输出 pattern_candidates.json、breakdown_report.md、breakdown_report.html
"""
import argparse
import base64
import html
import json
import math
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
CARDS_DIR = ROOT / "cards"

try:
    import cv2  # type: ignore
except Exception:
    cv2 = None


def engagement_score(card: dict[str, Any]) -> float:
    m = card.get("metrics") or {}
    likes = m.get("likes") or 0
    comments = m.get("comments") or 0
    shares = m.get("shares") or 0
    raw = likes + comments * 3 + shares * 5
    base = math.log10(raw + 1) * 20 if raw > 0 else 0.0
    auth = str(card.get("authenticity") or "")
    if "真实" in auth and "警示" not in auth:
        base += 15
    elif "AI" in auth or "警示" in auth:
        base -= 5
    if card.get("shot_count"):
        base += 3
    if card.get("reusable_pattern_hint") and card.get("reusable_pattern_hint") != "待人工分析":
        base += 5
    return round(base, 1)


def duration_bucket(sec: float) -> str:
    if sec <= 35:
        return "0-35s（极速证明/Vlog）"
    if sec <= 105:
        return "36-105s（90s黄金故事片）"
    if sec <= 210:
        return "106-210s（流程说明/深度记录）"
    return "210s+（长访谈素材库）"


THUMB_RATIO = 16 / 9


def encode_thumb_b64(img_path: Path, max_w: int = 160) -> str | None:
    if not img_path.is_file():
        return None
    try:
        if cv2 is not None:
            raw = img_path.read_bytes()
            import numpy as np
            arr = np.frombuffer(raw, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if img is not None:
                h, w = img.shape[:2]
                # 先居中裁剪到展示宽高比（16:9），避免页面上被 object-fit 二次裁切，
                # 同时只保留真正会被显示的像素，显著降低内嵌体积。
                target_h = int(round(w / THUMB_RATIO))
                if h > target_h > 0:
                    top = (h - target_h) // 2
                    img = img[top:top + target_h, :]
                    h = target_h
                if w > max_w and w > 0:
                    nh = max(1, int(h * max_w / w))
                    img = cv2.resize(img, (max_w, nh), interpolation=cv2.INTER_AREA)
                ok, buf = cv2.imencode(".jpg", img, [int(cv2.IMWRITE_JPEG_QUALITY), 72])
                if ok:
                    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")
        # Fallback if cv2 unavailable
        ext = img_path.suffix.lower().lstrip(".") or "jpeg"
        if ext == "jpg":
            ext = "jpeg"
        return f"data:image/{ext};base64," + base64.b64encode(img_path.read_bytes()).decode("ascii")
    except Exception:
        return None


MAX_EMBEDDED_THUMBS = 4


def resolve_card_thumbs(card: dict[str, Any], cards_dir: Path) -> tuple[list[str], int]:
    """返回 (内嵌缩略图 base64 列表, 该卡可用关键帧总数)。"""
    base_dir = cards_dir.parent
    kfs = list(card.get("keyframes") or [])
    if not kfs:
        vid = str(card.get("video_id") or "")
        fdir = base_dir / "analysis" / vid / "frames"
        if fdir.is_dir():
            imgs = sorted(list(fdir.glob("*.jpg")) + list(fdir.glob("*.png")))
            if imgs:
                n = len(imgs)
                idxs = [0, n // 2, min(n - 1, int(n * 0.85))] if n > 3 else list(range(n))
                kfs = [str(imgs[i]) for i in idxs]
    total = len(kfs)
    out: list[str] = []
    for kf in kfs[:MAX_EMBEDDED_THUMBS]:
        p = Path(kf)
        if not p.is_absolute():
            p = base_dir / kf
        b64 = encode_thumb_b64(p)
        if b64:
            out.append(b64)
    return out, total


def build_yangfan_insights(enriched: list[dict[str, Any]], asl: float | None) -> list[dict[str, str]]:
    total = len(enriched)
    real_cnt = sum(1 for x in enriched if "真实" in x["authenticity"] and "警示" not in x["authenticity"])
    warn_cnt = sum(1 for x in enriched if ("AI" in x["authenticity"] or "警示" in x["authenticity"]))
    g90 = sum(1 for x in enriched if "36-105s" in x["bucket"])
    short_cnt = sum(1 for x in enriched if "0-35s" in x["bucket"])
    asl_txt = f"{asl} 秒" if asl else "待测"
    return [
        {
            "title": "前 3 秒抓手：用“具体物品悬念 / 量化对比 / 真需求截图”破冰",
            "detail": "高共情样本（如《这码怎么没响》《攒半年奖学金换近二百条裤子》《村小校长私信截图》）全部在前 3 秒给出具象物件、反差数字或真实聊天需求，显著优于空泛抒情。",
        },
        {
            "title": f"时长与节奏：建议锁死 36–90s 故事主线，参考实测均镜长 {asl_txt}",
            "detail": f"当前样本中 {g90} 条位于 36–105s 黄金故事区、{short_cnt} 条位于 0–35s 极速交付证明区；超过 3 分钟的母片（502s/672s）适合拆切为 60–90s 单点高光短片，并配合手部 B-Roll 盖住跳剪。",
        },
        {
            "title": "内容真实性边界：可学结构节奏，严禁跨入 AI 虚构与主播抢戏红线",
            "detail": f"当前 {total} 条样本含 {real_cnt} 条真实记录与 {warn_cnt} 条高危对照例（AI 演绎剧情片 & 主播口播吹捧）：北京扬帆筹款片只拍真实受助人，严禁用 AI 合成人脸，严禁志愿者/主播占据主角 C 位。",
        },
        {
            "title": "高频脱敏风险点：校名地名截图、集体感谢词与私人拉群引导",
            "detail": "P3 聊天截图流与校园交付片极易误露村小全名、乡道地址、齐声喊“感谢”及“拉群联系个人”，复用时必须替换为「本地学校 / 当地医院」、改拍手部背影并统一使用基金会备案募捐渠道。",
        },
    ]


def aggregate(cards: list[dict[str, Any]], cards_dir: Path = CARDS_DIR, embed_thumbs: bool = True) -> dict[str, Any]:
    enriched = []
    bucket_counter: Counter[str] = Counter()
    tag_counter: Counter[str] = Counter()
    auth_counter: Counter[str] = Counter()
    hook_counter: Counter[str] = Counter()
    pattern_counter: Counter[str] = Counter()
    orient_counter: Counter[str] = Counter()
    asl_values: list[float] = []

    for c in cards:
        dur = float(c.get("duration_sec") or 0)
        bucket = duration_bucket(dur)
        auth = str(c.get("authenticity") or "待判断")
        hook_type = str(c.get("hook_type") or "待分类")
        g06_pat = str(c.get("g06_pattern_match") or "待匹配模式")
        orient = str(c.get("orientation") or "未知画幅")

        bucket_counter[bucket] += 1
        auth_counter[auth] += 1
        hook_counter[hook_type] += 1
        pattern_counter[g06_pat] += 1
        orient_counter[orient] += 1
        for t in c.get("tags") or []:
            if str(t).strip():
                tag_counter[str(t).strip()] += 1
        if c.get("avg_shot_duration_sec"):
            asl_values.append(float(c["avg_shot_duration_sec"]))

        thumbs, thumbs_total = resolve_card_thumbs(c, cards_dir) if embed_thumbs else ([], 0)
        enriched.append({
            "video_id": c.get("video_id"),
            "source_url": c.get("source_url") or f"https://www.douyin.com/video/{c.get('video_id')}",
            "title": c.get("title", ""),
            "author": c.get("author", ""),
            "duration_sec": dur,
            "width": c.get("width", 0),
            "height": c.get("height", 0),
            "fps": c.get("fps", 0),
            "orientation": orient,
            "bucket": bucket,
            "content_type": c.get("content_type", "待判断"),
            "authenticity": auth,
            "project_type": c.get("project_type", "待判断"),
            "g06_pattern_match": g06_pat,
            "hook_type": hook_type,
            "shot_count": c.get("shot_count"),
            "avg_shot_duration_sec": c.get("avg_shot_duration_sec"),
            "min_shot_sec": c.get("min_shot_sec"),
            "max_shot_sec": c.get("max_shot_sec"),
            "metrics": c.get("metrics") or {},
            "rank_score": engagement_score(c),
            "hook_0_3s": c.get("hook_0_3s") or "",
            "ocr_hook": c.get("ocr_hook") or "",
            "ocr_ending": c.get("ocr_ending") or "",
            "character_intro": c.get("character_intro") or "",
            "interaction": c.get("interaction") or "",
            "shot_language": c.get("shot_language") or "",
            "interview_style": c.get("interview_style") or "",
            "pacing": c.get("pacing") or "",
            "emotional_arc": c.get("emotional_arc") or "",
            "ending": c.get("ending") or "",
            "cta": c.get("cta") or "",
            "reusable_pattern_hint": c.get("reusable_pattern_hint") or "",
            "yangfan_adaptation": c.get("yangfan_adaptation") or "",
            "compliance_warning": c.get("compliance_warning") or "",
            "editing_takeaways": c.get("editing_takeaways") or "",
            "tags": list(c.get("tags") or []),
            "text_source": c.get("text_source", ""),
            "confidence": c.get("confidence", 0),
            "thumbs_b64": thumbs,
            "keyframes_total": thumbs_total,
            "evidence": list(c.get("evidence") or []),
        })

    enriched.sort(key=lambda x: (x["rank_score"], x["duration_sec"]), reverse=True)
    overall_asl = round(sum(asl_values) / len(asl_values), 2) if asl_values else None
    insights = build_yangfan_insights(enriched, overall_asl)

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "total_cards": len(cards),
        "cards_with_shots": sum(1 for x in enriched if x["shot_count"]),
        "cards_with_metrics": sum(1 for x in enriched if (x["metrics"].get("likes") is not None)),
        "real_footage_count": sum(1 for x in enriched if "真实" in x["authenticity"] and "警示" not in x["authenticity"]),
        "ai_or_warning_count": sum(1 for x in enriched if ("AI" in x["authenticity"] or "警示" in x["authenticity"])),
        "golden_90s_count": sum(1 for x in enriched if "36-105s" in x["bucket"]),
        "avg_shot_duration_overall": overall_asl,
        "duration_buckets": dict(bucket_counter),
        "authenticity_dist": dict(auth_counter),
        "hook_type_dist": dict(hook_counter),
        "pattern_dist": dict(pattern_counter),
        "orientation_dist": dict(orient_counter),
        "top_tags": tag_counter.most_common(18),
        "yangfan_insights": insights,
        "ranked_videos": enriched,
    }


def strip_heavy_fields(summary: dict[str, Any]) -> dict[str, Any]:
    out = dict(summary)
    cleaned = []
    for v in summary["ranked_videos"]:
        vc = dict(v)
        vc.pop("thumbs_b64", None)
        vc.pop("keyframes_total", None)
        vc.pop("evidence", None)
        cleaned.append(vc)
    out["ranked_videos"] = cleaned
    return out


def render_md(summary: dict[str, Any]) -> str:
    lines = [
        f"# 公益短视频拆解聚合报告（{summary['generated_at']}）",
        "",
        f"- **总样本量**：{summary['total_cards']} 条（真实实拍 {summary['real_footage_count']} 条 / 实测切镜 {summary['cards_with_shots']} 条 / 含公开点赞 {summary['cards_with_metrics']} 条）",
        f"- **平均单镜时长 (ASL)**：{summary['avg_shot_duration_overall'] or '待跑 PySceneDetect'} 秒",
        "- **时长分布**：" + " ｜ ".join(f"{k}: {v}条" for k, v in summary["duration_buckets"].items()),
        "- **真实度分布**：" + " ｜ ".join(f"{k}: {v}条" for k, v in summary["authenticity_dist"].items()),
        "",
        "## 给北京扬帆的核心拍摄/剪辑启示",
    ]
    for ins in summary["yangfan_insights"]:
        lines.append(f"- **{ins['title']}**：{ins['detail']}")

    lines += [
        "",
        "## 视频拆解排行榜",
        "| ID | 标题 | 画幅/时长 | 镜数/ASL | 真实度 | G06模式 | 0-3s 钩子 | 可复用规律 & 避坑 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for v in summary["ranked_videos"]:
        shot_info = f"{v['shot_count']}镜/{v['avg_shot_duration_sec']}s" if v["shot_count"] else "—"
        title_s = (v["title"] or "").replace("|", "/")[:28]
        hook_s = f"[{v['hook_type']}] {(v['hook_0_3s'] or '')}".replace("\n", " ").replace("|", "/")[:40]
        hint_s = (v["reusable_pattern_hint"] or v["interaction"] or "").replace("|", "/")[:42]
        lines.append(
            f"| `{v['video_id']}` | {title_s} | {v['orientation']} / {v['duration_sec']:.0f}s | {shot_info} | {v['authenticity']} | {v['g06_pattern_match']} | {hook_s} | {hint_s} |"
        )
    return "\n".join(lines) + "\n"


DESIGN_TOKENS = {
    "bg": "#FBF7F1",
    "surface": "#FFFFFF",
    "surface_2": "#F6EFE6",
    "line": "#EADFD2",
    "line_strong": "#DCCDBB",
    "ink": "#2B2622",
    "ink_2": "#6B6158",
    "ink_3": "#9A8F84",
    "accent": "#D97742",
    "accent_ink": "#A8522A",
    "ok": "#4F7F6B",
    "warn": "#C8923A",
    "danger": "#B4463C",
    "info": "#4A6FA5",
    "focus": "rgba(217,119,66,.35)",
    "font_display": '"Songti SC","Noto Serif CJK SC","Source Han Serif SC","SimSun",serif',
    "font_body": '"PingFang SC","Microsoft YaHei","Noto Sans CJK SC","Segoe UI",sans-serif',
}

_EMPTY = '<p class="muted">暂无</p>'


def _esc(v: Any) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def _root_vars() -> str:
    t = DESIGN_TOKENS
    return (
        ":root{"
        f"--bg:{t['bg']};--surface:{t['surface']};--surface-2:{t['surface_2']};"
        f"--line:{t['line']};--line-strong:{t['line_strong']};"
        f"--ink:{t['ink']};--ink-2:{t['ink_2']};--ink-3:{t['ink_3']};"
        f"--accent:{t['accent']};--accent-ink:{t['accent_ink']};"
        f"--ok:{t['ok']};--warn:{t['warn']};--danger:{t['danger']};--info:{t['info']};"
        f"--focus:{t['focus']};"
        f"--font-display:{t['font_display']};--font-body:{t['font_body']};"
        "--r-card:16px;--r-ctl:10px;--r-thumb:8px;--r-pill:999px;"
        "--sh-sm:0 1px 2px rgba(43,38,34,.06);--sh-md:0 8px 24px rgba(43,38,34,.08);"
        "--ease:cubic-bezier(.2,.7,.2,1);--t-fast:150ms;--t-base:240ms;--t-slow:320ms;"
        "--sp-1:4px;--sp-2:8px;--sp-3:12px;--sp-4:16px;--sp-5:24px;--sp-6:32px;--sp-7:48px;--sp-8:64px;"
        "}"
    )


def _css() -> str:
    return _root_vars() + """
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--ink);font:400 14px/1.65 var(--font-body);-webkit-font-smoothing:antialiased}
.wrap{max-width:1320px;margin:0 auto;padding:var(--sp-5)}
@media (max-width:768px){.wrap{padding:var(--sp-4)}}
h1{font:700 28px/1.25 var(--font-display);letter-spacing:-.005em;margin:0 0 var(--sp-3);text-wrap:balance}
@media (max-width:560px){h1{font-size:24px}}
h2{font:700 20px/1.35 var(--font-display);margin:0}
h3{font:600 15px/1.4 var(--font-body);margin:0}
h4{font:600 13px/1.4 var(--font-body);margin:0}
.num{font-variant-numeric:tabular-nums}
.muted{color:var(--ink-3);font-size:12.5px;margin:0}
.sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0}
.skip{position:absolute;left:-9999px;top:0;z-index:20;background:var(--surface);color:var(--ink);padding:var(--sp-2) var(--sp-4);border-radius:var(--r-ctl);border:1px solid var(--line)}
.skip:focus{left:var(--sp-4);top:var(--sp-4)}
:focus-visible{outline:none;box-shadow:0 0 0 3px var(--focus);border-radius:var(--r-ctl)}
a{color:var(--accent-ink)}

.hero{display:flex;gap:var(--sp-6);align-items:flex-end;justify-content:space-between;flex-wrap:wrap;margin-bottom:var(--sp-7)}
.hero-lead{max-width:760px}
.hero-concl{margin:0 0 var(--sp-3);color:var(--ink-2);font-size:15px;line-height:1.6}
.hero-meta{margin:0;color:var(--ink-3);font:600 11.5px/1.4 var(--font-body);letter-spacing:.06em;text-transform:uppercase}
.hero-nums{display:flex;gap:var(--sp-5);flex-wrap:wrap}
.hero-num b{display:block;font:700 32px/1.2 var(--font-display);font-variant-numeric:tabular-nums}
.hero-num span{display:block;margin-top:var(--sp-1);font:600 11.5px/1.4 var(--font-body);letter-spacing:.06em;color:var(--ink-3)}

.sec{margin-bottom:var(--sp-7)}
.sec-head{display:flex;align-items:baseline;gap:var(--sp-3);flex-wrap:wrap;margin-bottom:var(--sp-4)}
.sec-no{font:600 11.5px/1.4 var(--font-body);letter-spacing:.06em;color:var(--accent-ink)}
.sec-concl{margin:0;flex:1 1 100%;color:var(--ink-2);font-size:12.5px}

.stats{display:grid;grid-template-columns:repeat(3,1fr);gap:var(--sp-5)}
@media (max-width:1023px){.stats{grid-template-columns:repeat(2,1fr)}}
@media (max-width:560px){.stats{grid-template-columns:1fr}}
.stat{background:var(--surface);border:1px solid var(--line);border-radius:var(--r-card);box-shadow:var(--sh-sm);padding:var(--sp-4) var(--sp-5);transition:box-shadow var(--t-fast) var(--ease),border-color var(--t-fast) var(--ease),transform var(--t-fast) var(--ease)}
.stat:hover{box-shadow:var(--sh-md);border-color:var(--line-strong);transform:translateY(-1px)}
.stat-lbl{margin:0 0 var(--sp-2);font:600 11.5px/1.4 var(--font-body);letter-spacing:.06em;color:var(--ink-3)}
.stat-val{margin:0;font:700 32px/1.2 var(--font-display);font-variant-numeric:tabular-nums}
.stat-val small{margin-left:var(--sp-1);font:400 12.5px/1.5 var(--font-body);color:var(--ink-2)}
.stat-note{margin:var(--sp-2) 0 0;font-size:12.5px;color:var(--ink-2)}

.dists{display:grid;grid-template-columns:repeat(3,1fr);gap:var(--sp-5)}
@media (max-width:1023px){.dists{grid-template-columns:1fr}}
.dist{background:var(--surface);border:1px solid var(--line);border-radius:var(--r-card);box-shadow:var(--sh-sm);padding:var(--sp-4) var(--sp-5)}
.dist h3{margin-bottom:var(--sp-2)}
.dist-concl{margin:0 0 var(--sp-3);color:var(--ink-2);font-size:12.5px}
.bar-row{display:grid;grid-template-columns:120px 1fr 96px;align-items:center;gap:var(--sp-3);margin-bottom:var(--sp-2)}
.bar-label{font-size:12.5px;color:var(--ink-2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bar-svg{display:block;width:100%;height:28px}
.bar-track{fill:var(--surface-2)}
.bar-fill{transform-box:fill-box;transform-origin:left center;transform:scaleX(0);transition:transform 480ms var(--ease)}
.bar-svg.in .bar-fill{transform:scaleX(1)}
.bar-accent{fill:var(--accent)}
.bar-info{fill:var(--info)}
.bar-ok{fill:var(--ok)}
.bar-row:hover .bar-fill{filter:brightness(1.08)}
.bar-val{font-size:12.5px;color:var(--ink-2);text-align:right;font-variant-numeric:tabular-nums}

.filters{display:grid;grid-template-columns:repeat(3,minmax(0,1fr)) 1.4fr;gap:var(--sp-3);align-items:end;background:var(--surface);border:1px solid var(--line);border-radius:var(--r-card);padding:var(--sp-4)}
@media (max-width:1023px){.filters{grid-template-columns:1fr 1fr}}
@media (max-width:560px){.filters{grid-template-columns:1fr}}
.f-item{display:flex;flex-direction:column;gap:var(--sp-1)}
.f-item label{font:600 11.5px/1.4 var(--font-body);letter-spacing:.06em;color:var(--ink-3)}
.f-item select,.f-item input{width:100%;height:40px;padding:0 var(--sp-3);border:1px solid var(--line);border-radius:var(--r-ctl);background:var(--surface);color:var(--ink);font:400 14px/1 var(--font-body)}
.f-item select:hover,.f-item input:hover{border-color:var(--line-strong)}
.f-meta{grid-column:1/-1;display:flex;justify-content:space-between;align-items:center;gap:var(--sp-3);flex-wrap:wrap}
#visCount{font-size:12.5px;color:var(--ink-2)}
.link{background:none;border:0;padding:var(--sp-2);border-radius:var(--r-ctl);color:var(--accent-ink);font:600 12.5px/1 var(--font-body);cursor:pointer}
.link:hover{text-decoration:underline}
.chips{display:flex;gap:var(--sp-2);flex-wrap:wrap;margin:var(--sp-3) 0 0}
.chip{display:inline-flex;align-items:center;gap:var(--sp-2);height:28px;padding:0 var(--sp-3);border:1px solid var(--line);border-radius:var(--r-pill);background:var(--surface-2);color:var(--ink);font:600 12.5px/1 var(--font-body);cursor:pointer}
.chip:hover{border-color:var(--line-strong)}

.tbl-wrap{margin-top:var(--sp-4);background:var(--surface);border:1px solid var(--line);border-radius:var(--r-card);overflow:hidden}
.tbl{width:100%;border-collapse:collapse;table-layout:fixed}
.tbl thead th{position:sticky;top:0;z-index:1;background:var(--surface-2);color:var(--ink-2);text-align:left;padding:var(--sp-3) var(--sp-4);border-bottom:1px solid var(--line);font:600 11.5px/1.4 var(--font-body);letter-spacing:.06em;text-transform:uppercase}
.tbl td{padding:var(--sp-4);border-bottom:1px solid var(--line);vertical-align:top;font-size:12.5px}
.tbl tr.row:hover{background:#FBF7F1}
.tbl tr.row.is-open{background:var(--surface-2);box-shadow:inset 3px 0 0 var(--accent)}
.tbl tr.row.hl{background:#FBE9DC}
.tbl tr.row.fade{animation:rowIn var(--t-base) var(--ease)}
@keyframes rowIn{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
.c-no{width:56px}
.c-sample{width:26%}
.c-rhythm{width:14%}
.c-judge{width:18%}
.t-title{margin:0 0 var(--sp-1);font:600 15px/1.4 var(--font-body);color:var(--ink)}
.t-sub{margin:0;color:var(--ink-3);font-size:11.5px}
.t-main{margin:0 0 var(--sp-1);font-size:13px;color:var(--ink)}
.t-sub2{margin:0;color:var(--ink-2);font-size:12.5px}
.quote{margin:0 0 var(--sp-2);padding-left:var(--sp-3);border-left:2px solid var(--accent);color:var(--ink);font-size:13px}
.points{margin:0;padding-left:18px;color:var(--ink-2)}
.points li{margin-bottom:var(--sp-1)}
.badge{display:inline-flex;align-items:center;gap:4px;height:22px;padding:0 var(--sp-2);border:1px solid var(--line);border-radius:var(--r-pill);font:600 11.5px/1 var(--font-body)}
.badge-sym{font-size:10px}
.b-ok{background:#EEF5F1;color:#35604F;border-color:#CFE0D8}
.b-danger{background:#F9EDEB;color:#8E362E;border-color:#EBD0CC}
.b-info{background:#EDF1F8;color:#355582;border-color:#D3DDEC}
.b-muted{background:var(--surface-2);color:var(--ink-2)}
.tag{display:inline-block;margin:0 var(--sp-1) var(--sp-1) 0;padding:2px var(--sp-2);border:1px solid var(--line);border-radius:var(--r-pill);background:var(--surface);font-size:11.5px;color:var(--ink-2)}
.exp{display:inline-flex;align-items:center;justify-content:center;width:40px;height:40px;border:1px solid var(--line);border-radius:var(--r-ctl);background:var(--surface);color:var(--ink-2);font-size:16px;line-height:1;cursor:pointer;transition:transform var(--t-fast) var(--ease),border-color var(--t-fast) var(--ease)}
.exp:hover{border-color:var(--line-strong)}
.exp[aria-expanded="true"]{transform:rotate(90deg)}

.panel-row td{padding:0;border-bottom:1px solid var(--line)}
.panel{display:grid;grid-template-rows:0fr;transition:grid-template-rows var(--t-base) var(--ease)}
.panel[data-open="true"]{grid-template-rows:1fr}
.panel-inner{overflow:hidden}
.panel-pad{display:grid;gap:var(--sp-4);padding:var(--sp-5);background:var(--surface-2)}
.dgrid{display:grid;grid-template-columns:repeat(2,1fr);gap:var(--sp-4)}
@media (max-width:1023px){.dgrid{grid-template-columns:1fr}}
.dcard{background:var(--surface);border:1px solid var(--line);border-radius:var(--r-card);padding:var(--sp-4)}
.dcard h4{margin-bottom:var(--sp-2)}
.dcard p{margin:0 0 var(--sp-2);font-size:12.5px;color:var(--ink-2)}
.dcard p:last-child{margin-bottom:0}
.dcard b{color:var(--ink);font-weight:600}

.tl{background:var(--surface);border:1px solid var(--line);border-radius:var(--r-card);padding:var(--sp-4)}
.tl-head{display:flex;justify-content:space-between;align-items:baseline;gap:var(--sp-3);margin-bottom:var(--sp-3)}
.tl-track{position:relative;height:28px;background:var(--surface-2);border-radius:var(--r-pill);overflow:hidden}
.tl-seg{position:absolute;top:0;bottom:0;min-width:2px;background:var(--info);border-right:1px solid var(--surface);opacity:.85}
.tl-seg:hover{opacity:1;filter:brightness(1.08)}
.tl-scale{display:flex;justify-content:space-between;margin-top:var(--sp-2);font-size:11.5px;color:var(--ink-3)}

.kfs{display:flex;gap:var(--sp-2);flex-wrap:wrap;align-items:center}
.kf{padding:0;border:0;background:none;line-height:0;cursor:pointer;border-radius:var(--r-thumb);transition:transform var(--t-fast) var(--ease),box-shadow var(--t-fast) var(--ease)}
.kf:hover{transform:translateY(-1px);box-shadow:var(--sh-sm)}
.kf img{display:block;width:160px;height:90px;object-fit:cover;border-radius:var(--r-thumb);background:var(--surface-2)}
.kf-more{display:inline-flex;align-items:center;height:28px;padding:0 var(--sp-3);border:1px solid var(--line);border-radius:var(--r-pill);background:var(--surface);font-size:12.5px;color:var(--ink-2)}

.lb{position:fixed;inset:0;z-index:50;display:flex;align-items:center;justify-content:center;background:rgba(43,38,34,.72);animation:lbIn 200ms var(--ease)}
.lb[hidden]{display:none}
.lb img{max-width:90vw;max-height:80vh;border-radius:var(--r-thumb);animation:lbZoom var(--t-slow) var(--ease)}
.lb-close,.lb-nav{position:absolute;width:40px;height:40px;border:0;border-radius:var(--r-ctl);background:rgba(255,255,255,.92);color:var(--ink);font-size:20px;cursor:pointer}
.lb-close{top:var(--sp-4);right:var(--sp-4)}
.lb-nav{top:50%;transform:translateY(-50%)}
.lb-prev{left:var(--sp-4)}
.lb-next{right:var(--sp-4)}
.lb-count{position:absolute;bottom:var(--sp-4);left:50%;transform:translateX(-50%);color:#fff;font:600 11.5px/1.4 var(--font-body);letter-spacing:.06em}
@keyframes lbIn{from{opacity:0}to{opacity:1}}
@keyframes lbZoom{from{transform:scale(.96);opacity:0}to{transform:scale(1);opacity:1}}

.empty{margin-top:var(--sp-4);padding:var(--sp-7) var(--sp-4);text-align:center;background:var(--surface);border:1px dashed var(--line-strong);border-radius:var(--r-card)}
.empty[hidden]{display:none}
.empty-sym{margin:0 0 var(--sp-2);font-size:28px;color:var(--ink-3)}
.empty h3{margin-bottom:var(--sp-2)}
.empty p{margin:0 0 var(--sp-4);color:var(--ink-2)}
.btn{display:inline-flex;align-items:center;justify-content:center;height:40px;padding:0 var(--sp-5);border:0;border-radius:var(--r-ctl);background:var(--accent);color:#fff;font:600 14px/1 var(--font-body);cursor:pointer}
.btn:hover{filter:brightness(1.05)}

.ins{display:grid;gap:var(--sp-4)}
.ins-item{display:grid;grid-template-columns:40px 1fr;gap:var(--sp-3);background:var(--surface);border:1px solid var(--line);border-radius:var(--r-card);padding:var(--sp-4) var(--sp-5)}
.ins-no{font:700 20px/1.35 var(--font-display);color:var(--accent-ink)}
.ins-item h3{margin-bottom:var(--sp-2)}
.ins-item p{margin:0 0 var(--sp-3);color:var(--ink-2);font-size:13px}

@media (max-width:1023px){
  .tbl-wrap{border:0;background:transparent;overflow:visible}
  .tbl,.tbl tbody,.tbl tr,.tbl td{display:block;width:100%}
  .tbl thead{display:none}
  .tbl tr.row{margin-bottom:var(--sp-4);padding:var(--sp-4);background:var(--surface);border:1px solid var(--line);border-radius:var(--r-card);box-shadow:var(--sh-sm)}
  .tbl tr.row.is-open{box-shadow:inset 3px 0 0 var(--accent),var(--sh-sm)}
  .tbl td{padding:0 0 var(--sp-3);border:0}
  .tbl td:last-child{padding-bottom:0}
  .tbl td::before{content:attr(data-label);display:block;margin-bottom:var(--sp-1);font:600 11.5px/1.4 var(--font-body);letter-spacing:.06em;color:var(--ink-3)}
  .tbl td[data-label="#"]::before{content:"";display:none}
  .panel-row{margin:-8px 0 var(--sp-4)}
  .panel-row td{padding:0}
  .panel-pad{border:1px solid var(--line);border-radius:var(--r-card)}
  .c-no,.c-sample,.c-rhythm,.c-judge{width:auto}
}

@media print{
  body{background:#fff}
  .filters,.chips,.skip,.exp,.lb,.hero-nums{display:none!important}
  .panel{grid-template-rows:1fr!important}
  .stat,.dist,.tbl-wrap,.ins-item,.dcard,.tl{box-shadow:none;border-color:#ccc}
}

@media (prefers-reduced-motion:reduce){
  *{transition-duration:0s!important;animation-duration:0s!important;scroll-behavior:auto!important}
  .bar-fill{transform:scaleX(1)!important}
}
"""


def _js() -> str:
    return """
(function(){
  var rows=[].slice.call(document.querySelectorAll('tr[data-row]'));
  var total=rows.length;
  var panels={};
  rows.forEach(function(r){panels[r.dataset.id]=document.querySelector('tr[data-panel="'+r.dataset.id+'"]');});
  var sel={type:document.getElementById('f-type'),dur:document.getElementById('f-dur'),auth:document.getElementById('f-auth'),q:document.getElementById('f-q')};
  var chips=document.getElementById('chips');
  var count=document.getElementById('visCount');
  var empty=document.getElementById('emptyState');
  var labels={type:'内容类型',dur:'时长分组',auth:'真实度',q:'搜索'};
  var state={type:'',dur:'',auth:'',q:''};

  function debounce(fn,ms){var t;return function(){var a=arguments;clearTimeout(t);t=setTimeout(function(){fn.apply(null,a);},ms);};}
  function readHash(){var p=new URLSearchParams(location.hash.slice(1));state.type=p.get('type')||'';state.dur=p.get('dur')||'';state.auth=p.get('auth')||'';state.q=p.get('q')||'';}
  function writeHash(){var p=new URLSearchParams();['type','dur','auth','q'].forEach(function(k){if(state[k])p.set(k,state[k]);});try{history.replaceState(null,'','#'+p.toString());}catch(e){/* 被嵌入 srcdoc iframe 时浏览器禁止 replaceState，忽略即可 */}}
  function syncControls(){sel.type.value=state.type;sel.dur.value=state.dur;sel.auth.value=state.auth;sel.q.value=state.q;}
  function esc(s){return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');}
  function renderChips(){
    var h='';
    ['type','dur','auth','q'].forEach(function(k){
      if(!state[k])return;
      h+='<button type="button" class="chip" data-clear="'+k+'" aria-label="移除筛选：'+labels[k]+'='+esc(state[k])+'">'+labels[k]+'：'+esc(state[k])+'<span aria-hidden="true">×</span></button>';
    });
    chips.innerHTML=h;
  }
  function apply(){
    var shown=0;
    rows.forEach(function(r){
      var ok=(!state.type||r.dataset.type===state.type)&&(!state.dur||r.dataset.dur===state.dur)&&(!state.auth||r.dataset.auth===state.auth)&&(!state.q||r.dataset.search.indexOf(state.q)>-1);
      r.hidden=!ok;
      var p=panels[r.dataset.id];
      if(p)p.hidden=!ok;
      if(ok){shown++;r.classList.remove('fade');void r.offsetWidth;r.classList.add('fade');}
    });
    count.textContent='显示 '+shown+' / '+total+' 条';
    empty.hidden=shown>0;
    renderChips();
    writeHash();
  }
  function locate(id){
    var row=document.getElementById('row-'+id);
    if(!row)return;
    if(row.hidden){state={type:'',dur:'',auth:'',q:''};syncControls();apply();}
    row.scrollIntoView({behavior:'smooth',block:'center'});
    row.classList.add('hl');
    row.focus();
    setTimeout(function(){row.classList.remove('hl');},1200);
  }

  sel.type.addEventListener('change',function(){state.type=sel.type.value;apply();});
  sel.dur.addEventListener('change',function(){state.dur=sel.dur.value;apply();});
  sel.auth.addEventListener('change',function(){state.auth=sel.auth.value;apply();});
  sel.q.addEventListener('input',debounce(function(){state.q=sel.q.value.trim().toLowerCase();apply();},200));
  document.getElementById('f-reset').addEventListener('click',function(){state={type:'',dur:'',auth:'',q:''};syncControls();apply();sel.type.focus();});
  document.getElementById('emptyReset').addEventListener('click',function(){state={type:'',dur:'',auth:'',q:''};syncControls();apply();sel.type.focus();});

  var lb=document.getElementById('lightbox');
  var lbImg=document.getElementById('lbImg');
  var lbCount=document.getElementById('lbCount');
  var lbGroup=[];var lbIdx=0;var lbReturn=null;
  function showFrame(){
    var b=lbGroup[lbIdx];
    if(!b)return;
    var img=b.querySelector('img');
    lbImg.src=img.src;
    lbImg.alt=img.alt||'关键帧';
    lbCount.textContent=(lbIdx+1)+' / '+lbGroup.length;
  }
  function openLightbox(btn){
    lbGroup=[].slice.call(document.querySelectorAll('.kf[data-group="'+btn.dataset.group+'"]'));
    lbIdx=lbGroup.indexOf(btn);
    lbReturn=btn;
    lb.hidden=false;
    document.body.style.overflow='hidden';
    showFrame();
    document.getElementById('lbClose').focus();
  }
  function closeLightbox(){
    lb.hidden=true;
    document.body.style.overflow='';
    if(lbReturn)lbReturn.focus();
  }
  function step(d){
    if(!lbGroup.length)return;
    lbIdx=(lbIdx+d+lbGroup.length)%lbGroup.length;
    showFrame();
  }
  document.getElementById('lbClose').addEventListener('click',closeLightbox);
  document.getElementById('lbPrev').addEventListener('click',function(){step(-1);});
  document.getElementById('lbNext').addEventListener('click',function(){step(1);});
  lb.addEventListener('click',function(e){if(e.target===lb)closeLightbox();});

  document.addEventListener('click',function(e){
    var exp=e.target.closest('.exp');
    if(exp){
      var id=exp.dataset.id;
      var panel=document.getElementById('p-'+id);
      var open=panel.dataset.open==='true';
      panel.dataset.open=open?'false':'true';
      exp.setAttribute('aria-expanded',open?'false':'true');
      var row=document.getElementById('row-'+id);
      if(row)row.classList.toggle('is-open',!open);
      return;
    }
    var chip=e.target.closest('.chip');
    if(chip){state[chip.dataset.clear]='';syncControls();apply();sel.type.focus();return;}
    var kf=e.target.closest('.kf');
    if(kf){openLightbox(kf);return;}
    var loc=e.target.closest('[data-target]');
    if(loc){locate(loc.dataset.target);return;}
  });

  document.addEventListener('keydown',function(e){
    if(lb.hidden)return;
    if(e.key==='Escape'){closeLightbox();return;}
    if(e.key==='ArrowRight'){step(1);return;}
    if(e.key==='ArrowLeft'){step(-1);return;}
  });

  var bars=[].slice.call(document.querySelectorAll('.bar-svg'));
  if('IntersectionObserver' in window){
    var io=new IntersectionObserver(function(entries){
      entries.forEach(function(en){
        if(en.isIntersecting){en.target.classList.add('in');io.unobserve(en.target);}
      });
    },{threshold:0.4});
    bars.forEach(function(b){io.observe(b);});
  }else{
    bars.forEach(function(b){b.classList.add('in');});
  }

  readHash();
  syncControls();
  apply();
})();
"""


def _badge(val: str) -> str:
    v = str(val or "")
    if "真实" in v and "警示" not in v:
        cls, sym = "b-ok", "●"
    elif "AI" in v or "警示" in v or "禁止" in v:
        cls, sym = "b-danger", "▲"
    elif "录屏" in v or "争议" in v or "混合" in v:
        cls, sym = "b-info", "◆"
    else:
        cls, sym = "b-muted", "○"
    return (
        f'<span class="badge {cls}"><span class="badge-sym" aria-hidden="true">{sym}</span>'
        f"{_esc(v)}</span>"
    )


def _bar_rows(dist: dict[str, int], total: int, token: str = "accent") -> str:
    if not dist or total <= 0:
        return '<p class="muted">暂无数据</p>'
    items = sorted(dist.items(), key=lambda x: x[1], reverse=True)
    out = []
    for label, cnt in items:
        pct = cnt * 100 / total
        w = max(pct, 1.5)
        out.append(
            '<div class="bar-row">'
            f'<span class="bar-label" title="{_esc(label)}">{_esc(label)}</span>'
            '<svg class="bar-svg" viewBox="0 0 100 28" preserveAspectRatio="none" role="img" '
            f'aria-label="{_esc(label)} {cnt} 条，占 {pct:.1f}%">'
            '<rect class="bar-track" x="0" y="0" width="100" height="28" rx="14"></rect>'
            f'<rect class="bar-fill bar-{token}" x="0" y="0" width="{w:.2f}" height="28" rx="14">'
            f"<title>{_esc(label)}：{cnt} 条（{pct:.1f}%）</title></rect></svg>"
            f'<span class="bar-val num">{cnt} · {pct:.1f}%</span>'
            "</div>"
        )
    return "".join(out)


def _top_concl(dist: dict[str, int], total: int, prefix: str = "样本以") -> str:
    if not dist or total <= 0:
        return "暂无数据"
    top = max(dist.values())
    leaders = [k for k, v in dist.items() if v == top]
    if len(leaders) > 1:
        names = "、".join(f"「{k}」" for k in leaders[:3])
        more = f" 等 {len(leaders)} 类" if len(leaders) > 3 else ""
        return f"{names}{more}各 {top} 条（{top * 100 / total:.0f}%），分布均匀"
    return f"{prefix}「{leaders[0]}」为主（{top} 条，{top * 100 / total:.0f}%）"


def _stat(label: str, value: Any, unit: str = "", note: str = "") -> str:
    unit_html = f"<small>{_esc(unit)}</small>" if unit else ""
    note_html = f'<p class="stat-note">{_esc(note)}</p>' if note else ""
    return (
        f'<div class="stat"><p class="stat-lbl">{_esc(label)}</p>'
        f'<p class="stat-val num">{_esc(value)}{unit_html}</p>{note_html}</div>'
    )


def _dist_card(title: str, concl: str, dist: dict[str, int], total: int, token: str) -> str:
    return (
        f'<section class="dist"><h3>{_esc(title)}</h3>'
        f'<p class="dist-concl">{_esc(concl)}</p>'
        f"{_bar_rows(dist, total, token)}</section>"
    )


def _timeline(v: dict[str, Any]) -> str:
    ev = v.get("evidence") or []
    dur = float(v.get("duration_sec") or 0)
    if not ev or dur <= 0:
        return ""
    segs = []
    for e in ev:
        try:
            s = float(e.get("start") or 0)
            t = float(e.get("end") or 0)
        except (TypeError, ValueError):
            continue
        if t <= s:
            continue
        left = max(0.0, min(100.0, s / dur * 100))
        width = max(0.3, min(100.0 - left, (t - s) / dur * 100))
        tip = f"{_esc(e.get('text'))}（{s:.1f}–{t:.1f}s）"
        segs.append(
            f'<span class="tl-seg" style="left:{left:.2f}%;width:{width:.2f}%" title="{tip}"></span>'
        )
    if not segs:
        return ""
    return (
        '<div class="tl"><div class="tl-head"><h4>证据时间轴</h4>'
        f'<span class="muted num">{len(segs)} 段 · 共 {dur:.0f}s</span></div>'
        f'<div class="tl-track" role="img" aria-label="证据时间轴，共 {len(segs)} 段">{"".join(segs)}</div>'
        f'<div class="tl-scale"><span>0s</span><span>{dur / 2:.0f}s</span><span>{dur:.0f}s</span></div>'
        "</div>"
    )


def _keyframes(v: dict[str, Any]) -> str:
    thumbs = v.get("thumbs_b64") or []
    if not thumbs:
        return ""
    vid = _esc(v.get("video_id"))
    items = []
    for i, src in enumerate(thumbs):
        items.append(
            f'<button type="button" class="kf" data-group="{vid}" aria-label="放大关键帧 {i + 1}">'
            f'<img src="{src}" width="160" height="90" loading="lazy" decoding="async" '
            f'alt="关键帧 {i + 1}"></button>'
        )
    total = int(v.get("keyframes_total") or len(thumbs))
    more = total - len(thumbs)
    if more > 0:
        items.append(f'<span class="kf-more">+{more} 帧</span>')
    return f'<div class="kfs">{"".join(items)}</div>'


def _dcard(title: str, pairs: list[tuple[str, Any]]) -> str:
    body = "".join(
        f"<p><b>{_esc(k)}</b>：{_esc(val)}</p>" for k, val in pairs if str(val or "").strip()
    )
    return f'<div class="dcard"><h4>{_esc(title)}</h4>{body or _EMPTY}</div>'


def _detail_panel(v: dict[str, Any]) -> str:
    m = v.get("metrics") or {}
    metrics_txt = " · ".join(
        f"{k} {m.get(k)}" for k in ("likes", "comments", "shares", "plays") if m.get(k) is not None
    )
    shot_txt = (
        f"{v.get('shot_count')} 镜 / ASL {v.get('avg_shot_duration_sec')}s"
        if v.get("shot_count")
        else "待测"
    )
    cards = [
        _dcard("叙事结构", [
            ("钩子类型", v.get("hook_type")),
            ("0–3s 钩子", v.get("hook_0_3s")),
            ("人物出场", v.get("character_intro")),
            ("情绪曲线", v.get("emotional_arc")),
            ("结尾", v.get("ending")),
        ]),
        _dcard("视听语言", [
            ("镜头语言", v.get("shot_language")),
            ("节奏", v.get("pacing")),
            ("采访方式", v.get("interview_style")),
            ("切镜", shot_txt),
            ("最长 / 最短镜", f"{v.get('max_shot_sec')}s / {v.get('min_shot_sec')}s"),
        ]),
        _dcard("转化设计", [
            ("互动", v.get("interaction")),
            ("CTA", v.get("cta")),
            ("结尾字幕", v.get("ocr_ending")),
            ("剪辑要点", v.get("editing_takeaways")),
        ]),
        _dcard("事实与缺口", [
            ("文本来源", v.get("text_source")),
            ("置信度", v.get("confidence")),
            ("合规警示", v.get("compliance_warning")),
            ("公开互动", metrics_txt),
        ]),
    ]
    reuse = _dcard("复用建议", [
        ("可复用规律", v.get("reusable_pattern_hint")),
        ("扬帆适配", v.get("yangfan_adaptation")),
    ])
    tags = "".join(f'<span class="tag">{_esc(t)}</span>' for t in (v.get("tags") or [])[:12])
    tags_block = f'<div class="dcard"><h4>标签</h4>{tags or _EMPTY}</div>'
    return (
        '<div class="panel-pad">'
        f'<div class="dgrid">{"".join(cards)}</div>'
        f"{_timeline(v)}"
        f"{_keyframes(v)}"
        f'<div class="dgrid">{reuse}{tags_block}</div>'
        "</div>"
    )


def _row(v: dict[str, Any], idx: int) -> str:
    vid = _esc(v.get("video_id"))
    title = _esc(v.get("title") or "（无标题）")
    sub_parts = [str(v.get("orientation") or ""), str(v.get("project_type") or "")]
    if v.get("fps"):
        sub_parts.append(f"{v.get('fps')}fps")
    sub = " · ".join(_esc(x) for x in sub_parts if x and x != "待判断")
    dur = f"{float(v.get('duration_sec') or 0):.0f}s"
    bucket_short = _esc(str(v.get("bucket") or "").split("（")[0])
    shot = (
        f"切镜 {v.get('shot_count')} · ASL {v.get('avg_shot_duration_sec')}s"
        if v.get("shot_count")
        else "切镜待测"
    )
    hook = _esc(v.get("hook_0_3s") or v.get("ocr_hook") or "")
    hint = str(v.get("reusable_pattern_hint") or v.get("interaction") or "").strip()
    points = [x.strip() for x in hint.replace("；", "。").split("。") if x.strip()][:3]
    points_html = "".join(f"<li>{_esc(p)}</li>" for p in points)
    tags = "".join(f'<span class="tag">{_esc(t)}</span>' for t in (v.get("tags") or [])[:4])
    search_blob = " ".join([
        str(v.get("video_id") or ""), str(v.get("title") or ""), str(v.get("hook_0_3s") or ""),
        str(v.get("reusable_pattern_hint") or ""), " ".join(str(t) for t in (v.get("tags") or [])),
    ]).lower()

    return (
        f'<tr class="row" id="row-{vid}" data-row data-id="{vid}" '
        f'data-type="{_esc(v.get("content_type"))}" data-dur="{_esc(v.get("bucket"))}" '
        f'data-auth="{_esc(v.get("authenticity"))}" data-search="{_esc(search_blob)}" tabindex="-1">'
        f'<td data-label="#"><button type="button" class="exp" data-id="{vid}" '
        f'aria-expanded="false" aria-controls="p-{vid}" aria-label="展开样本 {idx} 的详情">›</button>'
        f'<p class="t-sub num">{idx}</p></td>'
        f'<td data-label="样本"><p class="t-title">{title}</p>'
        f'<p class="t-sub">{sub}</p>'
        f'<p class="t-sub2 num">{dur} · {bucket_short}</p></td>'
        f'<td data-label="节奏"><p class="t-main">{_esc(shot)}</p>'
        f'<p class="t-sub2">{_esc(v.get("pacing") or "—")}</p></td>'
        f'<td data-label="判定">{_badge(str(v.get("authenticity") or "待判断"))}'
        f'<p class="t-sub2">{_esc(v.get("g06_pattern_match") or "—")}</p>'
        f'<p class="t-sub2">{_esc(v.get("hook_type") or "—")}</p></td>'
        f'<td data-label="钩子与规律"><p class="quote">{hook or "—"}</p>'
        f'<ul class="points">{points_html or "<li>待人工分析</li>"}</ul>{tags}</td>'
        "</tr>"
        f'<tr class="panel-row" data-panel="{vid}"><td colspan="5">'
        f'<div class="panel" id="p-{vid}" data-open="false"><div class="panel-inner">'
        f"{_detail_panel(v)}</div></div></td></tr>"
    )


def _options(values: list[str]) -> str:
    seen: Counter[str] = Counter(v for v in values if v)
    out = ['<option value="">全部</option>']
    for k, _ in seen.most_common():
        out.append(f'<option value="{_esc(k)}">{_esc(k)}</option>')
    return "".join(out)


def render_html(summary: dict[str, Any], action_panel: str = "") -> str:
    vids = summary.get("ranked_videos") or []
    total = max(int(summary.get("total_cards") or len(vids)), 1)
    insights = summary.get("yangfan_insights") or []
    real = int(summary.get("real_footage_count") or 0)
    warn = int(summary.get("ai_or_warning_count") or 0)
    asl = summary.get("avg_shot_duration_overall")
    golden = int(summary.get("golden_90s_count") or 0)
    with_shots = int(summary.get("cards_with_shots") or 0)

    ct_dist = Counter(str(v.get("content_type") or "待判断") for v in vids)
    dur_dist = dict(summary.get("duration_buckets") or {})
    auth_dist = dict(summary.get("authenticity_dist") or {})

    hero_concl = insights[0]["title"] if insights else "样本量不足，暂无稳定规律"
    hero_nums = (
        f'<div class="hero-num"><b class="num">{len(vids)}</b><span>样本</span></div>'
        f'<div class="hero-num"><b class="num">{real}</b><span>真实实拍</span></div>'
        f'<div class="hero-num"><b class="num">{_esc(asl if asl else "—")}</b><span>平均镜长</span></div>'
    )

    stats = "".join([
        _stat("总样本量", len(vids), "条"),
        _stat("真实实拍", real, "条", f"占 {real * 100 / total:.0f}%"),
        _stat("AI 或警示", warn, "条", "仅作红线对照，不复用"),
        _stat("黄金 90s 区间", golden, "条", "36–105s 故事片"),
        _stat("实测切镜", with_shots, "条", "PySceneDetect"),
        _stat("平均单镜时长", asl if asl else "—", "秒" if asl else "", "ASL"),
    ])

    dists = "".join([
        _dist_card("内容类型", _top_concl(dict(ct_dist), total), dict(ct_dist), total, "accent"),
        _dist_card("时长分组", _top_concl(dur_dist, total), dur_dist, total, "info"),
        _dist_card("真实度", _top_concl(auth_dist, total, prefix="判定以"), auth_dist, total, "ok"),
    ])

    rows_html = "".join(_row(v, i + 1) for i, v in enumerate(vids))
    filters = (
        '<div class="filters">'
        f'<div class="f-item"><label for="f-type">内容类型</label>'
        f'<select id="f-type">{_options([str(v.get("content_type") or "") for v in vids])}</select></div>'
        f'<div class="f-item"><label for="f-dur">时长分组</label>'
        f'<select id="f-dur">{_options([str(v.get("bucket") or "") for v in vids])}</select></div>'
        f'<div class="f-item"><label for="f-auth">真实度</label>'
        f'<select id="f-auth">{_options([str(v.get("authenticity") or "") for v in vids])}</select></div>'
        '<div class="f-item"><label for="f-q">搜索</label>'
        '<input id="f-q" type="search" placeholder="标题 / 钩子 / 规律 / 标签"></div>'
        '<div class="f-meta"><span id="visCount" class="num" aria-live="polite">'
        f"显示 {len(vids)} / {len(vids)} 条</span>"
        '<button type="button" class="link" id="f-reset">清除全部</button></div>'
        "</div>"
        '<div class="chips" id="chips"></div>'
    )

    empty_state = (
        '<div class="empty" id="emptyState" hidden>'
        '<p class="empty-sym" aria-hidden="true">○</p>'
        "<h3>没有匹配的样本</h3>"
        "<p>当前筛选组合下没有结果，试试放宽条件。</p>"
        '<button type="button" class="btn" id="emptyReset">清除筛选</button>'
        "</div>"
    )

    def first_id(pred) -> str:
        for v in vids:
            if pred(v):
                return str(v.get("video_id") or "")
        return ""

    targets = [
        first_id(lambda v: True),
        first_id(lambda v: "36-105s" in str(v.get("bucket") or "")),
        first_id(lambda v: "AI" in str(v.get("authenticity") or "") or "警示" in str(v.get("authenticity") or "")),
        first_id(lambda v: str(v.get("compliance_warning") or "").strip()),
    ]
    ins_items = []
    for i, ins in enumerate(insights):
        tid = targets[i] if i < len(targets) else ""
        btn = (
            f'<button type="button" class="link" data-target="{_esc(tid)}">查看相关样本</button>'
            if tid
            else ""
        )
        ins_items.append(
            f'<div class="ins-item"><div class="ins-no num">{i + 1:02d}</div><div>'
            f'<h3>{_esc(ins.get("title"))}</h3><p>{_esc(ins.get("detail"))}</p>{btn}</div></div>'
        )
    insights_html = f'<div class="ins">{"".join(ins_items)}</div>' if ins_items else '<p class="muted">暂无建议</p>'

    lightbox = (
        '<div class="lb" id="lightbox" hidden role="dialog" aria-modal="true" aria-label="关键帧预览">'
        '<button type="button" class="lb-close" id="lbClose" aria-label="关闭预览">×</button>'
        '<button type="button" class="lb-nav lb-prev" id="lbPrev" aria-label="上一帧">‹</button>'
        '<img id="lbImg" alt="">'
        '<button type="button" class="lb-nav lb-next" id="lbNext" aria-label="下一帧">›</button>'
        '<div class="lb-count num" id="lbCount"></div>'
        "</div>"
    )

    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>G06 公益短视频拆解聚合看板</title>"
        f"<style>{_css()}</style></head><body>"
        '<a class="skip" href="#sec-03">跳到样本明细</a>'
        '<div class="wrap">'
        f"{action_panel}"
        '<header class="hero"><div class="hero-lead">'
        "<h1>G06 公益短视频拆解聚合看板</h1>"
        f'<p class="hero-concl">{_esc(hero_concl)}</p>'
        f'<p class="hero-meta">生成时间 {_esc(summary.get("generated_at"))}</p>'
        f"</div><div class=\"hero-nums\">{hero_nums}</div></header>"
        '<section class="sec" id="sec-01"><div class="sec-head">'
        '<span class="sec-no">01</span><h2>概览</h2>'
        f'<p class="sec-concl">共 {len(vids)} 条样本，其中 {real} 条真实实拍、{warn} 条 AI 或警示对照。</p>'
        f"</div><div class=\"stats\">{stats}</div></section>"
        '<section class="sec" id="sec-02"><div class="sec-head">'
        '<span class="sec-no">02</span><h2>分布</h2>'
        '<p class="sec-concl">数值直接标在图上，先看结论再看明细。</p>'
        f"</div><div class=\"dists\">{dists}</div></section>"
        '<section class="sec" id="sec-03"><div class="sec-head">'
        '<span class="sec-no">03</span><h2>样本明细</h2>'
        '<p class="sec-concl">点击行首按钮展开叙事结构、证据时间轴与关键帧。</p>'
        "</div>"
        f"{filters}"
        '<div class="tbl-wrap"><table class="tbl">'
        f'<caption class="sr-only">拆解样本明细，共 {len(vids)} 条</caption>'
        "<thead><tr>"
        '<th scope="col" class="c-no">#</th>'
        '<th scope="col" class="c-sample">样本</th>'
        '<th scope="col" class="c-rhythm">节奏</th>'
        '<th scope="col" class="c-judge">判定</th>'
        '<th scope="col">0–3s 钩子与可复用规律</th>'
        "</tr></thead>"
        f"<tbody>{rows_html}</tbody></table></div>"
        f"{empty_state}"
        "</section>"
        '<section class="sec" id="sec-04"><div class="sec-head">'
        '<span class="sec-no">04</span><h2>复用建议</h2>'
        '<p class="sec-concl">可学结构与节奏，不学具体人物与情节。</p>'
        f"</div>{insights_html}</section>"
        "</div>"
        f"{lightbox}"
        f"<script>{_js()}</script>"
        "</body></html>"
    )


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="聚合拆解卡并生成可视化报告")
    parser.add_argument("--cards-dir", default=str(CARDS_DIR))
    parser.add_argument("--out-dir", default=str(ROOT / "analysis" / "reports"))
    args = parser.parse_args()

    cards_dir = Path(args.cards_dir)
    cards = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(cards_dir.glob("*.json"))]
    summary = aggregate(cards, cards_dir=cards_dir, embed_thumbs=True)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    (out_dir / "pattern_candidates.json").write_text(
        json.dumps(strip_heavy_fields(summary), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "breakdown_report.md").write_text(render_md(summary), encoding="utf-8")
    (out_dir / "breakdown_report.html").write_text(render_html(summary), encoding="utf-8")
    print(f"已汇总 {len(cards)} 张拆解卡 -> {out_dir}")


if __name__ == "__main__":
    main()
