#!/usr/bin/env python3
"""
G06 剪辑思路 + 可用素材自动标记 + 剪映粗剪草稿骨架导出工具 (tag_raw_footage.py)

契合北京扬帆基金会红线：不做全自动 AI 剪辑，只做两件高杠杆的事：
  1. 自动质检与打标：用 PySceneDetect 切分长素材 + OpenCV 评估清晰度/曝光/抖动 + 可选 ASR 抓原声，
     逐片段输出「可用 / 待定 / 不可用」与明确理由。
  2. 叙事映射与草稿骨架：按 shooting_plan.json 的 S1-S5 结构排好可用片段顺序，输出 editing_outline.md、
     footage_tags.csv，并可选通过 pyJianYingDraft 导出可直接在剪映打开精修的粗剪草稿骨架。
"""
import argparse
import csv
import json
import re
import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import cv2
import numpy as np

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".m4v", ".avi"}
SHOT_NO_RE = re.compile(r"(?:^|[_\-\s])S?0*(\d{1,2})(?:[_\-\s\.]|$)", re.IGNORECASE)


def probe_video(video: Path) -> dict[str, Any]:
    p = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-show_entries", "stream=width,height,r_frame_rate,codec_type",
            "-of", "json", str(video),
        ],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    try:
        info = json.loads(p.stdout)
    except Exception:
        return {"duration": 0.0, "width": 0, "height": 0, "has_audio": False}

    dur = float((info.get("format") or {}).get("duration") or 0.0)
    w, h, has_audio = 0, 0, False
    for st in info.get("streams") or []:
        if st.get("codec_type") == "video" and not w:
            w = int(st.get("width") or 0)
            h = int(st.get("height") or 0)
        elif st.get("codec_type") == "audio":
            has_audio = True
    return {"duration": round(dur, 2), "width": w, "height": h, "has_audio": has_audio}


def detect_subshots(video: Path, duration: float) -> list[tuple[float, float]]:
    """使用 PySceneDetect 将较长原片切分为独立子片段（启用自动降采样与跳帧，4K 手机原片提速 5x+）。"""
    if duration <= 12.0:
        return [(0.0, round(duration, 2))]
    try:
        from scenedetect import ContentDetector, SceneManager, open_video  # type: ignore
        v = open_video(str(video))
        sm = SceneManager()
        sm.auto_downscale = True
        sm.add_detector(ContentDetector(threshold=28.0))
        sm.detect_scenes(video=v, frame_skip=2)
        scenes = sm.get_scene_list()
        out = []
        for s_tc, e_tc in scenes:
            st, ed = round(s_tc.seconds, 2), round(e_tc.seconds, 2)
            if ed - st >= 1.5:
                out.append((st, ed))
        return out or [(0.0, round(duration, 2))]
    except Exception:
        return [(0.0, round(duration, 2))]


def evaluate_segment_visual_quality(video: Path, start: float, end: float) -> dict[str, float]:
    """用 OpenCV 在 3 个时间点采样，计算清晰度（Laplacian 方差）、亮度均值，并用 0.15s 相邻帧差分测真实手持抖动。"""
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        return {"sharpness": 0.0, "brightness": 0.0, "motion": 0.0}

    dur = max(0.5, end - start)
    sample_ts = [start + dur * r for r in (0.2, 0.5, 0.8)]
    sharp_vals: list[float] = []
    bright_vals: list[float] = []
    motion_vals: list[float] = []

    def read_gray_at(ts_sec: float) -> np.ndarray | None:
        cap.set(cv2.CAP_PROP_POS_MSEC, ts_sec * 1000.0)
        ok, frame = cap.read()
        if not ok or frame is None:
            return None
        h, w = frame.shape[:2]
        if w > 480:
            scale = 480.0 / w
            frame = cv2.resize(frame, (480, max(1, int(h * scale))))
        return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

    for ts in sample_ts:
        g1 = read_gray_at(ts)
        if g1 is None:
            continue
        sharp_vals.append(float(cv2.Laplacian(g1, cv2.CV_64F).var()))
        bright_vals.append(float(g1.mean()))
        if ts + 0.15 < end:
            g2 = read_gray_at(ts + 0.15)
            if g2 is not None and g2.shape == g1.shape:
                motion_vals.append(float(cv2.absdiff(g1, g2).mean()))
    cap.release()

    return {
        "sharpness": round(float(np.mean(sharp_vals)), 1) if sharp_vals else 0.0,
        "brightness": round(float(np.mean(bright_vals)), 1) if bright_vals else 0.0,
        "motion": round(float(np.mean(motion_vals)), 1) if motion_vals else 0.0,
    }


