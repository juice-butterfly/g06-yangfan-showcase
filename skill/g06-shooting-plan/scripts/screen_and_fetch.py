import argparse
import csv
import json
import math
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
URL_RE = re.compile(r"https?://[^\s，。！？、；：）】》\"'`]+")
VIDEO_ID_RE = re.compile(r"/video/(\d+)")
MAX_LIMIT = 20

STRONG = [
    "公益", "助学", "助老", "助困", "困境", "留守", "捐赠", "筹款", "募捐",
    "善款", "救助", "帮扶", "基金会", "志愿者", "大病", "罕见病", "残疾",
    "孤寡", "免费午餐", "希望工程", "一方有难", "八方支援", "助学贷款",
    "支教", "春蕾计划", "贫困生", "贫困学子", "困难学生", "贫困家庭",
]
WEAK = [
    "乡村", "山区", "爱心", "温暖", "好人", "善举", "善良",
    "免费", "一元", "帮助", "困难", "家庭", "孩子", "老人", "正能量",
]
NEGATIVE = [
    "广告", "带货", "课程", "招生", "加盟", "代理", "赚钱", "副业",
    "引流", "私信", "优惠券", "抽奖", "下单", "购买", "链接在", "橱窗",
    "美食", "教程", "穿搭", "发型", "美妆", "耳饰", "好物", "测评",
    "探店", "团购", "促销", "折扣", "同款", "直播",
]
DOC_HINTS = ["纪实", "采访", "当事人", "记录", "现场", "新闻", "纪录片"]
ADAPT_HINTS = ["真实故事改编", "根据真实故事", "改编", "剧情", "短剧"]
AI_HINTS = ["ai生成", "即梦", "可灵", "seko", "ai短片", "ai创作", "sora"]

HEADER_ALIASES = {
    "url": ["url", "link", "链接", "视频链接", "分享链接"],
    "title": ["title", "标题", "视频标题", "作品标题"],
    "author": ["author", "作者", "账号", "博主"],
    "description": ["description", "desc", "描述", "简介", "文案"],
    "likes": ["likes", "点赞", "点赞数", "赞"],
    "comments": ["comments", "评论", "评论数"],
    "shares": ["shares", "转发", "转发数", "分享数"],
    "publish_date": ["publish_date", "发布时间", "日期", "发布日期"],
    "duration": ["duration", "时长", "视频时长"],
}


def log(msg):
    print(msg, flush=True)


def pick(row, key):
    for alias in HEADER_ALIASES[key]:
        for k, v in row.items():
            if k and k.strip().lower() == alias.lower():
                return (v or "").strip()
    return ""


def parse_num(value):
    if value is None:
        return None
    s = str(value).strip().lower().replace(",", "").replace("+", "")
    if not s:
        return None
    mult = 1
    if s.endswith("万") or s.endswith("w"):
        mult, s = 10000, s[:-1]
    elif s.endswith("k"):
        mult, s = 1000, s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None


def parse_date(value):
    if not value:
        return None
    s = str(value).strip().replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y年%m月%d日"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def extract_url(row):
    for key in ("url", "description", "title"):
        val = pick(row, key)
        for raw in URL_RE.findall(val):
            raw = raw.strip("`").rstrip(".,;!?)]}")
            host = (urlparse(raw).hostname or "").lower()
            if host == "douyin.com" or host.endswith(".douyin.com"):
                return raw
    return ""


def video_id_of(url):
    m = VIDEO_ID_RE.search(url)
    return m.group(1) if m else url


def score_row(row, now, require_strong=True):
    title = pick(row, "title")
    desc = pick(row, "description")
    text = f"{title} {desc}".lower()
    reasons = []
    score = 0.0

    strong_hits = [w for w in STRONG if w.lower() in text]
    weak_hits = [w for w in WEAK if w.lower() in text]
    if require_strong and not strong_hits:
        return 0.0, ["未命中强公益关键词，按主题排除"], "待判断"
    if not strong_hits and len(weak_hits) < 2:
        return 0.0, ["公益信号不足（无强关键词，弱关键词少于 2 个），按主题排除"], "待判断"
    if strong_hits:
        add = min(48, 12 * len(strong_hits))
        score += add + 10
        reasons.append(f"强公益关键词 +{add}，相关性基线 +10（{','.join(strong_hits[:5])}）")
    if weak_hits:
        add = min(12, 4 * len(weak_hits))
        score += add
        reasons.append(f"弱相关词 +{add}（{','.join(weak_hits[:5])}）")

    bad = [w for w in NEGATIVE if w.lower() in text]
    if bad:
        sub = min(24, 8 * len(bad))
        score -= sub
        reasons.append(f"商业/生活类词 -{sub}（{','.join(bad[:5])}）")

    likes = parse_num(pick(row, "likes"))
    comments = parse_num(pick(row, "comments"))
    shares = parse_num(pick(row, "shares"))
    if likes is not None:
        add = min(15, math.log10(likes + 1) * 4)
        score += add
        reasons.append(f"点赞 {int(likes)} +{add:.1f}")
    if comments is not None:
        add = min(8, math.log10(comments + 1) * 3)
        score += add
        reasons.append(f"评论 {int(comments)} +{add:.1f}")
    if shares is not None:
        add = min(8, math.log10(shares + 1) * 3)
        score += add
        reasons.append(f"转发 {int(shares)} +{add:.1f}")

    pub = parse_date(pick(row, "publish_date"))
    if pub:
        days = (now - pub).days
        if 0 <= days <= 90:
            score += 10
            reasons.append("90 天内 +10")
        elif 0 <= days <= 180:
            score += 5
            reasons.append("180 天内 +5")

    dur = parse_num(pick(row, "duration"))
    if dur is not None:
        if 30 <= dur <= 180:
            score += 5
            reasons.append("时长 30-180 秒 +5")
        elif dur < 15:
            score -= 5
            reasons.append("时长过短 -5")
        elif dur > 300:
            score -= 5
            reasons.append("时长过长 -5")

    doc_hits = [w for w in DOC_HINTS if w.lower() in text]
    adapt_hits = [w for w in ADAPT_HINTS if w.lower() in text]
    ai_hits = [w for w in AI_HINTS if w.lower() in text]
    if doc_hits and not (ai_hits or adapt_hits):
        score += 10
        reasons.append(f"真实/纪实信号 +10（{','.join(doc_hits[:3])}）")
    elif doc_hits and (ai_hits or adapt_hits):
        reasons.append("有纪实词但同时出现改编/AI信号，不加纪实分")
    if adapt_hits:
        reasons.append(f"改编/剧情信号（{','.join(adapt_hits[:3])}），需人工判断")
    if ai_hits:
        reasons.append(f"AI 生成信号（{','.join(ai_hits[:3])}），需人工判断")

    if re.search(r"#\S+", title) is None and title:
        reasons.append("标题无话题标签，可能是长标题/新闻")

    if ai_hits or adapt_hits:
        content_hint = "AI/改编"
    elif doc_hits:
        content_hint = "真实纪录片"
    else:
        content_hint = "待判断"
    return max(0.0, min(100.0, score)), reasons, content_hint


