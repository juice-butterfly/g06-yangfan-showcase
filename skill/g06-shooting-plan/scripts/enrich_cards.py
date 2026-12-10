#!/usr/bin/env python3
"""
G06 拆解卡多模态自动补全脚本 (enrich_cards.py)
支持三种零重依赖模式：
  1. Gemini API (--provider gemini，读取 GEMINI_API_KEY，直接原生 REST 上传抽样帧+转写+OCR，返回严格 JSON)
  2. OpenAI 兼容视觉接口 (--provider openai，读取 OPENAI_API_KEY / OPENAI_BASE_URL，如通义千问 VL / 豆包视觉)
  3. 离线 Prompt 导出模式 (--export-prompt，无需任何 API Key，把代表帧清单+完整提示词导出为 Markdown，
     直接拖入 Gemini 网页 / AI Studio 即可拿回 JSON 并写回 cards/*.json)
"""
import argparse
import base64
import json
import os
import sys
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
CARDS_DIR = ROOT / "cards"

ENRICH_SYSTEM_PROMPT = """你是一名公益短视频结构拆解分析师，服务于北京扬帆基金会。
请结合视频的标题、公开指标、语音转写(ASR)、关键帧字幕(OCR)、镜头切分统计与代表关键帧画面，
严谨补全拆解卡中的语义与视觉字段。

硬规则：
1. 只基于给定材料分析，不编造画面或台词；不确定处写“待复核”。
2. 每个关键结论尽量引用具体时间码或字幕原句。
3. 严禁提取或复述视频中普通未成年人的真实姓名、学校全名或家庭住址。
4. 只输出一个合法 JSON 对象，字段必须包含：
{
  "content_type": "真实纪录片|AI剧情短片|新闻素材|工具宣传片|混合",
  "authenticity": "真实|AI生成|混合",
  "project_type": "助学|助老|助困|救灾|其他公益",
  "audience": "泛公众|捐赠人|志愿者|学生",
  "hook_0_3s": "0-3秒画面+声音+文案钩子分析",
  "character_intro": "主角如何出场、第一动作或第一句话",
  "interaction": "片中人物之间发生了什么可迁移到一线拍摄的互动",
  "shot_language": "景别、机位运动、特写、空镜与色调特征",
  "interview_style": "采访对象与问法（无采访写无）",
  "emotional_arc": "情绪曲线（起点→中段→高点→落点）",
  "ending": "结尾画面与叙事落点",
  "cta": "行动号召方式（软/硬/无）",
  "tags": ["标签1", "标签2", "标签3"],
  "reusable_pattern_hint": "可提炼给一线志愿者的1条结构规律（不抄剧情）",
  "confidence": 0.8
}
"""


def select_frames(card: dict[str, Any], max_images: int = 8) -> list[Path]:
    paths = [ROOT / p for p in (card.get("keyframes") or []) if (ROOT / p).exists()]
    if len(paths) <= max_images:
        return paths
    # 保证保留前 2 帧（0-3s 钩子）和最后 1 帧（结尾），中间均匀抽样
    selected = paths[:2]
    middle = paths[2:-1]
    need = max_images - 3
    if need > 0 and middle:
        step = len(middle) / need
        selected.extend(middle[int(i * step)] for i in range(need))
    selected.append(paths[-1])
    return selected


def build_text_payload(card: dict[str, Any]) -> str:
    ev_lines = [
        f"[{e.get('start', 0):.1f}s-{e.get('end', 0):.1f}s] {e.get('text', '')}"
        for e in (card.get("evidence") or [])[:40]
    ]
    return (
        f"视频 ID: {card.get('video_id')}\n"
        f"标题: {card.get('title')}\n"
        f"作者: {card.get('author')}\n"
        f"时长: {card.get('duration_sec')} 秒 | 切镜数: {card.get('shot_count')} | 均镜长: {card.get('avg_shot_duration_sec')} 秒\n"
        f"公开指标: {json.dumps(card.get('metrics'), ensure_ascii=False)}\n"
        f"节奏概览: {card.get('pacing')}\n\n"
        f"【语音转写节选】\n" + ("\n".join(ev_lines) or "（无明显人声）") + "\n\n"
        f"【关键帧 OCR 字幕】\n" + (card.get("ocr_text") or "（无字幕）")[:2000]
    )


def call_gemini(card: dict[str, Any], frames: list[Path], api_key: str, model: str) -> dict[str, Any]:
    parts: list[dict[str, Any]] = [{"text": ENRICH_SYSTEM_PROMPT + "\n\n" + build_text_payload(card)}]
    for fp in frames:
        b64 = base64.b64encode(fp.read_bytes()).decode("ascii")
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(raw_text)


