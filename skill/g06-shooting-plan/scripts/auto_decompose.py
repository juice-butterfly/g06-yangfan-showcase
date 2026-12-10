#!/usr/bin/env python3
"""
G06 爆款公益视频「准自动抓取 + 全自动拆解分析」统一总控脚本 (auto_decompose.py)

完整保留两条合规采集路径（按机构预算自由切换）：
  - 路径 A（--csv <飞瓜/蝉妈妈导出的 .csv 或 .xlsx>）：
      适用：批量筛近期高赞公益爆款，自带点赞/评论/转发指标；需飞瓜/蝉妈妈付费会员。
      链路：import_feigua → screen_and_fetch 公益相关性打分 → 增量去重 → run_batch 抓取拆解
            → enrich_cards（有 ARK_API_KEY 自动调豆包视觉，无 Key 自动导出 Prompt）→ aggregate_patterns 出看板。
  - 路径 B（--links <links.txt>）：
      适用：零费用日常积累，机构剪辑师刷到好片 2 秒复制分享链接粘贴进 links.txt（或定时跑）。
      链路：读取链接 → 增量去重 → run_batch 抓取拆解（dydl.mjs v2 自动补抓公开点赞指标）
            → enrich_cards → aggregate_patterns 出看板。
  - 本地重跑模式（--local-dir <视频目录>）：
      适用：对已落盘的 .mp4 文件执行 v2 切镜/转写/OCR 升级拆解，不联网下载。
"""
import argparse
import csv
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CARDS_DIR = ROOT / "cards"
VIDEO_ID_RE = re.compile(r"/video/(\d{15,22})")
URL_RE = re.compile(r"https?://[^\s，。！？、；：）】》\"'`]+")


def run_step(title: str, cmd: list[str], dry_run: bool = False) -> None:
    print(f"\n>>> [{title}]", flush=True)
    print("    CMD:", " ".join(cmd), flush=True)
    if dry_run:
        print("    (dry-run 模式：跳过实际执行)", flush=True)
        return
    p = subprocess.run(cmd, cwd=str(ROOT))
    if p.returncode != 0:
        raise RuntimeError(f"步骤「{title}」失败，退出码 {p.returncode}")


def existing_card_ids() -> set[str]:
    if not CARDS_DIR.exists():
        return set()
    return {p.stem for p in CARDS_DIR.glob("*.json")}


def filter_incremental_links(urls: list[str], force: bool) -> tuple[list[str], int]:
    if force:
        return urls, 0
    done = existing_card_ids()
    kept = []
    skipped = 0
    for u in urls:
        m = VIDEO_ID_RE.search(u)
        if m and m.group(1) in done:
            skipped += 1
            continue
        kept.append(u)
    return kept, skipped


