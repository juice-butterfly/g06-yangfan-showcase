#!/usr/bin/env python3
"""
G06 公益短视频拍摄思路助手 · 本地轻量化工作台 (Streamlit)
面向北京扬帆基金会与双人交付团队：
  - 默认优先国内模型（豆包/火山方舟、DeepSeek、通义千问）及零 Key 复制到「豆包工作 / 豆包网页 / Trae」
  - 同时兼容 Gemini API（方便队友原型联调）
运行方式：
  streamlit run G06_拍摄思路MVP/app.py
"""
import html
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

import streamlit as st
import streamlit.components.v1 as components

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from mask_doc import build_draft_case_card, mask_text, read_document  # noqa: E402
from render_field_card import render_all, render_html, render_markdown  # noqa: E402
from validate_plan import validate_plan  # noqa: E402

def _resolve_path(*candidates: Path) -> Path:
    """兼容原工作区与交付包分层目录，返回首个存在的路径。"""
    for p in candidates:
        if p.exists():
            return p
    return candidates[0]


CONTRACTS_PATH = _resolve_path(
    ROOT / "contracts.json",
    ROOT.parent / "02_契约与知识库" / "contracts.json",
    ROOT.parent / "references" / "contracts.json",
)
GEMINI_SCHEMA_PATH = _resolve_path(
    ROOT / "shooting_plan.gemini_schema.json",
    ROOT.parent / "02_契约与知识库" / "shooting_plan.gemini_schema.json",
)
PATTERNS_PATH = _resolve_path(
    ROOT / "pattern_library_v0.2.json",
    ROOT.parent / "02_契约与知识库" / "pattern_library_v0.2.json",
    ROOT.parent / "references" / "pattern_library_v0.2.json",
)
INTERACTIONS_PATH = _resolve_path(
    ROOT / "interaction_library_v1.json",
    ROOT.parent / "02_契约与知识库" / "interaction_library_v1.json",
    ROOT.parent / "references" / "interaction_library_v1.json",
)
PROMPT_PATH = _resolve_path(
    ROOT / "prompts" / "generate_shooting_plan.md",
    ROOT.parent / "02_契约与知识库" / "generate_shooting_plan.md",
    ROOT.parent / "references" / "generate_shooting_plan.md",
)
FIXTURES_DIR = _resolve_path(
    ROOT / "fixtures",
    ROOT.parent / "05_零隐私测试卡与成品样例",
)
OUT_DIR = ROOT / "out"

# 与 research/douyin-decompose/aggregate_patterns.py 的 DESIGN_TOKENS 保持一致（看板与工作台共用一套令牌）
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


def _inject_theme() -> None:
    """注入与拆解看板一致的主题样式（Streamlit 原生主题见 .streamlit/config.toml）。"""
    t = DESIGN_TOKENS
    st.markdown(
        f"""<style>
.stApp {{ background: {t['bg']}; }}
.stApp h1 {{ font-family: {t['font_display']}; color: {t['ink']}; font-size: 28px; line-height: 1.25; }}
.stApp h2 {{ font-family: {t['font_display']}; color: {t['ink']}; font-size: 20px; line-height: 1.35; }}
.stApp h3 {{ font-family: {t['font_display']}; color: {t['ink']}; font-size: 15px; line-height: 1.4; }}
[data-testid="stMetric"] {{ background: {t['surface']}; border: 1px solid {t['line']};
  border-radius: 16px; box-shadow: 0 1px 2px rgba(43,38,34,.06); padding: 16px 20px; }}
[data-testid="stExpander"] {{ border: 1px solid {t['line']}; border-radius: 16px; background: {t['surface']}; }}
[data-baseweb="tab"] {{ font-weight: 600; }}
button[kind="primary"] {{ background: {t['accent']}; border-radius: 10px; }}
textarea, input, select {{ border-radius: 10px !important; }}
:focus-visible {{ box-shadow: 0 0 0 3px {t['focus']} !important; }}
.g06-step {{ display:flex; gap:12px; align-items:flex-start; margin:8px 0 16px; padding:16px 20px;
  background:{t['surface']}; border:1px solid {t['line']}; border-radius:16px; }}
.g06-no {{ font:600 11.5px/1.4 {t['font_body']}; letter-spacing:.06em; color:{t['accent_ink']}; }}
.g06-step h3 {{ margin:0 0 4px; font-size:15px; }}
.g06-step p {{ margin:0 0 8px; color:{t['ink_2']}; font-size:13px; }}
.g06-meta {{ display:inline-block; margin-right:16px; font-size:12.5px; color:{t['ink_2']}; }}
.g06-meta b {{ color:{t['ink']}; font-weight:600; }}
.g06-kpi-row {{ display:grid; grid-template-columns:repeat(3,1fr); gap:16px; margin:8px 0 16px; }}
.g06-kpi {{ background:{t['surface']}; border:1px solid {t['line']}; border-radius:16px;
  box-shadow:0 1px 2px rgba(43,38,34,.06); padding:16px 20px; }}
.g06-kpi-lbl {{ display:block; font:600 11.5px/1.4 {t['font_body']}; letter-spacing:.06em; color:{t['ink_3']}; }}
.g06-kpi-val {{ display:block; margin:8px 0 4px; font:700 28px/1.2 {t['font_display']}; font-variant-numeric:tabular-nums; }}
.g06-kpi-val.is-long {{ font:600 16px/1.4 {t['font_body']}; word-break:break-all; }}
.g06-kpi-note {{ display:block; font-size:12.5px; color:{t['ink_2']}; }}
.g06-badge {{ display:inline-flex; align-items:center; gap:6px; height:26px; padding:0 10px; margin:0 8px 8px 0;
  border:1px solid {t['line']}; border-radius:999px; background:{t['surface_2']}; font-size:12.5px; font-weight:600; }}
.g06-callout {{ margin:8px 0 16px; padding:12px 16px; background:{t['surface_2']};
  border-left:3px solid {t['accent']}; border-radius:10px; font-size:13px; color:{t['ink']}; }}
.g06-empty {{ margin:8px 0; padding:32px 16px; text-align:center; background:{t['surface']};
  border:1px dashed {t['line_strong']}; border-radius:16px; }}
.g06-empty-sym {{ margin:0 0 8px; font-size:28px; color:{t['ink_3']}; }}
.g06-empty p {{ margin:0; color:{t['ink_2']}; font-size:13px; }}
</style>""",
        unsafe_allow_html=True,
    )


def _step_header(no: str, title: str, what: str, inputs: str = "", outputs: str = "") -> None:
    """四个 Tab 统一的步骤条：编号 + 标题 + 这一步做什么 + 输入/产出。"""
    meta = "".join(
        f'<span class="g06-meta"><b>{k}</b>{v}</span>'
        for k, v in (("输入：", inputs), ("产出：", outputs))
        if v
    )
    st.markdown(
        f'<div class="g06-step"><span class="g06-no">{no}</span><div>'
        f"<h3>{title}</h3><p>{what}</p>{meta}</div></div>",
        unsafe_allow_html=True,
    )


