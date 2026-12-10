"""
G06 字幕与画面文字 OCR 工具 (v2)
优先使用 RapidOCR (ONNX Runtime, CPU 极快且对描边字幕准确率高)，
自动裁切抖音高频字幕区以降低背景噪点；若未安装则自动回退到 Windows OCR。
"""
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter, ImageOps

ROOT = Path(__file__).resolve().parent
OCR_SCRIPT = ROOT / "tools" / "ocr_windows.ps1"
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
SPACE_BETWEEN_CJK_RE = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")
NOISE = [
    "可按住转文字", "按住说话", "发消息或按住说话", "轻点两下取消赞",
    "保存图片", "分享给朋友", "复制链接", "不感兴趣", "点击进入",
    "抖音号", "关注作者", "搜索更多",
]

_RAPID_ENGINE = None


def normalize_line(line: str) -> str:
    line = SPACE_BETWEEN_CJK_RE.sub("", line or "")
    line = re.sub(r"\s+", " ", line).strip()
    if not line:
        return ""
    if any(n in line for n in NOISE):
        return ""
    if len(CJK_RE.findall(line)) < 3:
        return ""
    return line


def _get_rapid_engine():
    global _RAPID_ENGINE
    if _RAPID_ENGINE is not None:
        return _RAPID_ENGINE
    try:
        from rapidocr import RapidOCR  # type: ignore
        _RAPID_ENGINE = RapidOCR()
        return _RAPID_ENGINE
    except Exception:
        pass
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
        _RAPID_ENGINE = RapidOCR()
        return _RAPID_ENGINE
    except Exception:
        return None


def _run_rapidocr_on_image(engine: Any, img_path: Path, roi_only: bool = True) -> list[str]:
    im = Image.open(img_path).convert("RGB")
    w, h = im.size
    regions = []
    if roi_only and h >= 320:
        # 抖音字幕/标题高频区：上部标题区 (5%-30%) + 下部字幕区 (58%-94%)
        regions.append(im.crop((0, int(h * 0.05), w, int(h * 0.30))))
        regions.append(im.crop((0, int(h * 0.58), w, int(h * 0.94))))
    else:
        regions.append(im)

    texts: list[str] = []
    import numpy as np  # rapidocr depends on numpy

    for crop in regions:
        arr = np.array(crop)
        res = engine(arr)
        # RapidOCR v3 returns RapidOCROutput with .txts; v1/v2 returns (result_list, elapse)
        if hasattr(res, "txts") and res.txts:
            for t in res.txts:
                if t:
                    texts.append(str(t))
        elif isinstance(res, tuple) and res[0]:
            for item in res[0]:
                if isinstance(item, (list, tuple)) and len(item) >= 2 and item[1]:
                    texts.append(str(item[1]))
    return texts


def ocr_frames_rapid(frames_dir: Path, max_frames: int = 45, roi_only: bool = True) -> list[dict[str, Any]]:
    engine = _get_rapid_engine()
    if engine is None:
        return []
    frames = sorted(Path(frames_dir).glob("*.jpg"))
    if len(frames) > max_frames:
        step = max(1, len(frames) // max_frames)
        frames = frames[::step][:max_frames]

    out: list[dict[str, Any]] = []
    seen_lines: set[str] = set()
    for p in frames:
        try:
            raw_lines = _run_rapidocr_on_image(engine, p, roi_only=roi_only)
        except Exception:
            continue
        lines = []
        for raw in raw_lines:
            norm = normalize_line(raw)
            if norm and norm not in seen_lines:
                lines.append(norm)
                seen_lines.add(norm)
        if lines:
            out.append({"frame": p.name, "text": "\n".join(lines), "engine": "rapidocr"})
    return out


def prepare_frames(frames_dir: Path, out_dir: Path, max_frames: int = 60) -> int:
    frames = sorted(Path(frames_dir).glob("*.jpg"))
    if len(frames) > max_frames:
        step = max(1, len(frames) // max_frames)
        frames = frames[::step][:max_frames]
    out_dir.mkdir(parents=True, exist_ok=True)
    for p in frames:
        im = Image.open(p).convert("L")
        im = im.resize((im.width * 2, im.height * 2), Image.LANCZOS)
        im = ImageOps.autocontrast(im)
        im = im.filter(ImageFilter.SHARPEN)
        im.save(out_dir / p.name, quality=95)
    return len(frames)


def ocr_frames_windows(frames_dir: Path) -> list[dict[str, Any]]:
    frames_dir = Path(frames_dir)
    if not frames_dir.exists() or not OCR_SCRIPT.exists():
        return []
    tmp_dir = Path(tempfile.mkdtemp(prefix="g06_ocr_"))
    try:
        prepare_frames(frames_dir, tmp_dir)
        p = subprocess.run(
            [
                "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", str(OCR_SCRIPT), "-FramesDir", str(tmp_dir),
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=600,
        )
        if p.returncode != 0:
            return []
        raw = (p.stdout or "").strip()
        if not raw:
            return []
        try:
            items = json.loads(raw)
        except Exception:
            return []
        if isinstance(items, dict):
            items = [items]
        out = []
        seen_lines: set[str] = set()
        for item in items:
            lines = []
            for line in (item.get("text") or "").splitlines():
                norm = normalize_line(line)
                if norm and norm not in seen_lines:
                    lines.append(norm)
                    seen_lines.add(norm)
            if lines:
                out.append({"frame": item.get("frame", ""), "text": "\n".join(lines), "engine": "windows_ocr"})
        return out
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def ocr_frames(frames_dir: Path | str, engine: str = "auto", roi_only: bool = True) -> list[dict[str, Any]]:
    frames_dir = Path(frames_dir)
    if not frames_dir.exists():
        return []
    if engine in ("auto", "rapidocr"):
        if _get_rapid_engine() is not None:
            return ocr_frames_rapid(frames_dir, roi_only=roi_only)
        if engine == "rapidocr":
            return []
    return ocr_frames_windows(frames_dir)
