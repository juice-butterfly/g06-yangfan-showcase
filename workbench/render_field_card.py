#!/usr/bin/env python3
"""
G06 一页式拍摄单与剪辑场记渲染器 (v0.2)
将通过校验的 shooting_plan.json 一键渲染为：
  1. field_card.html  —— 手机竖屏自适应 + A4 打印友好的志愿者现场拍摄单（带勾选框与红线警示）
  2. field_card.md    —— 可直接粘贴至飞书文档/微信群的 Markdown 版
  3. editing_sheet.csv —— 给剪辑师/队友直接使用的场记表（UTF-8-SIG，Excel 无乱码）
"""
import argparse
import csv
import html
import json
import sys
from pathlib import Path
from typing import Any

PRIORITY_LABEL = {
    "must_have": ("必拍", "#c62828", "#ffebee"),
    "nice_to_have": ("选拍", "#1565c0", "#e3f2fd"),
    "b_roll": ("空镜", "#2e7d32", "#e8f5e9"),
}


def esc(s: Any) -> str:
    return html.escape(str(s if s is not None else ""))


def render_markdown(plan: dict[str, Any], case: dict[str, Any] | None = None) -> str:
    case_id = plan.get("case_id", "")
    ptype = plan.get("project_type", "助学")
    display_name = (case or {}).get("display_name", f"案例 {case_id}")
    province = (case or {}).get("province", "")
    age_info = f"{(case or {}).get('grade', '')} / {(case or {}).get('age_range', '')}".strip(" /")
    primary = (plan.get("selected_patterns") or {}).get("primary") or {}
    supporting = (plan.get("selected_patterns") or {}).get("supporting")
    rec = plan.get("recommended_interaction") or {}
    backups = plan.get("backup_interactions") or []
    eh = plan.get("editing_handoff") or {}

    lines = [
        f"# 公益短视频一页式现场拍摄单（{display_name} · {ptype}）",
        "",
        f"> **案例编号**：`{case_id}` | **区域/年龄**：{province} {age_info} | **版本**：`v{plan.get('version', '0.2')}`",
        "",
        "## 一、一句话主线与拍摄原则",
        f"- **一句话主线**：{plan.get('one_line_story', '')}",
        f"- **目标观众**：{plan.get('audience', '')}",
        f"- **核心感受**：{plan.get('objective', '')}",
        f"- **采用结构**：主模式 `{primary.get('pattern_id')}` {primary.get('name')}"
        + (f" + 辅助 `{supporting.get('pattern_id')}` {supporting.get('name')}" if supporting else ""),
        "- **志愿者现场铁律**：1 人 1 手机 9:16 竖屏自然光；**志愿者不出镜、不指挥重拍、不诱导哭泣或感谢**。",
        "",
        "## 二、核心互动方案",
        f"- **推荐互动**：`{rec.get('interaction_id')}` **{rec.get('name')}**（依据 `{', '.join(rec.get('fact_refs', []))}`）",
        f"  - 适配理由：{rec.get('why_this_case')}",
        f"  - 现场做法：{rec.get('what_happens')}",
        f"  - 害羞/拒绝兜底：{rec.get('fallback_if_refused', '尊重意愿立刻停止或切物件空镜')}",
        f"  - 风险提示：{rec.get('risk_notes')}",
    ]
    for i, b in enumerate(backups, 1):
        lines.append(
            f"- **备选 {i}**：`{b.get('interaction_id')}` **{b.get('name')}** —— {b.get('what_happens')}（依据 `{', '.join(b.get('fact_refs', []))}`）"
        )

    lines += [
        "",
        "## 三、现场分镜清单（按拍摄顺序勾选）",
        "| 勾选 | # | 级别 | 段落 | 场景 | 景别与动作 | 构图与收音 | 志愿者禁区 | 时长 | 兜底镜头 | 事实 |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in plan.get("shot_list") or []:
        plabel = PRIORITY_LABEL.get(s.get("priority", "must_have"), ("必拍", "", ""))[0]
        lines.append(
            f"| ☐ | {s.get('no')} | **{plabel}** | {s.get('segment_ref')} | {s.get('scene')} | "
            f"{s.get('shot')} | {s.get('framing_and_audio')} | {s.get('volunteer_behavior')} | "
            f"{s.get('duration_sec')}s | {s.get('fallback_shot')} | `{','.join(s.get('fact_refs', []))}` |"
        )

    lines += ["", "## 四、采访问题（绿灯可问 vs 红灯禁问）"]
    for q in plan.get("interview_questions") or []:
        if q.get("avoid"):
            alt = f" → 安全替代：「{q.get('safe_alternative')}」" if q.get("safe_alternative") else ""
            lines.append(f"- 🚫 **禁止问 [{q.get('id')}]**（对{q.get('ask_whom')}）：{q.get('question')}（原因：{q.get('purpose')}）{alt}")
        else:
            lines.append(f"- ✅ **[{q.get('id')}]**（问{q.get('ask_whom')}）：{q.get('question')} *（目的：{q.get('purpose')}）*")

    lines += ["", "## 五、90 秒成片节奏与剪辑交接"]
    for seg in plan.get("structure_90s") or []:
        snos = ", ".join(f"#{n}" for n in seg.get("shot_nos", []))
        lines.append(
            f"- **{seg.get('segment_id')} ({seg.get('segment')} / {seg.get('duration_sec')}s)** [{seg.get('emotion')}]：{seg.get('content')}（对应分镜：{snos}）"
        )
    if eh:
        lines += [
            f"- **素材命名规范**：`{eh.get('clip_naming_rule', '')}`",
            f"- **剪辑节奏提示**：{eh.get('editing_pacing_notes', '')}",
            "- **字幕短句参考**：",
        ]
        for h in eh.get("subtitle_hooks") or []:
            lines.append(f"  - `{h.get('segment_id')}`：{h.get('text')}（依据 `{','.join(h.get('fact_refs', []))}`）")

    lines += ["", "## 六、合规红线与现场补问缺口"]
    for note in plan.get("compliance_notes") or []:
        lines.append(f"- ☐ {note}")
    missing = plan.get("missing_info") or []
    if missing:
        lines.append(f"- **待现场温和核实的资料缺口**：{'、'.join(missing)}")

    return "\n".join(lines) + "\n"


def render_html(plan: dict[str, Any], case: dict[str, Any] | None = None) -> str:
    case_id = plan.get("case_id", "")
    ptype = plan.get("project_type", "助学")
    display_name = (case or {}).get("display_name", f"案例 {case_id}")
    province = (case or {}).get("province", "")
    age_info = f"{(case or {}).get('grade', '')} {(case or {}).get('age_range', '')}".strip()
    primary = (plan.get("selected_patterns") or {}).get("primary") or {}
    supporting = (plan.get("selected_patterns") or {}).get("supporting")
    rec = plan.get("recommended_interaction") or {}
    backups = plan.get("backup_interactions") or []
    eh = plan.get("editing_handoff") or {}

    shot_cards_html = []
    for s in plan.get("shot_list") or []:
        plabel, pfg, pbg = PRIORITY_LABEL.get(s.get("priority", "must_have"), ("必拍", "#c62828", "#ffebee"))
        facts = " ".join(f'<span class="tag fact">{esc(f)}</span>' for f in s.get("fact_refs", []))
        shot_cards_html.append(f"""
        <div class="shot-card">
          <div class="shot-head">
            <label class="chk-wrap"><input type="checkbox"> <strong>镜 #{esc(s.get('no'))} · {esc(s.get('scene'))}</strong></label>
            <div class="badges">
              <span class="tag" style="color:{pfg};background:{pbg};">{plabel}</span>
              <span class="tag seg">{esc(s.get('segment_ref'))}</span>
              <span class="tag dur">{esc(s.get('duration_sec'))}s</span>
              {facts}
            </div>
          </div>
          <div class="shot-body">
            <div><strong>画面动作：</strong>{esc(s.get('shot'))}</div>
            <div><strong>构图收音：</strong>{esc(s.get('framing_and_audio'))}</div>
            <div class="warn-line"><strong>志愿者禁区：</strong>{esc(s.get('volunteer_behavior'))}</div>
            <div class="muted"><strong>拍不到兜底：</strong>{esc(s.get('fallback_shot'))} ｜ <strong>提示：</strong>{esc(s.get('notes'))}</div>
          </div>
        </div>
        """)

    q_ok_html = []
    q_ban_html = []
    for q in plan.get("interview_questions") or []:
        if q.get("avoid"):
            alt = f"<div class='alt'>安全替代：{esc(q.get('safe_alternative'))}</div>" if q.get("safe_alternative") else ""
            q_ban_html.append(
                f"<li><strong>[{esc(q.get('id'))}] 禁问（{esc(q.get('ask_whom'))}）：</strong>{esc(q.get('question'))}"
                f"<div class='muted'>原因：{esc(q.get('purpose'))}</div>{alt}</li>"
            )
        else:
            q_ok_html.append(
                f"<li><label><input type='checkbox'> <strong>[{esc(q.get('id'))}]（问{esc(q.get('ask_whom'))}）：</strong>{esc(q.get('question'))}</label>"
                f"<div class='muted'>目的：{esc(q.get('purpose'))}</div></li>"
            )

    seg_rows = []
    for seg in plan.get("structure_90s") or []:
        snos = ", ".join(f"#{n}" for n in seg.get("shot_nos", []))
        seg_rows.append(
            f"<tr><td><strong>{esc(seg.get('segment_id'))}</strong><br>{esc(seg.get('segment'))}</td>"
            f"<td>{esc(seg.get('emotion'))}</td><td>{esc(seg.get('content'))}</td><td>{esc(snos)}</td></tr>"
        )

    sub_items = "".join(
        f"<li><strong>{esc(h.get('segment_id'))}：</strong>{esc(h.get('text'))} "
        f"<span class='tag fact'>{esc(','.join(h.get('fact_refs', [])))}</span></li>"
        for h in (eh.get("subtitle_hooks") or [])
    )

    backup_html = "".join(
        f"<li><strong>备选 {i}：{esc(b.get('name'))}</strong>（{esc(b.get('interaction_id'))}）— {esc(b.get('what_happens'))}</li>"
        for i, b in enumerate(backups, 1)
    )

    compliance_html = "".join(
        f"<li><label><input type='checkbox'> {esc(c)}</label></li>"
        for c in (plan.get("compliance_notes") or [])
    )
    missing_txt = "、".join(plan.get("missing_info") or []) or "无"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>一页式现场拍摄单 - {esc(display_name)}</title>
<style>
  :root {{ --ink:#1f2937; --muted:#4b5563; --line:#d1d5db; --accent:#0f766e; --danger:#b91c1c; --bg:#f9fafb; }}
  * {{ box-sizing:border-box; }}
  body {{ font-family:-apple-system,BlinkMacSystemFont,"Microsoft YaHei","PingFang SC",sans-serif; color:var(--ink); background:var(--bg); margin:0; padding:16px; line-height:1.5; }}
  .wrap {{ max-width:900px; margin:0 auto; background:#fff; padding:20px 24px; border-radius:10px; box-shadow:0 1px 4px rgba(0,0,0,.08); }}
  header {{ border-bottom:2px solid var(--accent); padding-bottom:10px; margin-bottom:14px; display:flex; justify-content:space-between; align-items:flex-end; flex-wrap:wrap; gap:8px; }}
  h1 {{ font-size:20px; margin:0; color:#111827; }}
  .meta {{ font-size:13px; color:var(--muted); }}
  .print-btn {{ background:var(--accent); color:#fff; border:none; padding:6px 12px; border-radius:6px; cursor:pointer; font-size:13px; }}
  .story-box {{ background:#f0fdfa; border-left:4px solid var(--accent); padding:10px 14px; border-radius:4px; margin-bottom:14px; }}
  .story-main {{ font-size:16px; font-weight:700; margin-bottom:4px; }}
  h2 {{ font-size:15px; margin:16px 0 8px; padding-left:8px; border-left:3px solid var(--accent); }}
  .grid-2 {{ display:grid; grid-template-columns:1fr 1fr; gap:12px; }}
  @media (max-width:720px) {{ .grid-2 {{ grid-template-columns:1fr; }} body {{ padding:8px; }} .wrap {{ padding:14px; }} }}
  .card {{ border:1px solid var(--line); border-radius:8px; padding:10px 12px; }}
  .danger-card {{ border:1px solid #fecaca; background:#fef2f2; border-radius:8px; padding:10px 12px; }}
  .danger-card h3 {{ margin:0 0 6px; font-size:14px; color:var(--danger); }}
  .shot-card {{ border:1px solid var(--line); border-radius:8px; padding:10px 12px; margin-bottom:8px; break-inside:avoid; }}
  .shot-head {{ display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:6px; margin-bottom:6px; }}
  .chk-wrap {{ cursor:pointer; font-size:14px; }}
  .badges {{ display:flex; gap:5px; flex-wrap:wrap; }}
  .tag {{ font-size:11px; padding:2px 7px; border-radius:99px; font-weight:600; }}
  .tag.seg {{ background:#f3f4f6; color:#374151; }}
  .tag.dur {{ background:#fef3c7; color:#92400e; }}
  .tag.fact {{ background:#ecfdf5; color:#065f46; }}
  .shot-body {{ font-size:13px; }}
  .warn-line {{ color:var(--danger); }}
  .muted {{ color:var(--muted); font-size:12px; }}
  .alt {{ color:#065f46; font-size:12px; margin-top:2px; }}
  ul {{ margin:4px 0; padding-left:18px; font-size:13px; }}
  li {{ margin-bottom:5px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ border:1px solid var(--line); padding:6px 8px; text-align:left; vertical-align:top; }}
  th {{ background:#f3f4f6; }}
  @media print {{
    body {{ background:#fff; padding:0; }}
    .wrap {{ box-shadow:none; padding:0; max-width:none; }}
    .print-btn {{ display:none; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>公益现场拍摄单 · {esc(display_name)}（{esc(ptype)}）</h1>
      <div class="meta">案例编号：{esc(case_id)} ｜ {esc(province)} {esc(age_info)} ｜ 模式：{esc(primary.get('pattern_id'))} {esc(primary.get('name'))}{(' + ' + esc(supporting.get('pattern_id'))) if supporting else ''}</div>
    </div>
    <button class="print-btn" onclick="window.print()">打印 / 存为 PDF</button>
  </header>

  <div class="story-box">
    <div class="story-main">主线：{esc(plan.get('one_line_story'))}</div>
    <div class="meta">目标感受：{esc(plan.get('objective'))} ｜ <strong>铁律：9:16 竖屏自然光，志愿者不出镜、不指挥重拍、不诱导哭泣或感谢</strong></div>
  </div>

  <h2>一、核心互动（推荐 + 备选）</h2>
  <div class="card">
    <div><strong>推荐互动：{esc(rec.get('name'))}</strong>（{esc(rec.get('interaction_id'))} · 事实 {esc(','.join(rec.get('fact_refs', [])))}）</div>
    <div style="font-size:13px;margin-top:4px;"><strong>玩法：</strong>{esc(rec.get('what_happens'))}</div>
    <div style="font-size:13px;"><strong>理由：</strong>{esc(rec.get('why_this_case'))}</div>
    <div class="alt"><strong>害羞/拒绝兜底：</strong>{esc(rec.get('fallback_if_refused', '尊重意愿立刻停止'))}</div>
    <div class="warn-line" style="font-size:12px;margin-top:3px;"><strong>风险提示：</strong>{esc(rec.get('risk_notes'))}</div>
    <ul style="margin-top:6px;">{backup_html}</ul>
  </div>

  <h2>二、现场分镜清单（拍完一条打勾一条）</h2>
  {''.join(shot_cards_html)}

  <h2>三、采访提纲（先看红框，再开口）</h2>
  <div class="grid-2">
    <div class="card">
      <h3 style="margin:0 0 6px;font-size:14px;color:#065f46;">✅ 推荐温和提问</h3>
      <ul>{''.join(q_ok_html)}</ul>
    </div>
    <div class="danger-card">
      <h3>🚫 现场严禁提问（红线）</h3>
      <ul>{''.join(q_ban_html) or '<li>严禁追问疾病、收入、死亡、离异或家庭隐私</li>'}</ul>
    </div>
  </div>

  <h2>四、90 秒成片节奏与剪辑交接</h2>
  <table>
    <thead><tr><th style="width:18%;">段落</th><th style="width:16%;">情绪</th><th>内容</th><th style="width:16%;">对应分镜</th></tr></thead>
    <tbody>{''.join(seg_rows)}</tbody>
  </table>
  <div class="card" style="margin-top:8px;font-size:13px;">
    <div><strong>素材命名规范：</strong><code>{esc(eh.get('clip_naming_rule', ''))}</code></div>
    <div><strong>剪辑节奏提示：</strong>{esc(eh.get('editing_pacing_notes', ''))}</div>
    <div style="margin-top:4px;"><strong>字幕短句参考：</strong><ul>{sub_items}</ul></div>
  </div>

  <h2>五、拍摄前人工确认与资料缺口</h2>
  <div class="card">
    <ul>{compliance_html}</ul>
    <div class="muted" style="margin-top:6px;"><strong>待温和核实的资料缺口（切勿脑补）：</strong>{esc(missing_txt)}</div>
  </div>
</div>
</body>
</html>
"""


def render_editing_csv(plan: dict[str, Any], out_csv: Path) -> None:
    case_id = plan.get("case_id", "CASE")
    seg_map = {seg.get("segment_id"): seg for seg in (plan.get("structure_90s") or [])}
    hook_map: dict[str, list[str]] = {}
    for h in (plan.get("editing_handoff") or {}).get("subtitle_hooks", []):
        hook_map.setdefault(h.get("segment_id", ""), []).append(h.get("text", ""))

    fieldnames = [
        "镜头号", "建议素材文件名", "优先级", "对应段落", "段落时长(s)", "段落情绪",
        "场景", "景别与画面动作", "构图与收音", "志愿者禁区", "建议素材时长(s)",
        "兜底镜头", "依据事实", "字幕短句参考", "现场备注",
    ]
    with open(out_csv, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for s in plan.get("shot_list") or []:
            no = int(s.get("no", 0))
            seg_id = s.get("segment_ref", "")
            seg = seg_map.get(seg_id, {})
            safe_scene = "".join(ch for ch in str(s.get("scene", "")) if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")[:12]
            plabel = PRIORITY_LABEL.get(s.get("priority", "must_have"), ("必拍", "", ""))[0]
            writer.writerow({
                "镜头号": no,
                "建议素材文件名": f"CASE_{case_id}_S{no:02d}_{safe_scene}.mp4",
                "优先级": plabel,
                "对应段落": f"{seg_id} ({seg.get('segment', '')})",
                "段落时长(s)": seg.get("duration_sec", ""),
                "段落情绪": seg.get("emotion", ""),
                "场景": s.get("scene", ""),
                "景别与画面动作": s.get("shot", ""),
                "构图与收音": s.get("framing_and_audio", ""),
                "志愿者禁区": s.get("volunteer_behavior", ""),
                "建议素材时长(s)": s.get("duration_sec", ""),
                "兜底镜头": s.get("fallback_shot", ""),
                "依据事实": ",".join(s.get("fact_refs", [])),
                "字幕短句参考": " / ".join(hook_map.get(seg_id, [])),
                "现场备注": s.get("notes", ""),
            })


def render_all(plan: dict[str, Any], out_dir: Path, case: dict[str, Any] | None = None) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / "field_card.html"
    md_path = out_dir / "field_card.md"
    csv_path = out_dir / "editing_sheet.csv"
    html_path.write_text(render_html(plan, case), encoding="utf-8")
    md_path.write_text(render_markdown(plan, case), encoding="utf-8")
    render_editing_csv(plan, csv_path)
    return {"html": html_path, "md": md_path, "csv": csv_path}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="将 shooting_plan.json 渲染为一页式拍摄单与剪辑场记表")
    parser.add_argument("--plan", required=True, help="shooting_plan JSON 路径")
    parser.add_argument("--case", help="可选：对应 case_card JSON 路径")
    parser.add_argument("--out", required=True, help="输出目录")
    args = parser.parse_args()

    plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
    case = json.loads(Path(args.case).read_text(encoding="utf-8")) if args.case else None
    paths = render_all(plan, Path(args.out), case)
    for k, p in paths.items():
        print(f"已生成 [{k}]: {p}")


if __name__ == "__main__":
    main()