def _empty_state(title: str, hint: str) -> None:
    st.markdown(
        f'<div class="g06-empty"><p class="g06-empty-sym" aria-hidden="true">○</p>'
        f"<h3>{title}</h3><p>{hint}</p></div>",
        unsafe_allow_html=True,
    )


def _kpi_row(items: list[tuple[str, str, str]]) -> None:
    cards = "".join(
        f'<div class="g06-kpi"><span class="g06-kpi-lbl">{lbl}</span>'
        f'<b class="g06-kpi-val{" is-long" if len(str(val)) > 10 else ""}">{val}</b>'
        f'<span class="g06-kpi-note">{note}</span></div>'
        for lbl, val, note in items
    )
    st.markdown(f'<div class="g06-kpi-row">{cards}</div>', unsafe_allow_html=True)


def resolve_decompose_dir() -> Path | None:
    """兼容工作区与机构交付包两种目录结构，自动定位爆款拆解脚本目录。"""
    candidates = [
        ROOT.parent / "research" / "douyin-decompose",
        ROOT.parent / "04_素材打标与爆款拆解",
        ROOT / "04_素材打标与爆款拆解",
    ]
    for c in candidates:
        if (c / "auto_decompose.py").exists():
            return c
    return None


def resolve_default_skills_dir() -> str:
    """自动探测桌面端《暖阳公益视频工坊》的 user-workspace/skills 目录。"""
    app_dir = resolve_app_dir()
    if app_dir:
        sk = Path(app_dir) / "user-workspace" / "skills"
        if sk.is_dir():
            return str(sk)
    return ""


def resolve_app_dir() -> str:
    """自动探测桌面端《暖阳公益视频工坊》根目录。"""
    candidates = [
        ROOT.parent / "暖阳公益视频工坊-V1-Demo-v2",
        ROOT.parent / "暖阳公益视频工坊-V1-Demo",
        ROOT.parent.parent / "暖阳公益视频工坊-V1-Demo",
    ]
    for c in candidates:
        if (c / "user-workspace").is_dir():
            return str(c)
    return ""


def resolve_hotdrop_dir() -> Path | None:
    """兼容工作区与交付包，定位热加载脚本与 G06 工作流目录。"""
    candidates = [
        ROOT / "openfilm_hotdrop",
        ROOT,
    ]
    for c in candidates:
        if (c / "install_to_app.ps1").exists() and ((c / "skills").is_dir() or (c / "openfilm_hotdrop" / "skills").is_dir()):
            return c
    return None


def resolve_skill_dir() -> Path | None:
    """定位本地 .trae/skills/g06-shooting-plan 或交付包内的 Skill 目录。"""
    candidates = [
        ROOT.parent / ".trae" / "skills" / "g06-shooting-plan",
        ROOT.parent.parent / ".trae" / "skills" / "g06-shooting-plan",
        ROOT.parent / "01_Trae_Skill",
    ]
    for c in candidates:
        if (c / "SKILL.md").exists():
            return c
    return None


def scan_video_dirs() -> list[tuple[str, str, int]]:
    """扫描工作区中含实拍视频的目录（排除下载缓存与程序依赖目录）。"""
    video_ext = {".mp4", ".mov", ".m4v", ".avi", ".mkv"}
    bases = [
        ROOT.parent / "双组群资料" / "02_视频素材",
        ROOT.parent / "双组群资料",
        ROOT.parent / "G06_样本",
    ]
    found: list[tuple[str, str, int]] = []
    seen: set[str] = set()

    def _count(d: Path) -> int:
        try:
            return sum(1 for f in d.rglob("*") if f.is_file() and f.suffix.lower() in video_ext)
        except Exception:
            return 0

    def _add(d: Path, n: int) -> None:
        key = str(d.resolve())
        if n <= 0 or key in seen or any(p.startswith(key + os.sep) for p in seen):
            return
        seen.add(key)
        found.append((f"{d.name}（{n} 个视频）", key, n))

    for b in bases:
        if not b.is_dir():
            continue
        subs = [(d, _count(d)) for d in sorted(p for p in b.iterdir() if p.is_dir())]
        subs = [(d, n) for d, n in subs if n > 0]
        if subs:
            for d, n in subs:
                _add(d, n)
        else:
            _add(b, _count(b))
    return found


def _fmt_field(val: Any, limit: int = 80) -> str:
    if val is None:
        return ""
    if isinstance(val, dict):
        parts = [f"{k}:{v}" for k, v in val.items() if v not in (None, "", [], {})]
        txt = "；".join(parts)
    elif isinstance(val, list):
        txt = "、".join(str(x) for x in val if x)
    else:
        txt = str(val)
    txt = " ".join(txt.split())
    return (txt[:limit] + "…") if len(txt) > limit else txt


def build_learned_patterns_skill(cards_dir: Path) -> str:
    """将已拆解的抖音高赞视频结构卡汇总为桌面端可直接热加载的 Markdown Skill。"""
    cards = sorted(cards_dir.glob("*.json")) if cards_dir.is_dir() else []
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [
        "---",
        "name: 抖音高赞公益爆款拆解参考库",
        "description: 从机构真实搜集的抖音公益爆款拆解卡自动沉淀而来，为桌面端提供多样化开场钩子、叙事节奏与互动灵感，防止内容同质化（禁止照搬他人隐私细节）。",
        "tags: [爆款拆解, 开场钩子, 剪辑节奏, 防同质化]",
        "builtIn: false",
        "---",
        "",
        f"# 抖音高赞公益爆款拆解参考库（自动同步于 {now_str}，共 {len(cards)} 条样本）",
        "",
        "当策划新案例的拍摄与剪辑思路时，除默认 P7/P8 外，可从以下真实拆解样本中挑选「开场 3 秒钩子」「节奏切分」「镜头互动」做跨案例组合创新；**严禁复制原视频的真实地名/人名**。",
        "",
        "| 样本编号 | 真实度 & G06 模式 | 实测切镜/时长 | 0-3s 钩子类型与抓手 | 可复用规律与扬帆借鉴 | 合规避坑提示 |",
        "|---|---|---|---|---|---|",
    ]
    for cp in cards[:30]:
        try:
            d = json.loads(cp.read_text(encoding="utf-8"))
        except Exception:
            continue
        vid = _fmt_field(d.get("video_id") or cp.stem, 24)
        auth = _fmt_field(d.get("authenticity") or "待判断", 14)
        pat = _fmt_field(d.get("g06_pattern_match") or d.get("project_type") or "公益", 22)
        dur = d.get("duration_sec")
        sc = d.get("shot_count")
        asl = d.get("avg_shot_duration_sec")
        rhythm = f"{dur:.0f}s / {sc}镜(均{asl}s)" if (dur and sc and asl) else _fmt_field(d.get("pacing"), 26)
        ht = _fmt_field(d.get("hook_type"), 14)
        h0 = _fmt_field(d.get("hook_0_3s") or d.get("ocr_hook"), 36)
        hook_col = f"[{ht}] {h0}" if ht else h0
        adapt = _fmt_field(d.get("yangfan_adaptation") or d.get("reusable_pattern_hint") or d.get("interaction"), 48)
        warn = _fmt_field(d.get("compliance_warning") or "按官方规则脱敏与人工终审", 38)
        lines.append(f"| {vid} | {auth} · {pat} | {rhythm} | {hook_col} | {adapt} | {warn} |")
    lines += [
        "",
        "## 使用规则",
        "1. 每次为一个受助人策划方案，至少参考上表 2 种不同的开场钩子或叙事结构，避免千篇一律；",
        "2. 遇到标注「AI生成演绎」或「反面警示」的样本，仅学习节拍或作为避坑对照，严禁模仿 AI 造假正脸、暴露校名地名或志愿者抢戏；",
        "3. 所有选用的手法必须与受助人脱敏档案卡真实 `F编号` 事实绑定，并经机构人工终审。",
    ]
    return "\n".join(lines) + "\n"