def read_candidates(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        rows = []
        for row in reader:
            url = extract_url(row)
            if not url:
                continue
            rows.append((row, url, video_id_of(url)))
    return rows


def write_csv(path, rows, fieldnames):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description="在人工候选清单上打分筛选，并可选逐条抓取")
    parser.add_argument("--input", default=str(ROOT / "candidates.csv"))
    parser.add_argument("--limit", type=int, default=MAX_LIMIT)
    parser.add_argument("--min-score", type=float, default=20)
    parser.add_argument("--allow-weak", action="store_true", help="允许仅靠弱关键词入选（默认要求至少一个强公益关键词）")
    parser.add_argument("--min-duration", type=float, default=0, help="最短时长（秒），0 表示不限")
    parser.add_argument("--max-duration", type=float, default=0, help="最长时长（秒），0 表示不限")
    parser.add_argument("--fetch", action="store_true", help="筛选后调用 run_batch.py 逐条抓取")
    parser.add_argument("--sleep", type=float, default=3.0)
    args = parser.parse_args()

    input_path = Path(args.input)
    if not input_path.exists():
        log(f"找不到候选清单：{input_path}")
        log("请先创建 candidates.csv，至少包含 url 列；可参考 candidates.example.csv。")
        sys.exit(1)

    rows = read_candidates(input_path)
    if not rows:
        log("候选清单里没有可识别的抖音链接。")
        sys.exit(1)

    now = datetime.now(timezone.utc)
    scored = []
    seen = set()
    for row, url, vid in rows:
        if vid in seen:
            continue
        seen.add(vid)
        duration = parse_num(pick(row, "duration"))
        if args.max_duration and duration is None:
            score, reasons, hint = 0.0, ["时长未知，无法确认符合上限"], "待判断"
        elif duration is not None and (
            (args.min_duration and duration < args.min_duration) or
            (args.max_duration and duration > args.max_duration)
        ):
            score, reasons, hint = 0.0, [f"时长 {int(duration)}s 不在设定范围"], "待判断"
        else:
            score, reasons, hint = score_row(row, now, require_strong=not args.allow_weak)
        scored.append({
            "url": url,
            "video_id": vid,
            "title": pick(row, "title"),
            "author": pick(row, "author"),
            "likes": pick(row, "likes"),
            "comments": pick(row, "comments"),
            "shares": pick(row, "shares"),
            "publish_date": pick(row, "publish_date"),
            "duration": pick(row, "duration"),
            "score": round(score, 1),
            "content_hint": hint,
            "reasons": "；".join(reasons) if reasons else "无",
        })

    scored.sort(key=lambda x: x["score"], reverse=True)
    selected = [r for r in scored if r["score"] >= args.min_score][: min(args.limit, MAX_LIMIT)]
    rejected = [r for r in scored if r not in selected]

    fields = ["url", "video_id", "title", "author", "likes", "comments", "shares",
              "publish_date", "duration", "score", "content_hint", "reasons"]
    write_csv(ROOT / "selected.csv", selected, fields)
    write_csv(ROOT / "rejected.csv", rejected, fields)

    log(f"候选 {len(scored)} 条，入选 {len(selected)} 条，未入选 {len(rejected)} 条。")
    for i, r in enumerate(selected, 1):
        log(f"[{i}] {r['score']:.1f} 分 | {r['content_hint']} | {r['title'][:50] or r['url']}")
        log(f"    {r['reasons']}")

    if args.fetch and selected:
        links_path = ROOT / "selected_links.txt"
        links_path.write_text("\n".join(r["url"] for r in selected) + "\n", encoding="utf-8")
        log(f"\n开始逐条抓取 {len(selected)} 条...")
        cmd = [sys.executable, str(ROOT / "run_batch.py"), "--links", str(links_path),
               "--limit", str(len(selected)), "--sleep", str(args.sleep)]
        subprocess.run(cmd, cwd=str(ROOT))


if __name__ == "__main__":
    main()