def classify_segment(
    dur: float,
    width: int,
    height: int,
    q: dict[str, float],
    speech_text: str,
) -> tuple[str, list[str], float]:
    """给出「可用 / 待定 / 不可用」分级、明确理由和综合评分 (0-100)。"""
    reasons: list[str] = []
    score = 80.0
    hard_fail = False
    warn = False

    if dur < 2.0:
        hard_fail = True
        score -= 45
        reasons.append(f"片段过短（{dur:.1f}s），不够剪辑切点")
    elif dur > 25.0:
        warn = True
        score -= 8
        reasons.append(f"片段偏长（{dur:.1f}s），建议粗剪截取精华 4-10s")

    if q["sharpness"] < 35.0:
        hard_fail = True
        score -= 40
        reasons.append(f"画面严重失焦/模糊（清晰度 {q['sharpness']}）")
    elif q["sharpness"] < 75.0:
        warn = True
        score -= 12
        reasons.append(f"清晰度偏软（{q['sharpness']}），建议作为过渡或复核")
    else:
        reasons.append(f"画面清晰（清晰度 {q['sharpness']}）")

    if q["brightness"] < 35.0:
        hard_fail = True
        score -= 30
        reasons.append(f"画面严重欠曝过暗（亮度 {q['brightness']}）")
    elif q["brightness"] > 225.0:
        warn = True
        score -= 15
        reasons.append(f"画面过曝发白（亮度 {q['brightness']}）")

    if q["motion"] > 42.0:
        hard_fail = True
        score -= 30
        reasons.append(f"手持剧烈抖动/甩镜（波动 {q['motion']}）")
    elif q["motion"] > 26.0:
        warn = True
        score -= 10
        reasons.append(f"镜头晃动偏大（波动 {q['motion']}），剪辑需开防抖或截稳段")
    else:
        reasons.append("机位平稳")

    if width > height and width > 0:
        warn = True
        score -= 8
        reasons.append("横屏素材（抖音 9:16 竖屏需裁切构图）")

    if speech_text:
        score = min(100.0, score + 10.0)
        reasons.append(f"含清晰原声：「{speech_text[:24]}」")

    if hard_fail or score < 50:
        grade = "不可用"
    elif warn or score < 72:
        grade = "待定"
    else:
        grade = "可用"
    return grade, reasons, round(max(0.0, min(100.0, score)), 1)


def transcribe_video_optional(video: Path, asr_model: Any, engine_name: str) -> list[dict[str, Any]]:
    if asr_model is None:
        return []
    if engine_name == "faster-whisper":
        seg_iter, _ = asr_model.transcribe(str(video), language="zh", vad_filter=True, beam_size=2)
        return [
            {"start": round(float(s.start), 2), "end": round(float(s.end), 2), "text": (s.text or "").strip()}
            for s in seg_iter if (s.text or "").strip()
        ]
    res = asr_model.transcribe(str(video), language="zh", verbose=False)
    return [
        {"start": round(float(s["start"]), 2), "end": round(float(s["end"]), 2), "text": s["text"].strip()}
        for s in res.get("segments", []) if s.get("text", "").strip()
    ]