PROVIDERS = {
    "豆包（火山方舟 Ark）": {
        "env_key": "ARK_API_KEY",
        "default_base": "https://ark.cn-beijing.volces.com/api/v3",
        "default_model": "doubao-1-5-pro-32k-250115",
        "mode": "openai_compat",
    },
    "DeepSeek": {
        "env_key": "DEEPSEEK_API_KEY",
        "default_base": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "mode": "openai_compat",
    },
    "通义千问（DashScope）": {
        "env_key": "DASHSCOPE_API_KEY",
        "default_base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "mode": "openai_compat",
    },
    "Gemini（队友联调备选）": {
        "env_key": "GEMINI_API_KEY",
        "default_base": "",
        "default_model": "gemini-2.5-flash",
        "mode": "gemini",
    },
}


@st.cache_data
def load_assets():
    return {
        "contracts": json.loads(CONTRACTS_PATH.read_text(encoding="utf-8")),
        "gemini_schema": json.loads(GEMINI_SCHEMA_PATH.read_text(encoding="utf-8")),
        "patterns": json.loads(PATTERNS_PATH.read_text(encoding="utf-8")),
        "interactions": json.loads(INTERACTIONS_PATH.read_text(encoding="utf-8")),
        "prompt": PROMPT_PATH.read_text(encoding="utf-8"),
    }


