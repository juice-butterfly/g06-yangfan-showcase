#!/usr/bin/env python3
"""
G06 Agent Skill 规范核查与打包工具 (audit_skill.py)
综合对齐以下 GitHub 开源规范与校验规则：
  - agentskills/agentskills (AgentSkills.io 官方规范)
  - anthropics/skills (skill-creator / quick_validate.py)
  - Flash-Brew-Digital/validate-skill & Skillmark Lint (断链/命名/Frontmatter 检查)
  - joozio/claude-skill-auditor (安全与外泄风险扫描)
"""
import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Any

import yaml

KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
LOCAL_REF_RE = re.compile(r"`((?:scripts|references|assets|evals)/[A-Za-z0-9_.\-/]+)`")
SECRET_PATTERNS = [
    ("疑似硬编码 API Key", re.compile(r"(?:sk-[A-Za-z0-9]{20,}|AIza[0-9A-Za-z\-_]{30,})")),
    ("疑似管道远程执行", re.compile(r"(?:curl|wget)\s+[^\n|]+\|\s*(?:sh|bash|powershell|iex)", re.IGNORECASE)),
    ("疑似手机号残留", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("疑似身份证号残留", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
]


def parse_frontmatter(raw_bytes: bytes) -> tuple[dict[str, Any] | None, str, list[str]]:
    errs: list[str] = []
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        errs.append("[E001 编码] SKILL.md 含 UTF-8 BOM，Windows 编辑器常见坑，会导致部分 Agent 解析 Frontmatter 失败")
    text = raw_bytes.decode("utf-8-sig")
    if not text.startswith("---\n") and not text.startswith("---\r\n"):
        errs.append("[E002 Frontmatter] SKILL.md 未以 YAML Frontmatter (---) 开头")
        return None, text, errs
    parts = re.split(r"^---\s*$", text, maxsplit=2, flags=re.MULTILINE)
    if len(parts) < 3:
        errs.append("[E003 Frontmatter] YAML Frontmatter 缺少结束分隔线 ---")
        return None, text, errs
    try:
        fm = yaml.safe_load(parts[1])
        if not isinstance(fm, dict):
            errs.append("[E004 Frontmatter] YAML Frontmatter 解析结果不是字典对象")
            return None, parts[2], errs
    except Exception as e:
        errs.append(f"[E005 Frontmatter] YAML 语法解析失败: {e}")
        return None, parts[2], errs
    return fm, parts[2], errs


def audit_skill(skill_dir: Path) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    passed_checks: list[str] = []

    skill_md = skill_dir / "SKILL.md"
    if not skill_md.exists():
        return {"passed": False, "score": 0, "max_score": 100, "errors": ["缺少必需文件 SKILL.md"], "warnings": [], "passed_checks": []}

    raw_bytes = skill_md.read_bytes()
    fm, body, fm_errs = parse_frontmatter(raw_bytes)
    errors.extend(fm_errs)

    if fm:
        passed_checks.append("UTF-8 无 BOM + 合法 YAML Frontmatter")
        name = fm.get("name")
        desc = fm.get("description")

        # 1. name 规范
        if not isinstance(name, str) or not name.strip():
            errors.append("[E010 命名] 缺少 name 字段")
        else:
            if not KEBAB_RE.match(name) or len(name) > 64:
                errors.append(f"[E011 命名] name='{name}' 不符合 kebab-case 或超过 64 字符")
            if name != skill_dir.name:
                errors.append(f"[E012 目录一致] name='{name}' 与目录名 '{skill_dir.name}' 不一致")
            else:
                passed_checks.append(f"name='{name}' 符合 kebab-case 且与目录名一致")

        # 2. description 触发质量规范
        if not isinstance(desc, str) or not desc.strip():
            errors.append("[E020 描述] 缺少 description 字段（或被 YAML 误解析为列表）")
        else:
            dlen = len(desc.strip())
            if dlen < 30:
                warnings.append(f"[W021 触发率] description 仅 {dlen} 字，可能触发不足")
            elif dlen > 1024:
                errors.append(f"[E022 描述超长] description 长度 {dlen} 超过 AgentSkills 1024 字符上限")
            else:
                passed_checks.append(f"description 长度适中 ({dlen} 字符)")
            if not any(k in desc for k in ("不要", "不适用", "禁止", "Do NOT", "not for")):
                warnings.append("[W023 边界] 建议在 description 中补一句负面边界（什么情况不要触发）")
            else:
                passed_checks.append("description 包含明确的触发与非触发边界")

    # 3. 渐进式披露体积控制 (< 500 行)
    body_lines = [ln for ln in body.splitlines()]
    if len(body_lines) > 500:
        warnings.append(f"[W030 渐进披露] 正文 {len(body_lines)} 行，超过 500 行推荐上限，建议拆入 references/")
    else:
        passed_checks.append(f"SKILL.md 正文精炼 ({len(body_lines)} 行 <= 500 行)")

    # 4. 内部文件引用完整性（断链检查）
    refs = sorted(set(LOCAL_REF_RE.findall(body)))
    broken_refs = [r for r in refs if not (skill_dir / r).exists()]
    if broken_refs:
        for br in broken_refs:
            errors.append(f"[E040 断链] 正文引用的内置资源不存在: {br}")
    elif refs:
        passed_checks.append(f"全部 {len(refs)} 处内置资源引用均有效且自包含")

    # 检查是否存在硬编码工作区外绝对/上层路径导致打包断链
    if re.search(r"(?:[A-Za-z]:\\|\.\./)", body):
        warnings.append("[W041 可移植性] 正文含绝对盘符或 ../ 上层路径，跨机器安装时可能失效")
    else:
        passed_checks.append("零绝对盘符或上层路径依赖（可移植）")

    # 5. 安全与隐私扫描（覆盖 Skill 内所有文本文件）
    for f in skill_dir.rglob("*"):
        if not f.is_file() or f.suffix.lower() not in (".md", ".py", ".json", ".txt", ".yaml", ".yml"):
            continue
        content = f.read_text(encoding="utf-8", errors="ignore")
        rel = f.relative_to(skill_dir)
        for label, pat in SECRET_PATTERNS:
            if pat.search(content):
                errors.append(f"[E050 安全] {rel} 命中 {label}")
    if not any("[E050 安全]" in e for e in errors):
        passed_checks.append("安全与隐私扫描通过（0 硬编码密钥/远程执行/PII）")

    # 6. 评测集与安装说明（对标 anthropics/skills 与训练营提交）
    evals_file = skill_dir / "evals" / "evals.json"
    if evals_file.exists():
        try:
            ev = json.loads(evals_file.read_text(encoding="utf-8"))
            n_eval = len(ev.get("evals", []))
            if n_eval >= 3:
                passed_checks.append(f"包含 evals/evals.json（{n_eval} 条评测用例）")
            else:
                warnings.append(f"[W060 评测集] evals/evals.json 仅 {n_eval} 条用例，建议至少 3 条")
        except Exception as e:
            errors.append(f"[E061 评测集] evals/evals.json 解析失败: {e}")
    else:
        warnings.append("[W060 评测集] 缺少 evals/evals.json 测试用例集")

    if (skill_dir / "INSTALL.md").exists():
        passed_checks.append("包含 INSTALL.md（安装与调用说明）")
    else:
        warnings.append("[W062 交付说明] 建议补充 INSTALL.md 方便机构安装与训练营提交")

    score = max(0, 100 - len(errors) * 20 - len(warnings) * 5)
    return {
        "skill_dir": str(skill_dir),
        "passed": len(errors) == 0,
        "score": score,
        "max_score": 100,
        "errors": errors,
        "warnings": warnings,
        "passed_checks": passed_checks,
    }


def pack_skill_zip(skill_dir: Path, out_zip: Path) -> Path:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(skill_dir.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts and ".local_private" not in f.parts:
                arcname = Path(skill_dir.name) / f.relative_to(skill_dir)
                zf.write(f, arcname=str(arcname))
    return out_zip


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Agent Skill 规范核查与打包工具")
    parser.add_argument("--skill-dir", required=True, help="待核查 Skill 目录路径")
    parser.add_argument("--pack-zip", help="可选：核查通过后自动打包为交付 .zip 路径")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    skill_dir = Path(args.skill_dir).resolve()
    res = audit_skill(skill_dir)

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        status = "PASS (通过)" if res["passed"] else "FAIL (未通过)"
        print(f"=== Skill 体检报告：{skill_dir.name} | {status} | 得分 {res['score']}/100 ===")
        for ok in res["passed_checks"]:
            print(f"  [OK] {ok}")
        for w in res["warnings"]:
            print(f"  [WARN] {w}")
        for e in res["errors"]:
            print(f"  [ERR] {e}")

    if args.pack_zip:
        if not res["passed"]:
            print("核查未通过，取消打包。")
            sys.exit(1)
        zpath = pack_skill_zip(skill_dir, Path(args.pack_zip).resolve())
        print(f"[PACKED] 交付包已生成：{zpath} ({zpath.stat().st_size / 1024:.1f} KB)")

    sys.exit(0 if res["passed"] else 1)


if __name__ == "__main__":
    main()