def match_shot_no(filename: str, plan: dict[str, Any] | None) -> tuple[int | None, str]:
    if not plan:
        return None, ""
    shot_map = {int(s["no"]): s for s in plan.get("shot_list", [])}
    m = SHOT_NO_RE.search(filename)
    if m:
        no = int(m.group(1))
        if no in shot_map:
            return no, shot_map[no].get("segment_ref", "")
    # 尝试场景关键词匹配
    for no, s in shot_map.items():
        scene = s.get("scene", "")
        if scene and len(scene) >= 2 and scene in filename:
            return no, s.get("segment_ref", "")
    return None, ""


def import_pyjianying():
    """安全导入 pyJianYingDraft（在受限权限环境下自动跳过 GUI 控制器，仅生成草稿 JSON）。"""
    try:
        import pyJianYingDraft as draft  # type: ignore
        return draft
    except PermissionError:
        stub = types.ModuleType("pyJianYingDraft.jianying_controller")
        stub.ExportFramerate = stub.ExportResolution = stub.JianyingController = None
        sys.modules["pyJianYingDraft.jianying_controller"] = stub
        import pyJianYingDraft as draft  # type: ignore
        return draft


def export_jianying_draft(
    tagged_segments: list[dict[str, Any]],
    out_root: Path,
    draft_name: str,
    plan: dict[str, Any] | None = None,
    max_clip_sec: float = 8.0,
) -> Path:
    """
    使用 pyJianYingDraft 生成可在剪映专业版直接打开的粗剪草稿骨架：
      - 视频主轨：只放入「可用」片段（若全为空则降级取「待定」高分片段），按 S1-S5 段落顺序排布，
        单条自动裁为最多 max_clip_sec 秒便于剪辑师微调入出点。
      - 文本轨：自动写入 shooting_plan.editing_handoff.subtitle_hooks 字幕占位（或片段标记）。
    """
    draft = import_pyjianying()
    out_root.mkdir(parents=True, exist_ok=True)
    folder = draft.DraftFolder(str(out_root))
    script = folder.create_draft(draft_name, 1080, 1920, fps=30, allow_replace=True)

    # 兼容不同版本 TrackSpec / TrackType 接口
    if hasattr(draft, "TrackSpec"):
        v_track = script.append_track(draft.TrackSpec(draft.TrackType.video, name="rough_cut_video"))
        t_track = script.append_track(draft.TrackSpec(draft.TrackType.text, name="subtitle_hooks"))
    else:
        v_track = script.add_track(draft.TrackType.video, "rough_cut_video")
        t_track = script.add_track(draft.TrackType.text, "subtitle_hooks")

    usable = [s for s in tagged_segments if s["grade"] == "可用"]
    if not usable:
        usable = sorted([s for s in tagged_segments if s["grade"] == "待定"], key=lambda x: x["score"], reverse=True)[:8]

    # 按段落顺序 (S1->S5) + 镜头号排序
    def sort_key(item: dict[str, Any]):
        seg_id = item.get("segment_ref") or "S9"
        shot_no = item.get("matched_shot_no") or 999
        return (seg_id, shot_no, -item["score"])

    usable.sort(key=sort_key)

    cursor = 0.0
    placed_by_seg: dict[str, list[tuple[float, float]]] = {}
    for seg in usable:
        src_start = float(seg["start_sec"])
        seg_dur = min(float(seg["duration_sec"]), max_clip_sec)
        if seg_dur < 1.0:
            continue
        mat = draft.VideoMaterial(str(Path(seg["file_path"]).resolve()))
        # pyJianYingDraft.trange 字符串带 "s" 才会按秒转微秒
        vseg = draft.VideoSegment(
            mat,
            target_timerange=draft.trange(f"{cursor:.2f}s", f"{seg_dur:.2f}s"),
            source_timerange=draft.trange(f"{src_start:.2f}s", f"{seg_dur:.2f}s"),
        )
        script.add_segment(vseg, track=v_track)
        sid = seg.get("segment_ref") or "S1"
        placed_by_seg.setdefault(sid, []).append((cursor, cursor + seg_dur))
        cursor += seg_dur

    # 写入字幕短句占位（供剪辑师调整字体与时间点；严格防时间轴重叠）
    hooks = ((plan or {}).get("editing_handoff") or {}).get("subtitle_hooks") or []
    if hooks and cursor >= 2.0:
        slot = cursor / max(1, len(hooks))
        last_text_end = 0.0
        for idx, hk in enumerate(hooks):
            sid = hk.get("segment_id", "")
            spans = placed_by_seg.get(sid)
            if spans:
                cand_start = spans[0][0] + 0.2
                cand_dur = min(3.5, max(1.2, spans[0][1] - spans[0][0] - 0.4))
            else:
                cand_start = idx * slot + 0.2
                cand_dur = min(3.5, max(1.2, slot - 0.4))
            t_start = max(cand_start, last_text_end + 0.25)
            t_dur = min(cand_dur, cursor - t_start - 0.1)
            if t_dur >= 1.0:
                tseg = draft.TextSegment(
                    hk.get("text", ""),
                    draft.trange(f"{t_start:.2f}s", f"{t_dur:.2f}s"),
                )
                script.add_segment(tseg, track=t_track)
                last_text_end = t_start + t_dur

    script.save()
    return out_root / draft_name


