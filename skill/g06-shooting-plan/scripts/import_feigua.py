import argparse
import csv
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT / "candidates_feigua.csv"
FIELDS = ["url", "title", "author", "likes", "comments", "shares",
          "publish_date", "duration", "description"]
VIDEO_ID_RE = re.compile(r"/video/(\d+)")
URL_RE = re.compile(r"https?://[^\s，。！？、；：）】》\"'`]+")

COLUMN_ALIASES = {
    "url": ["视频链接", "分享链接", "视频地址", "链接", "url"],
    "title": ["视频标题", "标题", "作品标题"],
    "author": ["播主昵称", "作者", "账号", "达人昵称", "博主昵称"],
    "description": ["视频标签", "标签", "描述", "简介"],
    "likes": ["点赞", "点赞数", "赞"],
    "comments": ["评论", "评论数"],
    "shares": ["分享", "转发", "分享数", "转发数"],
    "publish_date": ["发布时间", "发布日期", "日期"],
    "duration": ["视频时长", "时长"],
    "extra_tags": ["热词", "关键词"],
    "fans": ["播主粉丝数", "粉丝数"],
    "spread": ["传播指数", "热度指数"],
}


def log(msg):
    print(msg, flush=True)


def pick_column(columns, key):
    aliases = COLUMN_ALIASES[key]
    for alias in aliases:
        for col in columns:
            if str(col).strip() == alias:
                return col
    for alias in aliases:
        for col in columns:
            if alias in str(col):
                return col
    return None


def parse_int(value):
    if value is None:
        return ""
    s = str(value).strip().replace(",", "").replace("+", "")
    if not s or s.lower() == "nan":
        return ""
    m = re.match(r"^(\d+(?:\.\d+)?)", s)
    if not m:
        return ""
    return str(int(float(m.group(1))))


def parse_duration(value):
    if value is None:
        return ""
    s = str(value).strip()
    if not s or s.lower() == "nan":
        return ""
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return str(int(float(s)))
    minutes = re.search(r"(\d+)\s*分", s)
    seconds = re.search(r"(\d+)\s*秒", s)
    total = 0
    if minutes:
        total += int(minutes.group(1)) * 60
    if seconds:
        total += int(seconds.group(1))
    return str(total) if total else ""


def parse_date(value):
    if value is None:
        return ""
    s = str(value).strip()
    if not s or s.lower() == "nan":
        return ""
    return s.split(" ")[0].replace("/", "-")


def video_id_of(url):
    m = VIDEO_ID_RE.search(url or "")
    return m.group(1) if m else (url or "")


def extract_douyin_url(value):
    for raw in URL_RE.findall(str(value or "")):
        raw = raw.strip("`").rstrip(".,;!?)]}")
        host = (urlparse(raw).hostname or "").lower()
        if host == "douyin.com" or host.endswith(".douyin.com"):
            return raw
    return ""


def convert_xls_with_excel(path):
    out = Path(tempfile.gettempdir()) / "g06-feigua" / (path.stem[:50] + ".xlsx")
    out.parent.mkdir(parents=True, exist_ok=True)
    ps1 = out.parent / "convert.ps1"
    ps1.write_text(
        "$ErrorActionPreference='Stop'\n"
        f"$src='{str(path).replace(chr(39), chr(39)*2)}'\n"
        f"$out='{str(out).replace(chr(39), chr(39)*2)}'\n"
        "$excel=New-Object -ComObject Excel.Application\n"
        "$excel.Visible=$false\n"
        "$excel.DisplayAlerts=$false\n"
        "$wb=$excel.Workbooks.Open($src,0,$true)\n"
        "$wb.SaveAs($out,51)\n"
        "$wb.Close($false)\n"
        "$excel.Quit()\n",
        encoding="utf-8-sig",
    )
    p = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps1)],
        capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    if p.returncode != 0 or not out.exists():
        raise RuntimeError("xls 转换失败，请用 Excel 另存为 .xlsx 后重试。" + (p.stderr or "")[:300])
    return out