def filter_interactions_for_case(case: dict[str, Any], interactions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ctype = case.get("project_type", "助学")
    return [it for it in interactions if it.get("project_type") in (ctype, "通用")]


def assemble_prompt(prompt_tpl: str, case: dict[str, Any], interactions: list[dict[str, Any]], patterns: dict[str, Any]) -> str:
    return (
        prompt_tpl
        .replace("{{CASE_CARD_JSON}}", json.dumps(case, ensure_ascii=False, indent=2))
        .replace("{{INTERACTION_LIBRARY_JSON}}", json.dumps(interactions, ensure_ascii=False, indent=2))
        .replace("{{PATTERN_LIBRARY_JSON}}", json.dumps(patterns, ensure_ascii=False, indent=2))
    )


def strip_json_fence(raw: str) -> str:
    s = raw.strip()
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    return s


def call_openai_compat_plan(full_prompt: str, api_key: str, base_url: str, model: str) -> dict[str, Any]:
    url = base_url.rstrip("/") + "/chat/completions"
    body = {
        "model": model,
        "temperature": 0.3,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": "你是公益短视频拍摄策划。必须严格按照用户给定的 JSON Schema 输出单个合法 JSON 对象，不输出解释文字。"},
            {"role": "user", "content": full_prompt},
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
    return json.loads(strip_json_fence(raw_text))


def call_gemini_plan(full_prompt: str, gemini_schema: dict[str, Any], api_key: str, model: str) -> dict[str, Any]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    body = {
        "contents": [{"parts": [{"text": full_prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": gemini_schema,
            "temperature": 0.3,
        },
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
    return json.loads(strip_json_fence(raw_text))


def main() -> None:
    st.set_page_config(page_title="G06 公益拍摄思路助手", layout="wide")
    _inject_theme()
    assets = load_assets()

    st.title("G06 奶王组 × 暖阳公益视频工坊 · 全流程工作台 v1.0")
    st.caption("全链路覆盖：离线脱敏 → 互动匹配 & 豆包/Trae 思路 → 14 分硬校验 → 抖音链接/飞瓜表拆解反哺 → 实拍原片打标 & 剪映骨架 → 桌面端热加载")

    with st.sidebar:
        st.header("资产与模型设置")
        st.metric("模式库（含 P7 助学 / P8 助老）", f"{len(assets['patterns']['patterns'])} 个")
        st.metric("结构化互动库", f"{len(assets['interactions'])} 条")
        case_files = sorted(FIXTURES_DIR.glob("case_*.json"))
        st.metric("可用脱敏档案卡", f"{len(case_files)} 份")
        st.divider()
        st.subheader("大模型直连（可选，国内优先）")
        provider_name = st.selectbox("选择平台", list(PROVIDERS.keys()))
        cfg = PROVIDERS[provider_name]
        api_key = st.text_input(f"API Key ({cfg['env_key']})", value=os.environ.get(cfg["env_key"], ""), type="password")
        model_name = st.text_input("模型名 / 接入点 ID", value=cfg["default_model"])
        base_url = ""
        if cfg["mode"] == "openai_compat":
            base_url = st.text_input("Base URL", value=cfg["default_base"])
        st.info("机构日常零配置用法：无需填 API Key，直接在 Tab 2 复制装配好的 Prompt 粘贴进「豆包网页版 / 豆包工作 / Trae」，再把返回的 JSON 粘回来校验导出即可。")

    tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
        "1. 离线脱敏与档案卡",
        "2. 互动匹配与思路生成",
        "3. 14 分硬校验与拍摄单",
        "4. 抖音拆解与看板反哺",
        "5. 原片打标与剪映骨架",
        "6. 桌面端联动与 Skill 管理",
    ])

    # -------------------- TAB 1: 本地脱敏 --------------------
    with tab1:
        _step_header(
            "01",
            "本地离线脱敏与档案卡",
            "把原始走访资料在本机脱敏成档案卡，原文不上传。",
            "原始 .doc / .docx / .txt，或直接粘贴的走访文字",
            "脱敏档案卡 JSON（可核对精修后保存）",
        )
        with st.container(border=True):
            st.caption("基础信息")
            c1, c2, c3 = st.columns(3)
            in_case_id = c1.text_input("案例编号", value="REAL-NEW-01")
            in_alias = c2.text_input("脱敏代称", value="小D")
            in_ptype = c3.selectbox("项目类型", ["助学", "助老"])
            extra_names = st.text_input("额外需要强制抹除的人名（逗号分隔，可选）", value="")

        source_mode = st.radio("资料来源", ["上传文档", "粘贴文字"], horizontal=True)
        uploaded = None
        pasted = ""
        if source_mode == "上传文档":
            uploaded = st.file_uploader("上传原始家庭资料（.doc / .docx / .txt）", type=["doc", "docx", "txt", "md"])
        else:
            pasted = st.text_area("粘贴原始走访文字", height=160)

        if st.button("执行本地离线脱敏", type="primary"):
            raw_text = ""
            if uploaded is not None:
                suffix = Path(uploaded.name).suffix
                with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                    tmp.write(uploaded.getvalue())
                    tmp_path = Path(tmp.name)
                try:
                    raw_text = read_document(tmp_path)
                finally:
                    tmp_path.unlink(missing_ok=True)
            elif pasted.strip():
                raw_text = pasted.strip()

            if not raw_text:
                st.warning("请先上传文档或粘贴文本。")
            else:
                names = [x.strip() for x in extra_names.split(",") if x.strip()]
                res = mask_text(raw_text, alias=in_alias, extra_names=names, subject_name_hint=None)
                card = build_draft_case_card(in_case_id, in_alias, in_ptype, res)
                st.session_state["draft_card"] = card
                st.session_state["mask_res"] = res

        if "draft_card" in st.session_state:
            res = st.session_state["mask_res"]
            if res["residual_warnings"]:
                st.error("残留预警：" + "；".join(res["residual_warnings"]))
            else:
                st.success(f"本地脱敏完成：替换 {len(res['replacements'])} 处（{', '.join(res['sensitive_types'])}），二次扫描 0 残留。")
            st.text_area("脱敏后纯文本预览", value=res["masked_text"], height=150)
            edited_card_txt = st.text_area(
                "脱敏档案卡 JSON（可核对精修后保存）",
                value=json.dumps(st.session_state["draft_card"], ensure_ascii=False, indent=2),
                height=260,
            )
            with st.expander("复制用（只读，自带一键复制按钮）"):
                st.code(edited_card_txt, language="json")
            col_s1, col_s2 = st.columns(2)
            if col_s1.button("保存到 fixtures/ 目录"):
                try:
                    parsed_card = json.loads(edited_card_txt)
                    save_path = FIXTURES_DIR / f"case_{parsed_card['case_id'].lower()}.json"
                    save_path.write_text(json.dumps(parsed_card, ensure_ascii=False, indent=2), encoding="utf-8")
                    st.success(f"已保存到 {save_path}")
                except Exception as e:
                    st.error(f"JSON 格式有误：{e}")
            col_s2.download_button(
                "下载脱敏档案卡 JSON",
                data=edited_card_txt.encode("utf-8"),
                file_name=f"case_{in_case_id.lower()}.json",
                mime="application/json",
            )

    # -------------------- TAB 2: 匹配与生成 --------------------
    with tab2:
        _step_header(
            "02",
            "互动匹配与拍摄思路生成",
            "选定档案卡后自动硬过滤互动库，再由豆包 / Trae 生成拍摄思路。",
            "脱敏档案卡 + 互动库 + 模式库",
            "shooting_plan JSON",
        )
        case_files = sorted(FIXTURES_DIR.glob("case_*.json"))
        selected_file = st.selectbox("选择脱敏档案卡", case_files, format_func=lambda p: p.name)
        case_obj = json.loads(selected_file.read_text(encoding="utf-8"))
        st.session_state["active_case"] = case_obj

        filtered_ints = filter_interactions_for_case(case_obj, assets["interactions"])
        default_pat = "P7（日常切片+物件锚点+轻互动回环）" if case_obj.get("project_type") == "助学" else "P8（老物件引路+陪伴式慢聊）"
        st.markdown(
            f'<span class="g06-badge">案例：{html.escape(str(case_obj["display_name"]))}'
            f'（{html.escape(str(case_obj["project_type"]))} · {html.escape(str(case_obj["province"]))}'
            f' · {html.escape(str(case_obj["age_range"]))}）</span>'
            f'<span class="g06-badge">可用互动：{len(filtered_ints)} 条</span>'
            f'<span class="g06-badge">推荐主模式：{html.escape(default_pat)}</span>',
            unsafe_allow_html=True,
        )

        with st.expander("查看档案卡事实清单与硬过滤后的候选互动"):
            c_left, c_right = st.columns(2)
            c_left.json(case_obj["facts"])
            c_right.markdown(
                "\n".join(
                    f"{n}. `{i['id']}` {i['name']}（{'/'.join(i['suitable_age'])}）"
                    for n, i in enumerate(filtered_ints, 1)
                ) or "无候选互动"
            )

        full_prompt = assemble_prompt(assets["prompt"], case_obj, filtered_ints, assets["patterns"])

        col_g1, col_g2 = st.columns(2)
        if col_g1.button(f"方式 A：API 一键生成（{provider_name}）", type="secondary"):
            if not api_key.strip():
                st.warning(f"请先在左侧填入 {cfg['env_key']}，或直接使用下方“方式 B”复制 Prompt 到豆包/Trae。")
            else:
                with st.spinner(f"正在调用 {provider_name} ({model_name}) 生成拍摄思路..."):
                    try:
                        if cfg["mode"] == "gemini":
                            plan_obj = call_gemini_plan(full_prompt, assets["gemini_schema"], api_key.strip(), model_name.strip())
                        else:
                            plan_obj = call_openai_compat_plan(full_prompt, api_key.strip(), base_url.strip(), model_name.strip())
                        st.session_state["active_plan_text"] = json.dumps(plan_obj, ensure_ascii=False, indent=2)
                        st.success("生成成功！请切换到 Tab 3 执行 14 分硬校验与一页式导出。")
                    except Exception as e:
                        st.error(f"调用失败：{e}")

        if col_g2.button("载入黄金样例 plan_A.gold.json 体验校验与导出"):
            gold = (FIXTURES_DIR / "plan_A.gold.json").read_text(encoding="utf-8")
            st.session_state["active_case"] = json.loads((FIXTURES_DIR / "case_A.json").read_text(encoding="utf-8"))
            st.session_state["active_plan_text"] = gold
            st.success("已载入小A 黄金样例，请切到 Tab 3 查看！")

        st.markdown(
            '<div class="g06-callout"><b>推荐路径：方式 B（机构零配置）</b>——无需 API Key，'
            "复制下方完整 Prompt 到豆包网页版 / 豆包工作 / Trae，再把返回的 JSON 粘回本页。</div>",
            unsafe_allow_html=True,
        )
        with st.expander("方式 B（机构零配置推荐）：复制完整 Prompt 到豆包工作 / 豆包网页版 / Trae"):
            st.text_area("完整 Prompt（Ctrl+A 全选复制后直接发给豆包或 Trae）", value=full_prompt, height=220)

        pasted_plan = st.text_area(
            "粘贴豆包 / Trae / Agent 返回的 shooting_plan JSON",
            value=st.session_state.get("active_plan_text", ""),
            height=240,
        )
        if pasted_plan.strip():
            st.session_state["active_plan_text"] = pasted_plan

    # -------------------- TAB 3: 硬校验与交付 --------------------
    with tab3:
        _step_header(
            "03",
            "14 分硬校验与一页式拍摄单交付",
            "先跑确定性硬校验，再由机构人工终审，最后导出拍摄单。",
            "shooting_plan JSON + 脱敏档案卡",
            "HTML 拍摄单 / Markdown / 剪辑场记 CSV",
        )
        plan_txt = st.session_state.get("active_plan_text", "").strip()
        case_obj = st.session_state.get("active_case")

        if not plan_txt or not case_obj:
            _empty_state(
                "还没有拍摄思路",
                "请先在 Tab 2 生成或粘贴 shooting_plan JSON，或点击“载入黄金样例”体验。",
            )
        else:
            try:
                plan_obj = json.loads(strip_json_fence(plan_txt))
            except Exception as e:
                st.error(f"拍摄思路 JSON 解析失败：{e}")
                plan_obj = None

            if plan_obj:
                report = validate_plan(
                    case_obj, plan_obj, assets["contracts"], assets["patterns"], assets["interactions"]
                )
                if report["passed"]:
                    st.success(f"硬校验通过 PASS ｜ 综合得分：{report['total_score']} / {report['max_score']}")
                else:
                    st.error(f"硬校验拦截 BLOCKED ｜ 综合得分：{report['total_score']} / {report['max_score']}（拦截项 {report['error_count']} 条）")

                rubric_items = list(report["rubric"].items())
                for start in range(0, len(rubric_items), 7):
                    chunk = rubric_items[start:start + 7]
                    cols = st.columns(len(chunk))
                    for col, (k, v) in zip(cols, chunk):
                        col.metric(k, f"{v}/2")

                if report["errors"]:
                    with st.container(border=True):
                        st.markdown("**拦截项（必须修正后才能交付）**")
                        st.markdown(
                            "\n".join(f"{n}. {e}" for n, e in enumerate(report["errors"], 1))
                        )
                if report["warnings"]:
                    with st.container(border=True):
                        st.markdown("**提醒项**")
                        st.markdown(
                            "\n".join(f"{n}. {w}" for n, w in enumerate(report["warnings"], 1))
                        )

                st.divider()
                st.markdown("#### 机构人工合规终审勾选（红线：系统不替代人工终审）")
                chk1 = st.checkbox("已核对档案卡脱敏完整，无真名、村名、学校全名、具体金额与病历信息")
                st.caption("为什么必须勾：脱敏是合规底线，系统无法替你确认原文里是否还有可识别信息。")
                chk2 = st.checkbox("已确认取得监护人/老人本人知情同意，且现场采访不含高风险追问")
                st.caption("为什么必须勾：未成年人与老人采访需要监护人同意，高风险追问可能造成二次伤害。")
                chk3 = st.checkbox("已确认无卖惨渲染与捐赠效果承诺，可供一线志愿者执行")
                st.caption("为什么必须勾：卖惨与效果承诺会同时伤害受助人与机构公信力。")

                html_str = render_html(plan_obj, case_obj)
                md_str = render_markdown(plan_obj, case_obj)
                out_case_dir = OUT_DIR / f"case_{plan_obj.get('case_id', 'draft')}"

                c_b1, c_b2, c_b3 = st.columns(3)
                if c_b1.button("一键落盘三件套（HTML + MD + 剪辑场记 CSV）", disabled=not report["passed"]):
                    render_all(plan_obj, out_case_dir, case_obj)
                    st.success(f"已导出到 `{out_case_dir}`（含 `editing_sheet.csv` 供剪辑师使用）")
                c_b2.download_button(
                    "下载手机/打印版拍摄单 (HTML)",
                    data=html_str.encode("utf-8"),
                    file_name=f"field_card_{plan_obj.get('case_id', 'plan')}.html",
                    mime="text/html",
                    disabled=not (report["passed"] and chk1 and chk2 and chk3),
                )
                c_b3.download_button(
                    "下载飞书粘贴版 (Markdown)",
                    data=md_str.encode("utf-8"),
                    file_name=f"field_card_{plan_obj.get('case_id', 'plan')}.md",
                    mime="text/markdown",
                    disabled=not (report["passed"] and chk1 and chk2 and chk3),
                )
                if not report["passed"]:
                    st.caption("提示：硬校验未通过，先修正上方拦截项，再解锁落盘与下载按钮。")
                elif not (chk1 and chk2 and chk3):
                    st.caption("提示：勾选上方 3 项人工合规确认后解锁对外下载按钮。")

                st.divider()
                st.markdown("#### 一页式拍摄单实时预览")
                st.caption("预览区高度有限；需要完整浏览或打印时，用上方「下载手机/打印版拍摄单 (HTML)」在新标签页打开。")
                components.html(html_str, height=1100, scrolling=True)

    # -------------------- TAB 4: 抖音链接拆解与反哺桌面端 --------------------
    with tab4:
        _step_header(
            "04",
            "抖音链接拆解与反哺桌面端",
            "采集高赞视频 → 切镜/转写/OCR → 汇总看板 → 反哺桌面端参考库。",
            "抖音分享链接，或飞瓜/蝉妈妈导出表",
            "拆解结构卡 + 汇总看板 + 桌面端 Skill",
        )
        decompose_dir = resolve_decompose_dir()
        if not decompose_dir:
            _empty_state(
                "未自动检测到拆解管线目录",
                "请确认 research/douyin-decompose 或 04_素材打标与爆款拆解 目录完整（含 auto_decompose.py）。",
            )
        else:
            cards_dir = decompose_dir / "cards"
            existing_cards = sorted(cards_dir.glob("*.json")) if cards_dir.is_dir() else []
            report_candidates = [
                decompose_dir / "analysis" / "reports" / "breakdown_report.html",
                decompose_dir / "breakdown_report.html",
            ]
            report_path = next((p for p in report_candidates if p.exists()), None)

            _kpi_row([
                ("已沉淀拆解结构卡", f"{len(existing_cards)}", "条"),
                ("拆解管线目录", decompose_dir.name, "脚本所在目录"),
                ("可视化看板状态", "已生成" if report_path else "待生成", "breakdown_report.html"),
            ])

            st.markdown(
                '<div class="g06-callout"><b>零依赖一体页提示：</b>除本页运行外，也可在拆解目录运行 '
                '<code>python decompose_server.py</code> 启动极速一体页（<code>127.0.0.1:8710</code>），支持实时滚动日志与同屏看板刷新。</div>',
                unsafe_allow_html=True,
            )

            path_mode = st.radio(
                "选择数据来源路径",
                [
                    "路径 B：粘贴抖音分享链接（零费用常态积累）",
                    "路径 A：上传飞瓜/蝉妈妈导出表（.csv / .xlsx）",
                    "本地视频目录重跑（扫描已下载素材）",
                ],
                horizontal=True,
            )

            links_text = ""
            uploaded_csv = None
            local_dec_dir = ""
            if path_mode.startswith("路径 B"):
                links_text = st.text_area(
                    "每行粘贴一条抖音视频链接（可直接粘带文案的抖音分享口令）",
                    height=130,
                    placeholder="例如：\nhttps://www.douyin.com/video/7514152755704073499\nhttps://v.douyin.com/xxxxxx/",
                )
            elif path_mode.startswith("路径 A"):
                uploaded_csv = st.file_uploader("上传飞瓜 / 蝉妈妈导出的高赞视频表", type=["csv", "xlsx"])
            else:
                scanned_dirs = scan_video_dirs()
                if scanned_dirs:
                    sel_dir = st.selectbox("选择工作区视频目录", scanned_dirs, format_func=lambda x: x[0], key="tab4_local_sel")
                    local_dec_dir = sel_dir[1]
                local_dec_dir = st.text_input("或手动填写本地视频目录绝对路径", value=local_dec_dir, key="tab4_local_txt")

            with st.container(border=True):
                st.caption("本次拆解参数")
                p1, p2, p3, p4 = st.columns(4)
                dec_limit = p1.number_input("本次最多处理条数", min_value=1, max_value=30, value=5, step=1)
                dec_enrich = p2.selectbox("视觉/结构提炼模式", ["auto", "doubao", "export", "skip"], index=0)
                dec_force = p3.checkbox("强制重跑已拆样本", value=False)
                dec_dry = p4.checkbox("仅演练命令（dry-run）", value=False)

            if st.button("开始自动拆解并刷新看板", type="primary"):
                cmd = [
                    sys.executable,
                    str(decompose_dir / "auto_decompose.py"),
                    "--limit", str(int(dec_limit)),
                    "--enrich", dec_enrich,
                ]
                if dec_force:
                    cmd.append("--force")
                if dec_dry:
                    cmd.append("--dry-run")

                tmp_csv_path: Path | None = None
                ready_to_run = True
                if path_mode.startswith("路径 B"):
                    if not links_text.strip() and not dec_dry:
                        st.warning("请至少粘贴一条抖音视频链接（或勾选“仅演练命令”试看流程）。")
                        ready_to_run = False
                    else:
                        links_file = decompose_dir / "links_ui.txt"
                        links_file.write_text(links_text.strip() + "\n", encoding="utf-8")
                        cmd += ["--links", str(links_file)]
                elif path_mode.startswith("路径 A"):
                    if uploaded_csv is None:
                        st.warning("请先上传飞瓜/蝉妈妈导出的 CSV/XLSX 文件。")
                        ready_to_run = False
                    else:
                        suffix = Path(uploaded_csv.name).suffix
                        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmpf:
                            tmpf.write(uploaded_csv.getvalue())
                            tmp_csv_path = Path(tmpf.name)
                        cmd += ["--csv", str(tmp_csv_path)]
                else:
                    if not local_dec_dir.strip() or not Path(local_dec_dir.strip()).is_dir():
                        st.warning("请先选择或填写有效的本地视频目录路径。")
                        ready_to_run = False
                    else:
                        cmd += ["--local-dir", local_dec_dir.strip()]

                if ready_to_run:
                    env = os.environ.copy()
                    if api_key.strip():
                        env[cfg["env_key"]] = api_key.strip()
                    with st.spinner("正在执行增量去重、抓取、PySceneDetect 切镜、OCR/转写与模式汇总..."):
                        proc = subprocess.run(
                            cmd,
                            cwd=str(decompose_dir),
                            env=env,
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            timeout=600,
                        )
                    if tmp_csv_path is not None:
                        tmp_csv_path.unlink(missing_ok=True)
                    if proc.returncode == 0:
                        st.success("拆解管线执行完成！")
                    else:
                        st.error(f"执行返回异常退出码 {proc.returncode}，请展开下方日志查看原因。")
                    with st.expander("查看本次拆解运行日志", expanded=proc.returncode != 0):
                        st.code((proc.stdout or "") + "\n" + (proc.stderr or ""), language="text")

            c_rpt1, c_rpt2 = st.columns([2, 1])
            if c_rpt2.button("🔄 仅重新聚合生成最新看板"):
                agg_py = decompose_dir / "aggregate_patterns.py"
                if agg_py.exists():
                    r_agg = subprocess.run(
                        [sys.executable, str(agg_py), "--cards-dir", str(cards_dir), "--out-dir", str(decompose_dir / "analysis" / "reports")],
                        cwd=str(decompose_dir),
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=60,
                    )
                    if r_agg.returncode == 0:
                        st.success("已基于现有拆解卡刷新可视化看板！")
                        report_path = decompose_dir / "analysis" / "reports" / "breakdown_report.html"
                    else:
                        st.error(f"刷新失败：{r_agg.stderr}")
                else:
                    st.warning("未找到 aggregate_patterns.py。")

            if report_path and report_path.exists():
                report_html = report_path.read_text(encoding="utf-8", errors="replace")
                c_rpt1.download_button(
                    "下载最新爆款规律汇总看板 (breakdown_report.html)",
                    data=report_html.encode("utf-8"),
                    file_name="breakdown_report.html",
                    mime="text/html",
                )
                with st.expander("预览爆款规律汇总看板（支持按真实度/时长/模式筛选 & 展开画面关键帧）", expanded=True):
                    st.caption("预览区高度有限；需要完整浏览时，用上方下载按钮把看板存到本地，在新标签页打开。")
                    components.html(report_html, height=1100, scrolling=True)

            st.divider()
            st.markdown("#### 一键反哺桌面端《暖阳公益视频工坊》（防止思路同质化）")
            st.caption("写入后会发生什么：会在桌面端 skills 目录生成 g06-douyin-learned-patterns.md，重启或刷新《暖阳公益视频工坊》后，AI 助手即可参考这些拆解规律；不会改动桌面端其他文件。")
            skill_md = build_learned_patterns_skill(cards_dir)
            default_skills_dir = resolve_default_skills_dir()
            target_skills_dir = st.text_input(
                "桌面端 `user-workspace/skills` 目录路径（留空则仅下载手动放入）",
                value=default_skills_dir,
            )
            c_sk1, c_sk2 = st.columns(2)
            if c_sk1.button("一键写入桌面端热加载目录", disabled=not bool(target_skills_dir.strip())):
                dst_dir = Path(target_skills_dir.strip())
                if not dst_dir.is_dir():
                    st.error(f"找不到目录：{dst_dir}")
                else:
                    dst_file = dst_dir / "g06-douyin-learned-patterns.md"
                    dst_file.write_text(skill_md, encoding="utf-8")
                    st.success(f"已写入 {dst_file}！重启或刷新桌面端《暖阳公益视频工坊》后，AI 助手即可直接参考这 {len(existing_cards)} 条拆解规律。")
            c_sk2.download_button(
                "下载热加载技能文件 (g06-douyin-learned-patterns.md)",
                data=skill_md.encode("utf-8"),
                file_name="g06-douyin-learned-patterns.md",
                mime="text/markdown",
            )

    # -------------------- TAB 5: 实拍原片打标与剪映骨架 --------------------
    with tab5:
        _step_header(
            "05",
            "实拍原片自动打标与剪映粗剪骨架",
            "拍完回传原片后，自动切镜、检测清晰度/抖动/曝光、标出可用性理由，并一键导出剪映草稿骨架。",
            "志愿者手机实拍原片文件夹 + 可选 shooting_plan JSON",
            "editing_outline.md / footage_tags.csv / 剪映粗剪草稿",
        )
        decompose_dir_t5 = resolve_decompose_dir()
        tag_script = (decompose_dir_t5 / "tag_raw_footage.py") if decompose_dir_t5 else None
        if not tag_script or not tag_script.exists():
            _empty_state(
                "未找到原片打标脚本 tag_raw_footage.py",
                "请确认 research/douyin-decompose 或 04_素材打标与爆款拆解 目录完整。",
            )
        else:
            scanned_t5 = scan_video_dirs()
            col_t5_a, col_t5_b = st.columns(2)
            sel_t5_default = ""
            if scanned_t5:
                picked = col_t5_a.selectbox("快速选择工作区实拍素材目录", scanned_t5, format_func=lambda x: x[0], key="tab5_dir_sel")
                sel_t5_default = picked[1]
            else:
                col_t5_a.info("未扫描到预设素材目录，可在右侧手动填入本地原片文件夹路径。")
            footage_dir_str = col_t5_b.text_input("实拍素材目录绝对路径", value=sel_t5_default, key="tab5_dir_txt")

            with st.container(border=True):
                st.caption("打标与剪映导出设置")
                o1, o2, o3 = st.columns(3)
                plan_choice = o1.selectbox(
                    "关联拍摄思路（用于段落映射）",
                    ["不关联（纯画质/稳定度打标）", "使用 Tab 2 当前拍摄思路 JSON", "使用小A 黄金样例 (plan_A.gold.json)"],
                )
                with_asr = o2.checkbox("启用语音转写抓取原声金句 (--with-asr)", value=False)
                export_jy = o3.checkbox("同步导出剪映粗剪草稿骨架", value=True)
                o4, o5 = st.columns(2)
                tag_out_dir = o4.text_input("打标结果输出目录", value=str(OUT_DIR / "footage_tags_ui"))
                jy_draft_name = o5.text_input("剪映草稿名称", value="G06_RoughCut_UI", disabled=not export_jy)

            if st.button("开始自动切镜打标（并生成剪映骨架）", type="primary", key="btn_run_tag"):
                fdir = Path(footage_dir_str.strip().strip('"'))
                if not fdir.is_dir():
                    st.warning("请先选择或填写有效的本地实拍视频目录路径。")
                else:
                    out_p = Path(tag_out_dir.strip())
                    out_p.mkdir(parents=True, exist_ok=True)
                    cmd_t5 = [
                        sys.executable,
                        str(tag_script),
                        "--footage-dir", str(fdir),
                        "--out-dir", str(out_p),
                    ]
                    if plan_choice.startswith("使用 Tab 2"):
                        ptxt = st.session_state.get("active_plan_text", "").strip()
                        if ptxt:
                            tmp_plan = out_p / "_active_plan_tmp.json"
                            tmp_plan.write_text(strip_json_fence(ptxt), encoding="utf-8")
                            cmd_t5 += ["--plan", str(tmp_plan)]
                        else:
                            st.warning("Tab 2 暂无拍摄思路 JSON，本次将按“不关联”模式运行。")
                    elif plan_choice.startswith("使用小A"):
                        cmd_t5 += ["--plan", str(FIXTURES_DIR / "plan_A.gold.json")]
                    if with_asr:
                        cmd_t5.append("--with-asr")
                    if export_jy:
                        jy_root = out_p / "jianying_drafts"
                        cmd_t5 += ["--export-jianying", str(jy_root), "--draft-name", jy_draft_name.strip() or "G06_RoughCut_UI"]

                    with st.spinner("正在执行 PySceneDetect 切镜与画质/曝光/抖动打标（4K 素材自动降采样加速）..."):
                        p_t5 = subprocess.run(
                            cmd_t5,
                            cwd=str(decompose_dir_t5),
                            capture_output=True,
                            text=True,
                            encoding="utf-8",
                            errors="replace",
                            timeout=600,
                        )
                    if p_t5.returncode == 0:
                        st.success("实拍原片打标完成！")
                        st.session_state["last_tag_out_dir"] = str(out_p)
                    else:
                        st.error(f"打标失败（退出码 {p_t5.returncode}），请查看日志。")
                    with st.expander("查看打标运行日志", expanded=p_t5.returncode != 0):
                        st.code((p_t5.stdout or "") + "\n" + (p_t5.stderr or ""), language="text")

            active_tag_out = Path(st.session_state.get("last_tag_out_dir", tag_out_dir.strip()))
            tags_json_p = active_tag_out / "footage_tags.json"
            outline_p = active_tag_out / "editing_outline.md"
            csv_p = active_tag_out / "footage_tags.csv"
            if tags_json_p.exists():
                try:
                    t_items = json.loads(tags_json_p.read_text(encoding="utf-8"))
                    ok_c = sum(1 for x in t_items if x.get("grade") == "可用")
                    hold_c = sum(1 for x in t_items if x.get("grade") == "待定")
                    bad_c = sum(1 for x in t_items if x.get("grade") == "不可用")
                    _kpi_row([
                        ("可用片段", str(ok_c), "可直接入剪映主轨"),
                        ("待定片段", str(hold_c), "需裁剪或转 B-Roll"),
                        ("不可用废片", str(bad_c), "过暗 / 过抖 / 过短"),
                    ])
                except Exception:
                    pass
                d1, d2 = st.columns(2)
                if outline_p.exists():
                    md_out = outline_p.read_text(encoding="utf-8", errors="replace")
                    d1.download_button("下载剪辑大纲 (editing_outline.md)", data=md_out.encode("utf-8"), file_name="editing_outline.md", mime="text/markdown")
                    with st.expander("查看实拍素材剪辑大纲与逐片段理由", expanded=True):
                        st.markdown(md_out)
                if csv_p.exists():
                    d2.download_button("下载素材打标表 (footage_tags.csv)", data=csv_p.read_bytes(), file_name="footage_tags.csv", mime="text/csv")

    # -------------------- TAB 6: 桌面端联动与 Skill 管理 --------------------
    with tab6:
        _step_header(
            "06",
            "桌面端《暖阳》联动与全功能 Skill 管理",
            "一键把 G06 助学/助老画布（含 90 秒剪辑思路）、合规 Skill 与抖音爆款规律热加载到桌面端，并核查 Trae Skill 规范。",
            "桌面端《暖阳公益视频工坊》根目录 & .trae/skills/g06-shooting-plan",
            "全套工作流 + 热加载技能 + Skill 体检评分报告",
        )
        app_root_str = st.text_input("桌面端《暖阳公益视频工坊》根目录路径", value=resolve_app_dir(), key="tab6_app_dir")
        app_root_p = Path(app_root_str.strip().strip('"')) if app_root_str.strip() else None

        if app_root_p and (app_root_p / "user-workspace").is_dir():
            checks = [
                ("P7 助学画布", (app_root_p / "user-workspace" / "workflows" / "g06-shooting-plan-canvas.json").exists()),
                ("P8 助老画布", (app_root_p / "user-workspace" / "workflows" / "g06-elderly-shooting-plan.json").exists()),
                ("脱敏合规 Skill", (app_root_p / "user-workspace" / "skills" / "g06-shooting-plan-and-compliance.md").exists()),
                ("抖音爆款反哺库", (app_root_p / "user-workspace" / "skills" / "g06-douyin-learned-patterns.md").exists()),
                ("内置 FFmpeg 引擎", (app_root_p / "resources" / "bin" / "ffmpeg.exe").exists()),
            ]
            ready_n = sum(1 for _, ok in checks if ok)
            _kpi_row([
                ("桌面端资产就绪度", f"{ready_n} / {len(checks)}", "含 P7/P8 画布、双 Skill 与 FFmpeg"),
                ("热加载工作区", "已连接", str(app_root_p.name)),
                ("当前缺失项", "无" if ready_n == len(checks) else f"{len(checks) - ready_n} 项", "点击下方按钮一键同步"),
            ])
            st.markdown(" ".join(f'<span class="g06-badge">{"✅" if ok else "⚠️"} {k}</span>' for k, ok in checks), unsafe_allow_html=True)

            hotdrop_dir = resolve_hotdrop_dir()
            if st.button("一键同步 / 热加载全部 G06 最新资产到桌面端", type="primary"):
                synced_msgs = []
                if hotdrop_dir and (hotdrop_dir / "install_to_app.ps1").exists():
                    ps_r = subprocess.run(
                        ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(hotdrop_dir / "install_to_app.ps1"), "-AppDir", str(app_root_p)],
                        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                    )
                    synced_msgs.append(ps_r.stdout.strip() or ps_r.stderr.strip())
                dd = resolve_decompose_dir()
                if dd and (dd / "cards").is_dir():
                    sk_txt = build_learned_patterns_skill(dd / "cards")
                    for sk_sub in [
                        app_root_p / "user-workspace" / "skills" / "g06-douyin-learned-patterns.md",
                        app_root_p / "resources" / "workspace" / "skills" / "g06-douyin-learned-patterns.md",
                    ]:
                        if sk_sub.parent.is_dir():
                            sk_sub.write_text(sk_txt, encoding="utf-8")
                    synced_msgs.append("已同步最新 g06-douyin-learned-patterns.md。")
                st.success("全部 G06 资产热加载完成！切回或重开桌面端《暖阳公益视频工坊》即可生效。")
                if synced_msgs:
                    st.code("\n".join(synced_msgs), language="text")
        else:
            _empty_state("未检测到桌面端 user-workspace 目录", "请填写解压后的《暖阳公益视频工坊》根目录路径。")

        st.divider()
        st.markdown("#### Trae / AgentSkills 规范体检 (`audit_skill.py`)")
        skill_dir_p = resolve_skill_dir()
        audit_py = _resolve_path(ROOT / "tools" / "audit_skill.py", ROOT / "audit_skill.py")
        if skill_dir_p and audit_py.exists():
            st.caption(f"当前 Skill 目录：`{skill_dir_p}`")
            if st.button("运行全功能 Skill 规范体检", key="btn_audit_skill"):
                r_aud = subprocess.run(
                    [sys.executable, str(audit_py), "--skill-dir", str(skill_dir_p)],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                )
                if r_aud.returncode == 0:
                    st.success("AgentSkills 规范体检全部通过！")
                else:
                    st.error("规范体检存在未通过项，请展开日志查看。")
                st.code((r_aud.stdout or "") + "\n" + (r_aud.stderr or ""), language="text")
        else:
            st.info("未在默认位置检测到 `.trae/skills/g06-shooting-plan` 或 `tools/audit_skill.py`。")

        with st.expander("G06 全工具能力与入口地图"):
            st.markdown(
                "| 模块环节 | 网页工作台入口 | 独立工具 / 桌面端入口 |\n"
                "|---|---|---|\n"
                "| 1. 原始资料离线脱敏 | **Tab 1** | `tools/mask_doc.py` ｜ Trae Skill Step 1 |\n"
                "| 2. 助学 P7 / 助老 P8 思路 | **Tab 2** | 桌面端《暖阳》「画布」5 节点流（含 90s 剪辑思路） |\n"
                "| 3. 14 分硬校验与拍摄单 | **Tab 3** | `validate_plan.py` + `render_field_card.py` |\n"
                "| 4. 抖音链接 / 飞瓜拆解反哺 | **Tab 4** | 零依赖一体页 `python decompose_server.py` (8710) |\n"
                "| 5. 实拍原片打标 & 剪映骨架 | **Tab 5** | `tag_raw_footage.py` |\n"
                "| 6. 桌面端热加载与成片精剪 | **Tab 6** | 桌面端 `暖阳公益视频工坊.exe`（刘慧涛 v2 引擎） |"
            )


if __name__ == "__main__":
    main()