def write_outline_md(
    out_path: Path,
    tagged: list[dict[str, Any]],
    plan: dict[str, Any] | None,
    draft_dir: Path | None,
) -> None:
    usable_n = sum(1 for x in tagged if x["grade"] == "可用")
    maybe_n = sum(1 for x in tagged if x["grade"] == "待定")
    drop_n = sum(1 for x in tagged if x["grade"] == "不可用")
    lines = [
        "# 剪辑思路与可用素材标记大纲",
        "",
        f"> **素材统计**：共切分 {len(tagged)} 段 ｜ ✅ 可用 **{usable_n}** 段 ｜ 🟡 待定 **{maybe_n}** 段 ｜ ❌ 不可用 **{drop_n}** 段",
    ]
    if draft_dir:
        lines.append(f"> **剪映粗剪草稿骨架**：`{draft_dir}`（直接复制到剪映草稿目录即可打开精剪）")
    if plan:
        lines += [
            "",
            "## 一、叙事结构与节奏建议（来自拍摄思路）",
            f"- **一句话主线**：{plan.get('one_line_story', '')}",
            f"- **剪辑节奏提示**：{(plan.get('editing_handoff') or {}).get('editing_pacing_notes', '')}",
        ]
        for seg in plan.get("structure_90s") or []:
            lines.append(
                f"- **{seg.get('segment_id')} ({seg.get('segment')})** [{seg.get('emotion')}]：{seg.get('content')}"
            )

    lines += [
        "",
        "## 二、逐片段可用性标记表",
        "| 分级 | 评分 | 文件 | 时间码 | 时长 | 对应镜头/段落 | 清晰度/抖动 | 判定理由 | 原声节选 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for item in tagged:
        icon = {"可用": "✅ 可用", "待定": "🟡 待定", "不可用": "❌ 不可用"}[item["grade"]]
        m_info = f"#{item['matched_shot_no']} / {item['segment_ref']}" if item["matched_shot_no"] else (item["segment_ref"] or "未匹配")
        speech = (item["speech"] or "—").replace("|", "/")[:28]
        reasons = "；".join(item["reasons"]).replace("|", "/")
        lines.append(
            f"| {icon} | {item['score']} | `{item['file_name']}` | {item['start_sec']:.1f}s-{item['end_sec']:.1f}s | "
            f"{item['duration_sec']:.1f}s | {m_info} | {item['sharpness']}/{item['motion']} | {reasons} | {speech} |"
        )
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="G06 原始拍摄素材自动打标 + 剪辑大纲 + 剪映粗剪草稿导出")
    parser.add_argument("--footage-dir", required=True, help="志愿者拍回来的原始素材文件夹")
    parser.add_argument("--plan", help="可选：对应 shooting_plan.json 路径（用于段落映射与字幕占位）")
    parser.add_argument("--out-dir", required=True, help="标记表与剪辑大纲输出目录")
    parser.add_argument("--with-asr", action="store_true", help="开启语音转写抓采访原声（较耗时）")
    parser.add_argument("--asr-model", default="small")
    parser.add_argument("--export-jianying", help="可选：导出剪映草稿骨架的根目录（如剪映 Drafts 目录或本地输出目录）")
    parser.add_argument("--draft-name", default="G06_RoughCut_Draft", help="剪映草稿名称")
    args = parser.parse_args()

    footage_dir = Path(args.footage_dir)
    videos = sorted(p for p in footage_dir.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS)
    if not videos:
        print(f"目录 {footage_dir} 下未找到视频文件（支持 {', '.join(sorted(VIDEO_EXTS))}）。")
        sys.exit(1)

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8")) if args.plan else None

    asr_model, engine_name = None, ""
    if args.with_asr:
        try:
            from faster_whisper import WhisperModel  # type: ignore
            engine_name = "faster-whisper"
            asr_model = WhisperModel(args.asr_model, device="cpu", compute_type="int8")
        except Exception:
            import whisper  # type: ignore
            engine_name = "whisper"
            asr_model = whisper.load_model(args.asr_model)

    tagged: list[dict[str, Any]] = []
    for v_idx, vid in enumerate(videos, 1):
        meta = probe_video(vid)
        dur = meta["duration"]
        if dur <= 0:
            continue
        print(f"[{v_idx}/{len(videos)}] 处理 {vid.name} ({meta['width']}x{meta['height']}, {dur:.1f}s)...", flush=True)
        subshots = detect_subshots(vid, dur)
        asr_segs = transcribe_video_optional(vid, asr_model, engine_name) if args.with_asr else []
        shot_no, seg_ref = match_shot_no(vid.name, plan)

        for idx, (st, ed) in enumerate(subshots, 1):
            sdur = round(ed - st, 2)
            q = evaluate_segment_visual_quality(vid, st, ed)
            speech = " ".join(
                s["text"] for s in asr_segs if s["end"] > st and s["start"] < ed
            ).strip()
            grade, reasons, score = classify_segment(sdur, meta["width"], meta["height"], q, speech)
            tagged.append({
                "clip_id": f"{vid.stem}_P{idx:02d}",
                "file_name": vid.name,
                "file_path": str(vid.resolve()),
                "start_sec": st,
                "end_sec": ed,
                "duration_sec": sdur,
                "resolution": f"{meta['width']}x{meta['height']}",
                "matched_shot_no": shot_no,
                "segment_ref": seg_ref,
                "grade": grade,
                "score": score,
                "sharpness": q["sharpness"],
                "brightness": q["brightness"],
                "motion": q["motion"],
                "speech": speech,
                "reasons": reasons,
            })

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "footage_tags.json").write_text(json.dumps(tagged, ensure_ascii=False, indent=2), encoding="utf-8")

    csv_fields = [
        "clip_id", "grade", "score", "file_name", "start_sec", "end_sec", "duration_sec",
        "resolution", "matched_shot_no", "segment_ref", "sharpness", "brightness", "motion", "speech", "reasons",
    ]
    with open(out_dir / "footage_tags.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=csv_fields, extrasaction="ignore")
        w.writeheader()
        for row in tagged:
            r = dict(row)
            r["reasons"] = "；".join(r["reasons"])
            w.writerow(r)

    draft_dir = None
    if args.export_jianying:
        draft_dir = export_jianying_draft(tagged, Path(args.export_jianying), args.draft_name, plan=plan)
        print(f"[OK] 已生成剪映粗剪草稿骨架：{draft_dir}")

    write_outline_md(out_dir / "editing_outline.md", tagged, plan, draft_dir)
    print(
        f"[OK] 已完成 {len(videos)} 个视频共 {len(tagged)} 个片段打标 -> {out_dir}\n"
        f"     可用={sum(1 for x in tagged if x['grade']=='可用')} | "
        f"待定={sum(1 for x in tagged if x['grade']=='待定')} | "
        f"不可用={sum(1 for x in tagged if x['grade']=='不可用')}"
    )


if __name__ == "__main__":
    main()