def resolve_enrich_provider(pref: str) -> str:
    if pref != "auto":
        return pref
    if os.environ.get("ARK_API_KEY", "").strip():
        return "doubao"
    if os.environ.get("OPENAI_API_KEY", "").strip():
        return "openai"
    if os.environ.get("GEMINI_API_KEY", "").strip():
        return "gemini"
    return "export"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="G06 爆款视频双路径总控（路径 A 飞瓜/蝉妈妈导出表 | 路径 B 零成本链接清单 | 本地目录）"
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--csv", help="路径 A（付费数据平台）：飞瓜/蝉妈妈导出的 .csv 或 .xlsx 文件")
    src.add_argument("--links", help="路径 B（零费用日常积累）：每行一条抖音分享链接的 txt 文件")
    src.add_argument("--local-dir", help="本地重跑模式：直接对本地 mp4 目录跑 v2 拆解")

    parser.add_argument("--limit", type=int, default=15, help="单次最多处理的视频条数（默认 15）")
    parser.add_argument("--min-score", type=float, default=20.0, help="路径 A 公益相关性最低筛选分（默认 20）")
    parser.add_argument("--asr-engine", default="auto", choices=["auto", "faster-whisper", "whisper"])
    parser.add_argument("--ocr-engine", default="auto", choices=["auto", "rapidocr", "windows"])
    parser.add_argument("--enrich", default="auto", choices=["auto", "doubao", "openai", "gemini", "export", "skip"])
    parser.add_argument("--force", action="store_true", help="强制重跑已存在拆解卡的视频")
    parser.add_argument("--dry-run", action="store_true", help="仅打印将执行的完整链路，不实际下载或调用模型")
    args = parser.parse_args()

    py = sys.executable

    if args.csv:
        src_path = Path(args.csv).resolve()
        if not src_path.exists():
            print(f"找不到路径 A 输入文件：{src_path}")
            sys.exit(1)
        print("=== 启动路径 A：第三方数据平台导出表（飞瓜/蝉妈妈，需会员）→ 自动筛选 + 拆解 ===")
        candidates_csv = ROOT / "candidates_feigua.csv"
        run_step(
            "A1. 清洗标准化飞瓜/蝉妈妈导出表",
            [py, str(ROOT / "import_feigua.py"), "--input", str(src_path), "--out", str(candidates_csv)],
            dry_run=args.dry_run,
        )
        run_step(
            "A2. 公益主题相关性打分与筛选",
            [
                py, str(ROOT / "screen_and_fetch.py"),
                "--input", str(candidates_csv),
                "--limit", str(args.limit),
                "--min-score", str(args.min_score),
            ],
            dry_run=args.dry_run,
        )
        selected_csv = ROOT / "selected.csv"
        urls: list[str] = []
        if not args.dry_run and selected_csv.exists():
            with open(selected_csv, "r", encoding="utf-8-sig", newline="") as f:
                urls = [row["url"].strip() for row in csv.DictReader(f) if row.get("url")]
        kept, skipped = filter_incremental_links(urls, args.force)
        print(f"    增量去重：入选 {len(urls)} 条，跳过已拆 {skipped} 条，本次待抓取 {len(kept)} 条。")
        inc_links = ROOT / "_incremental_links.txt"
        if not args.dry_run:
            inc_links.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
        if kept or args.dry_run:
            run_step(
                "A3. 逐条下载（含公开指标）+ PySceneDetect 切镜 + ASR + RapidOCR",
                [
                    py, str(ROOT / "run_batch.py"),
                    "--links", str(inc_links),
                    "--limit", str(args.limit),
                    "--asr-engine", args.asr_engine,
                    "--ocr-engine", args.ocr_engine,
                ],
                dry_run=args.dry_run,
            )

    elif args.links:
        links_path = Path(args.links).resolve()
        if not links_path.exists():
            print(f"找不到路径 B 链接清单：{links_path}")
            sys.exit(1)
        print("=== 启动路径 B：零费用链接清单（剪辑师随手复制链接）→ 自动抓取 + 拆解 ===")
        raw_urls: list[str] = []
        for line in links_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            for u in URL_RE.findall(line):
                u = u.strip("`").rstrip(".,;!?)]}")
                if u not in raw_urls:
                    raw_urls.append(u)
        kept, skipped = filter_incremental_links(raw_urls, args.force)
        print(f"    增量去重：共 {len(raw_urls)} 条，跳过已拆 {skipped} 条，本次待抓取 {len(kept)} 条。")
        inc_links = ROOT / "_incremental_links.txt"
        if not args.dry_run:
            inc_links.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
        if kept or args.dry_run:
            run_step(
                "B1. 逐条下载（dydl.mjs v2 自动抓点赞指标）+ PySceneDetect 切镜 + ASR + RapidOCR",
                [
                    py, str(ROOT / "run_batch.py"),
                    "--links", str(inc_links),
                    "--limit", str(args.limit),
                    "--asr-engine", args.asr_engine,
                    "--ocr-engine", args.ocr_engine,
                ],
                dry_run=args.dry_run,
            )

    elif args.local_dir:
        local_dir = Path(args.local_dir).resolve()
        print(f"=== 启动本地目录重跑模式：{local_dir} ===")
        run_step(
            "L1. 本地视频 PySceneDetect 切镜 + ASR + RapidOCR 升级拆解",
            [
                py, str(ROOT / "run_batch.py"),
                "--local-dir", str(local_dir),
                "--limit", str(args.limit),
                "--asr-engine", args.asr_engine,
                "--ocr-engine", args.ocr_engine,
            ],
            dry_run=args.dry_run,
        )

    if args.enrich != "skip":
        provider = resolve_enrich_provider(args.enrich)
        run_step(
            f"统一后处理 1：多模态视觉填卡（provider={provider}）",
            [py, str(ROOT / "enrich_cards.py"), "--provider", provider],
            dry_run=args.dry_run,
        )

    run_step(
        "统一后处理 2：聚合模式候选并刷新可视化看板",
        [py, str(ROOT / "aggregate_patterns.py")],
        dry_run=args.dry_run,
    )
    print("\n[DONE] 全链路执行完毕。查看看板：research/douyin-decompose/analysis/reports/breakdown_report.html")


if __name__ == "__main__":
    main()