def call_openai_compat(card: dict[str, Any], frames: list[Path], api_key: str, base_url: str, model: str) -> dict[str, Any]:
    content: list[dict[str, Any]] = [{"type": "text", "text": build_text_payload(card)}]
    for fp in frames:
        b64 = base64.b64encode(fp.read_bytes()).decode("ascii")
        content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}})

    url = base_url.rstrip("/") + "/chat/completions"
    body = {
        "model": model,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": ENRICH_SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ],
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    raw_text = data["choices"][0]["message"]["content"]
    return json.loads(raw_text)


def needs_enrichment(card: dict[str, Any]) -> bool:
    return any(
        "待" in str(card.get(k, ""))
        for k in ("content_type", "authenticity", "character_intro", "interaction", "emotional_arc", "cta")
    )


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="多模态自动补全拆解卡（默认支持豆包视觉/国内模型，兼顾 Gemini 与零 Key 导出）")
    parser.add_argument("--provider", default="doubao", choices=["doubao", "openai", "gemini", "export"])
    parser.add_argument("--model", default="", help="默认豆包 doubao-1-5-vision-pro-32k-250115 / qwen-vl-plus / gemini-2.5-flash")
    parser.add_argument("--video-id", help="仅处理指定 video_id")
    parser.add_argument("--force", action="store_true", help="强制重跑已填过的卡片")
    parser.add_argument("--max-images", type=int, default=8)
    args = parser.parse_args()

    card_files = [CARDS_DIR / f"{args.video_id}.json"] if args.video_id else sorted(CARDS_DIR.glob("*.json"))
    export_dir = ROOT / "analysis" / "_enrich_prompts"

    done = 0
    for cf in card_files:
        if not cf.exists():
            continue
        card = json.loads(cf.read_text(encoding="utf-8"))
        if not args.force and not needs_enrichment(card):
            print(f"[SKIP] {cf.name} 已补全")
            continue

        frames = select_frames(card, max_images=args.max_images)
        if args.provider == "export":
            export_dir.mkdir(parents=True, exist_ok=True)
            out_md = export_dir / f"prompt_{card['video_id']}.md"
            frame_list = "\n".join(f"- `{p}`" for p in frames)
            out_md.write_text(
                f"# 拆解补全任务：{card['video_id']}\n\n## 代表关键帧（拖入豆包 / Trae / Gemini 对话框）\n{frame_list}\n\n"
                f"## 系统指令\n{ENRICH_SYSTEM_PROMPT}\n\n## 视频文本证据\n```\n{build_text_payload(card)}\n```\n",
                encoding="utf-8",
            )
            print(f"[EXPORT] {out_md}")
            done += 1
            continue

        try:
            if args.provider == "doubao":
                api_key = os.environ.get("ARK_API_KEY", "").strip()
                base_url = os.environ.get("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3").strip()
                if not api_key:
                    raise RuntimeError("未检测到环境变量 ARK_API_KEY；可设置后重试，或使用 --provider export 导出到豆包网页版/Trae")
                model = args.model or os.environ.get("ARK_VISION_MODEL", "doubao-1-5-vision-pro-32k-250115")
                patch = call_openai_compat(card, frames, api_key, base_url, model)
            elif args.provider == "gemini":
                api_key = os.environ.get("GEMINI_API_KEY", "").strip()
                if not api_key:
                    raise RuntimeError("未检测到环境变量 GEMINI_API_KEY；可设置后重试，或使用 --provider export 导出")
                model = args.model or "gemini-2.5-flash"
                patch = call_gemini(card, frames, api_key, model)
            else:
                api_key = os.environ.get("OPENAI_API_KEY", "").strip()
                base_url = os.environ.get("OPENAI_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1").strip()
                if not api_key:
                    raise RuntimeError("未检测到环境变量 OPENAI_API_KEY")
                model = args.model or "qwen-vl-plus"
                patch = call_openai_compat(card, frames, api_key, base_url, model)

            for k in (
                "content_type", "authenticity", "project_type", "audience",
                "hook_0_3s", "character_intro", "interaction", "shot_language",
                "interview_style", "emotional_arc", "ending", "cta", "tags",
                "reusable_pattern_hint", "confidence",
            ):
                if k in patch and patch[k] not in (None, ""):
                    card[k] = patch[k]
            card["notes"] = f"已由 {args.provider} 多模态自动补全（抽样 {len(frames)} 帧），建议人工抽检关键字段。"
            cf.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[OK] {cf.name} -> {card['content_type']} | {card['project_type']} | tags={card['tags']}")
            done += 1
        except Exception as e:
            print(f"[ERR] {cf.name}: {e}")

    print(f"完成处理 {done} 张卡片。")


if __name__ == "__main__":
    main()
