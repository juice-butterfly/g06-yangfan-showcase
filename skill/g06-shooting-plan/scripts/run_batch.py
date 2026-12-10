#!/usr/bin/env python3
"""
G06 爆款公益视频自动拆解批量管线 (v2 完整版)
升级内容：
  1. 兼容 dydl.mjs v2 输出的真实公开指标（likes/comments/shares/collects）
  2. 接入 PySceneDetect 真实镜头切换检测 + 自动计算平均镜头时长 (ASL) + 强制抓取 0.5s/2.5s 黄金钩子帧
  3. 优先使用 faster-whisper (int8 + VAD) 提升中文转写速度与准确率，自动回退 openai-whisper
  4. 优先使用 RapidOCR 字幕区精准 OCR，自动回退 Windows OCR
  5. 新增 --local-dir 模式，可直接对已下载的 downloads/*.mp4 重跑升级拆解，无需重复下载
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ocr_utils import ocr_frames

ROOT = Path(__file__).resolve().parent
TOOL = ROOT / "tools" / "dydl.mjs"
URL_RE = re.compile(r"https?://[^\s，。！？、；：）】》\"'`]+")
VIDEO_ID_FROM_NAME_RE = re.compile(r"-(\d{15,22})\.mp4$", re.IGNORECASE)
MAX_LINKS = 20


def log(msg: str) -> None:
    print(msg, flush=True)


def run_cmd(cmd: list[str], cwd: Path | None = None, timeout: int = 300):
    return subprocess.run(
        cmd, cwd=str(cwd) if cwd else None, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )


def read_links(path: str | Path, limit: int) -> list[str]:
    links = []
    text = Path(path).read_text(encoding="utf-8")
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for raw in URL_RE.findall(line):
            raw = raw.strip("`").rstrip(".,;!?)]}")
            host = (urlparse(raw).hostname or "").lower()
            if host == "douyin.com" or host.endswith(".douyin.com"):
                if raw not in links:
                    links.append(raw)
    if len(links) > limit:
        log(f"链接数 {len(links)} 超过上限 {limit}，只跑前 {limit} 条。")
        links = links[:limit]
    return links


def download(link: str, timeout: int = 90) -> tuple[dict[str, Any] | None, str]:
    out_dir = ROOT / "downloads"
    out_dir.mkdir(exist_ok=True)
    cmd = ["node", str(TOOL), "--out", str(out_dir), "--timeout", str(timeout * 1000), link]
    p = run_cmd(cmd, cwd=ROOT, timeout=timeout + 120)
    try:
        data = json.loads(p.stdout.strip())
    except Exception:
        return None, (p.stdout + "\n" + p.stderr).strip()
    if not data.get("ok"):
        return None, json.dumps(data, ensure_ascii=False)
    return data, p.stderr.strip()


def srt_ts(sec: float) -> str:
    h = int(sec // 3600)
    m = int(sec % 3600 // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    if ms == 1000:
        s += 1
        ms = 0
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def load_asr_engine(engine_pref: str, model_size: str):
    if engine_pref in ("auto", "faster-whisper"):
        try:
            from faster_whisper import WhisperModel  # type: ignore
            log(f"加载 faster-whisper 模型：{model_size} (CPU int8)")
            return "faster-whisper", WhisperModel(model_size, device="cpu", compute_type="int8")
        except Exception as e:
            if engine_pref == "faster-whisper":
                raise
            log(f"faster-whisper 不可用（{e}），回退到 openai-whisper")
    import whisper  # type: ignore
    log(f"加载 openai-whisper 模型：{model_size}")
    return "whisper", whisper.load_model(model_size)


def transcribe(engine_name: str, model: Any, video: Path, out_dir: Path) -> tuple[list[dict[str, Any]], str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    segments: list[dict[str, Any]] = []
    if engine_name == "faster-whisper":
        seg_iter, _info = model.transcribe(str(video), language="zh", vad_filter=True, beam_size=3)
        for s in seg_iter:
            txt = (s.text or "").strip()
            if txt:
                segments.append({"start": round(float(s.start), 2), "end": round(float(s.end), 2), "text": txt})
        text = " ".join(s["text"] for s in segments).strip()
    else:
        result = model.transcribe(str(video), language="zh", verbose=False)
        segments = [
            {"start": round(float(s["start"]), 2), "end": round(float(s["end"]), 2), "text": s["text"].strip()}
            for s in result.get("segments", [])
            if s.get("text", "").strip()
        ]
        text = result.get("text", "").strip()

    (out_dir / "transcript.json").write_text(
        json.dumps({"video": str(video), "engine": engine_name, "text": text, "segments": segments}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    with open(out_dir / "transcript.srt", "w", encoding="utf-8") as f:
        for i, seg in enumerate(segments, 1):
            f.write(f"{i}\n{srt_ts(seg['start'])} --> {srt_ts(seg['end'])}\n{seg['text']}\n\n")
    return segments, text


def probe(video: Path) -> dict[str, Any]:
    p = run_cmd([
        "ffprobe", "-v", "error",
        "-show_entries", "format=duration,size,bit_rate",
        "-show_entries", "stream=codec_name,width,height,r_frame_rate",
        "-of", "json", str(video),
    ], timeout=60)
    try:
        return json.loads(p.stdout)
    except Exception:
        return {}


def detect_scenes_and_extract_frames(
    video: Path, out_dir: Path, duration: float, max_frames: int = 36
) -> tuple[list[Path], list[dict[str, float]]]:
    """
    优先使用 PySceneDetect 检测真实切镜，提取每镜中点帧 + 强制抓取 0.5s / 2.5s 黄金钩子帧。
    若不可用则回退到 ffmpeg fps=1/5 抽帧。
    """
    frames_dir = out_dir / "frames"
    if frames_dir.exists():
        for old in frames_dir.glob("*.jpg"):
            old.unlink()
    frames_dir.mkdir(parents=True, exist_ok=True)

    shots: list[dict[str, float]] = []
    timestamps: list[float] = []

    try:
        from scenedetect import ContentDetector, detect  # type: ignore
        scene_list = detect(str(video), ContentDetector(threshold=27.0))
        for idx, (start_tc, end_tc) in enumerate(scene_list, 1):
            st = round(start_tc.seconds, 2)
            ed = round(end_tc.seconds, 2)
            shots.append({"shot_no": idx, "start": st, "end": ed, "duration": round(ed - st, 2)})
        if not shots and duration > 0:
            shots = [{"shot_no": 1, "start": 0.0, "end": round(duration, 2), "duration": round(duration, 2)}]

        # 必抓 0-3s 钩子帧
        hook_ts = [t for t in (0.5, 2.5) if t < max(duration - 0.2, 0.6)]
        # 从镜头列表均匀采样代表帧
        mid_ts = [round((s["start"] + s["end"]) / 2.0, 2) for s in shots]
        if len(mid_ts) > max_frames - len(hook_ts):
            step = len(mid_ts) / max(1, (max_frames - len(hook_ts)))
            mid_ts = [mid_ts[int(i * step)] for i in range(max_frames - len(hook_ts))]
        timestamps = sorted({round(t, 2) for t in (hook_ts + mid_ts) if 0 <= t < max(duration, 1.0)})

        for i, ts in enumerate(timestamps, 1):
            out_jpg = frames_dir / f"f_{i:03d}_{int(ts * 10):04d}.jpg"
            run_cmd([
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-ss", f"{ts:.2f}", "-i", str(video),
                "-frames:v", "1", "-q:v", "2", str(out_jpg),
            ], timeout=30)
    except Exception as e:
        log(f"PySceneDetect 回退 ffmpeg 抽帧（{e}）")
        run_cmd([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(video), "-vf", "fps=1/5", "-q:v", "2",
            str(frames_dir / "f_%03d.jpg"),
        ], timeout=300)

    (out_dir / "shots.json").write_text(json.dumps(shots, ensure_ascii=False, indent=2), encoding="utf-8")
    return sorted(frames_dir.glob("*.jpg")), shots


def build_card(
    data: dict[str, Any],
    link: str,
    duration: float,
    segments: list[dict[str, Any]],
    frames: list[Path],
    shots: list[dict[str, float]],
    transcript_path: Path,
    video_id: str,
    ocr_items: list[dict[str, Any]] | None = None,
    existing_card: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ocr_items = ocr_items or []
    existing_card = existing_card or {}
    hook = " ".join(s["text"] for s in segments if s["start"] < 3).strip()
    ending_start = max(0.0, duration - 10)
    ending = " ".join(s["text"] for s in segments if s["start"] >= ending_start).strip()
    avg_seg = duration / max(len(segments), 1)
    shot_cnt = len(shots)
    asl = round(duration / shot_cnt, 2) if shot_cnt else None

    ocr_text = "\n".join(item["text"] for item in ocr_items).strip()
    ocr_hook = next((item["text"].splitlines()[0] for item in ocr_items if item.get("text")), "")
    ocr_ending = next((item["text"].splitlines()[-1] for item in reversed(ocr_items) if item.get("text")), "")

    pacing = f"{len(segments)} 段对白 / {duration:.0f} 秒（均 {avg_seg:.2f}s/段）"
    if shot_cnt:
        pacing += f"；PySceneDetect 切镜 {shot_cnt} 镜（均 {asl}s/镜）"
    if ocr_items:
        pacing += f"；OCR {len(ocr_items)} 帧字幕"

    stats = data.get("statistics") or {}
    old_metrics = existing_card.get("metrics") or {}
    metrics = {
        "likes": stats.get("likes") if stats.get("likes") is not None else old_metrics.get("likes"),
        "comments": stats.get("comments") if stats.get("comments") is not None else old_metrics.get("comments"),
        "shares": stats.get("shares") if stats.get("shares") is not None else old_metrics.get("shares"),
        "collects": stats.get("collects") if stats.get("collects") is not None else old_metrics.get("collects"),
        "plays": stats.get("plays") if stats.get("plays") is not None else old_metrics.get("plays"),
    }

    card = {
        "video_id": video_id,
        "platform": existing_card.get("platform", "douyin"),
        "source_url": link or existing_card.get("source_url", ""),
        "author": data.get("author") or existing_card.get("author", ""),
        "title": data.get("title") or existing_card.get("title", ""),
        "duration_sec": round(duration, 2),
        "content_type": existing_card.get("content_type", "待判断"),
        "authenticity": existing_card.get("authenticity", "待判断"),
        "project_type": existing_card.get("project_type", "待判断"),
        "audience": existing_card.get("audience", "待判断"),
        "hook_0_3s": hook or ocr_hook or "待转写/人工判断",
        "character_intro": existing_card.get("character_intro", "待视觉/人工分析"),
        "interaction": existing_card.get("interaction", "待人工分析"),
        "shot_language": existing_card.get("shot_language", f"自动切镜 {shot_cnt} 镜，均镜长 {asl}s（待视觉模型补景别/运动）" if shot_cnt else "待视觉分析"),
        "interview_style": existing_card.get("interview_style", "待判断"),
        "pacing": pacing,
        "shot_count": shot_cnt,
        "avg_shot_duration_sec": asl,
        "emotional_arc": existing_card.get("emotional_arc", "待人工"),
        "ending": ending or ocr_ending or "待转写/人工判断",
        "cta": existing_card.get("cta", "待人工"),
        "tags": existing_card.get("tags", []),
        "metrics": metrics,
        "evidence": segments,
        "keyframes": [str(p.relative_to(ROOT)) for p in frames],
        "shots_path": str((ROOT / "analysis" / video_id / "shots.json").relative_to(ROOT)),
        "ocr_text": ocr_text,
        "ocr_hook": ocr_hook,
        "ocr_ending": ocr_ending,
        "ocr_frames": ocr_items,
        "text_source": "asr+ocr" if (segments and ocr_items) else ("ocr" if ocr_items else "asr"),
        "transcript_path": str(transcript_path.relative_to(ROOT)),
        "confidence": 0.65 if (segments and ocr_items and shot_cnt) else (0.55 if ocr_items else 0.45),
        "notes": "v2 自动拆解草稿（含 PySceneDetect 切镜 + OCR + 转写）。可运行 enrich_cards.py 调用 Gemini/VLM 自动补齐语义与视觉字段。",
    }
    return card


def process_video(
    video: Path,
    video_id: str,
    meta: dict[str, Any],
    link: str,
    asr_engine_name: str,
    asr_model: Any,
    ocr_engine: str,
) -> Path:
    out_dir = ROOT / "analysis" / video_id
    out_dir.mkdir(parents=True, exist_ok=True)

    info = probe(video)
    duration = float(info.get("format", {}).get("duration") or meta.get("durationMs", 0) / 1000 or 0.0)

    log(f"  转写中 ({asr_engine_name})...")
    segments, _text = transcribe(asr_engine_name, asr_model, video, out_dir)

    log("  切镜与抽帧中 (PySceneDetect)...")
    frames, shots = detect_scenes_and_extract_frames(video, out_dir, duration)
    log(f"  切镜完成：{len(shots)} 镜，抽取代表帧 {len(frames)} 张")

    log(f"  字幕 OCR 中 ({ocr_engine})...")
    ocr_items = ocr_frames(out_dir / "frames", engine=ocr_engine)
    (out_dir / "ocr.json").write_text(json.dumps(ocr_items, ensure_ascii=False, indent=2), encoding="utf-8")

    card_path = ROOT / "cards" / f"{video_id}.json"
    card_path.parent.mkdir(parents=True, exist_ok=True)
    existing = json.loads(card_path.read_text(encoding="utf-8")) if card_path.exists() else None
    card = build_card(
        meta, link, duration, segments, frames, shots,
        out_dir / "transcript.json", video_id, ocr_items=ocr_items, existing_card=existing,
    )
    card_path.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
    return card_path


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="G06 爆款公益视频拆解管线 v2")
    parser.add_argument("--links", default=str(ROOT / "links.txt"))
    parser.add_argument("--local-dir", help="直接对本地 mp4 目录重跑拆解（不下载）")
    parser.add_argument("--limit", type=int, default=MAX_LINKS)
    parser.add_argument("--model", default="small", help="Whisper/faster-whisper 模型尺寸")
    parser.add_argument("--asr-engine", default="auto", choices=["auto", "faster-whisper", "whisper"])
    parser.add_argument("--ocr-engine", default="auto", choices=["auto", "rapidocr", "windows"])
    parser.add_argument("--sleep", type=float, default=3.0)
    args = parser.parse_args()

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        log("缺少 ffmpeg / ffprobe，请确认已加入 PATH。")
        sys.exit(1)

    asr_name, asr_model = load_asr_engine(args.asr_engine, args.model)
    ok_count = 0
    fail_count = 0

    if args.local_dir:
        mp4s = sorted(Path(args.local_dir).glob("*.mp4"))[: args.limit]
        log(f"本地目录模式：待处理 {len(mp4s)} 条视频")
        for i, mp4 in enumerate(mp4s, 1):
            m = VIDEO_ID_FROM_NAME_RE.search(mp4.name)
            vid = m.group(1) if m else re.sub(r"[^0-9A-Za-z_]", "_", mp4.stem)[:24]
            log(f"\n[{i}/{len(mp4s)}] 本地视频：{mp4.name} (id={vid})")
            try:
                card_path = process_video(
                    mp4, vid, {"title": mp4.stem}, "", asr_name, asr_model, args.ocr_engine
                )
                ok_count += 1
                log(f"  卡片已更新：{card_path.relative_to(ROOT)}")
            except Exception as e:
                fail_count += 1
                log(f"  处理失败：{type(e).__name__}: {e}")
    else:
        links = read_links(args.links, min(args.limit, MAX_LINKS))
        if not links:
            log("没有找到抖音链接。把链接写入 links.txt，或使用 --local-dir 处理本地视频。")
            return
        for i, link in enumerate(links, 1):
            log(f"\n[{i}/{len(links)}] {link}")
            try:
                data, err = download(link)
                if not data:
                    fail_count += 1
                    log("下载失败：" + (err or "未知错误")[:400])
                    continue
                video = Path(data["savedPath"])
                vid = str(data.get("awemeId") or "unknown")
                log(f"下载成功：{video.name} ({data.get('fileSizeMB')} MB) | stats={data.get('statistics')}")
                card_path = process_video(video, vid, data, link, asr_name, asr_model, args.ocr_engine)
                ok_count += 1
                log(f"卡片已保存：{card_path.relative_to(ROOT)}")
            except Exception as e:
                fail_count += 1
                log(f"处理失败：{type(e).__name__}: {e}")
            if i < len(links):
                time.sleep(max(args.sleep, 1.0))

    log(f"\n完成：成功 {ok_count} 条，失败 {fail_count} 条。")
    log("下一步：运行 enrich_cards.py 自动补齐视觉与叙事字段，再运行 aggregate_patterns.py 汇总模式报告。")


if __name__ == "__main__":
    main()