def load_table(path, sheet=None):
    import pandas as pd
    if path.suffix.lower() == ".xls":
        try:
            pd.read_excel(path, nrows=1)
        except Exception:
            path = convert_xls_with_excel(path)
    kwargs = {"nrows": 5}
    if sheet:
        kwargs["sheet_name"] = sheet
    df = pd.read_excel(path, **kwargs)
    columns = list(df.columns)
    full = pd.read_excel(path, sheet_name=sheet) if sheet else pd.read_excel(path)
    return full, columns


def main():
    parser = argparse.ArgumentParser(description="导入飞瓜视频数据表为候选 CSV")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", default=str(DEFAULT_OUT))
    parser.add_argument("--sheet", default=None)
    parser.add_argument("--max-rows", type=int, default=2000)
    parser.add_argument("--min-likes", type=int, default=0)
    args = parser.parse_args()

    src = Path(args.input)
    if not src.exists():
        log(f"找不到文件：{src}")
        sys.exit(1)

    try:
        df, columns = load_table(src, args.sheet)
    except Exception as e:
        log(f"读取失败：{type(e).__name__}: {e}")
        sys.exit(1)

    mapping = {key: pick_column(columns, key) for key in
               ["url", "title", "author", "description", "likes", "comments",
                "shares", "publish_date", "duration", "extra_tags", "fans", "spread"]}
    log("列映射：")
    for k, v in mapping.items():
        if v:
            log(f"  {k} <- {v}")

    if not mapping["url"]:
        log("没有找到视频链接列（视频链接/分享链接）。这个表无法直接下载。")
        sys.exit(1)

    existing_urls = set()
    existing_ids = set()
    out_path = Path(args.output)
    if out_path.exists():
        with open(out_path, "r", encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                u = (row.get("url") or "").strip()
                if u:
                    existing_urls.add(u)
                    existing_ids.add(video_id_of(u))

    rows = []
    skipped_no_url = 0
    skipped_dup = 0
    skipped_low = 0
    for _, r in df.iterrows():
        url = extract_douyin_url(r.get(mapping["url"]))
        if not url:
            skipped_no_url += 1
            continue
        vid = video_id_of(url)
        if url in existing_urls or vid in existing_ids:
            skipped_dup += 1
            continue
        likes = parse_int(r.get(mapping["likes"])) if mapping["likes"] else ""
        if args.min_likes and likes and int(likes) < args.min_likes:
            skipped_low += 1
            continue
        title = str(r.get(mapping["title"]) or "").replace("\n", " ").strip()
        author = str(r.get(mapping["author"]) or "").strip()
        desc_parts = []
        for key in ("description", "extra_tags"):
            if mapping[key]:
                val = str(r.get(mapping[key]) or "").replace("\n", " ").strip()
                if val and val.lower() != "nan":
                    desc_parts.append(val)
        row = {
            "url": url,
            "title": title[:200],
            "author": author[:80],
            "likes": likes,
            "comments": parse_int(r.get(mapping["comments"])) if mapping["comments"] else "",
            "shares": parse_int(r.get(mapping["shares"])) if mapping["shares"] else "",
            "publish_date": parse_date(r.get(mapping["publish_date"])) if mapping["publish_date"] else "",
            "duration": parse_duration(r.get(mapping["duration"])) if mapping["duration"] else "",
            "description": " | ".join(desc_parts)[:300],
        }
        rows.append(row)
        existing_urls.add(url)
        existing_ids.add(vid)
        if len(rows) >= args.max_rows:
            break

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    log(f"\n导入完成：{len(rows)} 条")
    log(f"跳过：重复 {skipped_dup}，无抖音链接 {skipped_no_url}，低点赞 {skipped_low}")
    log(f"输出：{out_path}")
    log(f"下一步：python screen_and_fetch.py --input {out_path.name} --limit 20")


if __name__ == "__main__":
    main()
