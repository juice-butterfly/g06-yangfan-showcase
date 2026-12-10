#!/usr/bin/env python3
"""
G06 拍摄思路确定性硬校验脚本 (v0.2)
负责把 LLM 自检替换为代码级硬门槛：
  1. JSON Schema 结构校验（contracts.json v0.2）
  2. 100% 事实编号闭环校验（fact_refs ⊆ case_card.facts）
  3. 互动库 / 模式库 ID 合法性与项目类型（助学/助老）匹配校验
  4. 分镜与 90s 段落双向映射 + 时长守恒 + 必拍镜头数量校验
  5. 隐私 PII 正则扫描 + 反卖惨禁用词 + 高风险采访词拦截
  6. 输出 14 分量化验收表与可机读 JSON 报告
"""
import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parent


def _resolve_path(*candidates: Path) -> Path:
    for p in candidates:
        if p.exists():
            return p
    return candidates[0]


DEFAULT_CONTRACTS = _resolve_path(
    ROOT / "contracts.json",
    ROOT.parent / "02_契约与知识库" / "contracts.json",
    ROOT.parent / "references" / "contracts.json",
)
DEFAULT_PATTERNS = _resolve_path(
    ROOT / "pattern_library_v0.2.json",
    ROOT.parent / "02_契约与知识库" / "pattern_library_v0.2.json",
    ROOT.parent / "references" / "pattern_library_v0.2.json",
)
DEFAULT_INTERACTIONS = _resolve_path(
    ROOT / "interaction_library_v1.json",
    ROOT.parent / "02_契约与知识库" / "interaction_library_v1.json",
    ROOT.parent / "references" / "interaction_library_v1.json",
)

PII_PATTERNS = [
    ("手机号", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("身份证号", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("银行卡号", re.compile(r"(?<!\d)(?:62|4\d|5[1-5])\d{14,17}(?!\d)")),
    ("微信/QQ号", re.compile(r"(?:微信|微信号|WX|wx|QQ|qq)(?:号)?[:：\s]*[A-Za-z0-9_\-]{5,24}")),
    ("医保/社保/病历号", re.compile(r"(?:病历号|住院号|医保号|医保编号|社保卡号|社保号)[:：\s]*[A-Za-z0-9\-]{4,24}")),
    ("床位号", re.compile(r"(?:床位号[:：\s]*[A-Za-z0-9\-]+|\d{1,3}\s*号?床)")),
    ("楼栋/门牌号", re.compile(r"\d{1,3}\s*(?:栋|幢|号楼|单元)\s*\d{1,4}\s*(?:室|号)")),
    ("具体金额", re.compile(r"\d+(?:\.\d+)?\s*(?:万元|万块|元|块钱|人民币)")),
    ("精确出生日期", re.compile(r"(?:19|20)\d{2}\s*[年\-/\.]\s*\d{1,2}\s*[月\-/\.]\s*\d{1,2}\s*日?")),
    ("具体学校名", re.compile(r"(?<!某)(?<!这所)(?<!该)(?<!本地)[\u4e00-\u9fff]{2,8}(?:实验小学|中心小学|初级中学|高级中学|职业中学|第一小学|第二小学|第一中学|第二中学)")),
    ("具体医院名", re.compile(r"(?<!当地)(?<!本地)(?<!某)[\u4e00-\u9fff]{1,10}(?:人民医院|中心医院|儿童医院|附属医院|中医院|州医院|县医院|市医院|卫生院)")),
    ("具体村镇名", re.compile(r"(?<!某)(?<!乡)(?<!本)(?<!该)(?<!进)(?<!出)[\u4e00-\u9fff]{2,5}(?:村委会|自然村|行政村)")),
]

BANNED_CLICHES = [
    "可怜", "惨不忍睹", "令人心碎", "救命", "求求大家",
    "不转不是", "改变命运", "倾家荡产", "生不如死",
    "遍体鳞伤", "撑不住", "寒门逆袭", "全村希望", "道德绑架",
]

RISKY_INTERVIEW_KEYWORDS = [
    "什么病", "残疾", "死", "去世", "离婚", "离异", "抛弃", "遗弃",
    "家暴", "打你", "很穷", "多苦", "苦不苦", "够不够花", "多少钱",
    "可怜吗", "想不想爸爸妈妈", "多久见一次",
]

ACTION_SAFETY_BANNED = [
    "哭泣", "落泪", "流泪", "下跪", "磕头", "拥抱陌生人",
    "念感谢词", "对着镜头感谢", "脱衣", "换衣服", "洗澡", "医疗检查",
]


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def collect_strings(obj: Any, path_prefix: str = "") -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if isinstance(obj, str):
        out.append((path_prefix, obj))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            out.extend(collect_strings(item, f"{path_prefix}[{idx}]"))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            sub = f"{path_prefix}.{k}" if path_prefix else k
            out.extend(collect_strings(v, sub))
    return out


def validate_plan(
    case: dict[str, Any],
    plan: dict[str, Any],
    contracts: dict[str, Any],
    patterns_doc: dict[str, Any] | None = None,
    interactions_list: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []

    # 1. JSON Schema 校验
    schema = {
        "$schema": contracts.get("$schema", "https://json-schema.org/draft/2020-12/schema"),
        "$defs": contracts.get("$defs", {}),
        "$ref": "#/$defs/shooting_plan",
    }
    validator = Draft202012Validator(schema)
    schema_errors = sorted(validator.iter_errors(plan), key=lambda e: list(e.path))
    for err in schema_errors:
        loc = ".".join(str(p) for p in err.path) or "<root>"
        errors.append(f"[Schema] {loc}: {err.message}")

    # 2. 项目类型与基础一致性
    case_type = case.get("project_type", "助学")
    plan_type = plan.get("project_type")
    if plan_type and plan_type != case_type:
        errors.append(f"[类型不匹配] 档案卡为 {case_type}，但拍摄思路为 {plan_type}")

    # 3. 事实编号 100% 闭环校验
    valid_fact_ids = {f["id"] for f in case.get("facts", []) if isinstance(f, dict) and "id" in f}
    fact_errors: list[str] = []

    def check_fact_refs(refs: Any, owner: str) -> None:
        if not isinstance(refs, list) or len(refs) == 0:
            fact_errors.append(f"{owner} 缺少 fact_refs")
            return
        for fid in refs:
            if fid not in valid_fact_ids:
                fact_errors.append(f"{owner} 引用了档案卡不存在的事实编号: {fid}")

    rec_int = plan.get("recommended_interaction") or {}
    check_fact_refs(rec_int.get("fact_refs"), "recommended_interaction")
    for idx, bi in enumerate(plan.get("backup_interactions") or [], 1):
        check_fact_refs(bi.get("fact_refs"), f"backup_interactions[{idx}]")
    for s in plan.get("shot_list") or []:
        check_fact_refs(s.get("fact_refs"), f"shot_list[no={s.get('no')}]")
    eh = plan.get("editing_handoff") or {}
    for idx, sh in enumerate(eh.get("subtitle_hooks") or [], 1):
        check_fact_refs(sh.get("fact_refs"), f"editing_handoff.subtitle_hooks[{idx}]")

    for fe in fact_errors:
        errors.append(f"[事实溯源] {fe}")

    # 4. 模式库与互动库合法性校验
    pattern_ids = {p["id"]: p for p in (patterns_doc or {}).get("patterns", [])}
    sel_pat = plan.get("selected_patterns") or {}
    primary_pat = sel_pat.get("primary") or {}
    sup_pat = sel_pat.get("supporting")
    if pattern_ids:
        pid = primary_pat.get("pattern_id")
        if pid not in pattern_ids:
            errors.append(f"[模式库] 主模式 {pid} 不在模式库中")
        elif pid == "P1":
            case_blob = json.dumps(case, ensure_ascii=False)
            if not any(k in case_blob for k in ["接力", "全班", "邻居", "多方", "凭证", "告示", "物资单"]):
                warnings.append("[模式适配] 选中了 P1（异常钩子+善意接力），但档案卡未见多方接力/真实凭证信号，建议改用 P7/P8 避免硬套")
        if sup_pat and sup_pat.get("pattern_id") not in pattern_ids:
            errors.append(f"[模式库] 辅助模式 {sup_pat.get('pattern_id')} 不在模式库中")

    int_map = {it["id"]: it for it in (interactions_list or [])}
    chosen_int_ids: list[str] = []
    if int_map:
        for label, item in [("推荐互动", rec_int)] + [
            (f"备选互动{i}", b) for i, b in enumerate(plan.get("backup_interactions") or [], 1)
        ]:
            iid = item.get("interaction_id")
            if iid not in int_map:
                errors.append(f"[互动库] {label} {iid} 不在互动库中")
            else:
                meta = int_map[iid]
                if meta.get("project_type") not in (case_type, "通用"):
                    errors.append(f"[互动错配] {label} {iid}({meta.get('name')}) 适用于 {meta.get('project_type')}，不能用于 {case_type}")
                chosen_int_ids.append(iid)
        if len(chosen_int_ids) != len(set(chosen_int_ids)):
            errors.append(f"[互动重复] 推荐互动与备选互动存在重复 ID: {chosen_int_ids}")

    # 5. 分镜与 90 秒结构双向一致性 + 可拍性校验
    shots = plan.get("shot_list") or []
    segments = plan.get("structure_90s") or []
    shot_nos = [s.get("no") for s in shots]
    shot_no_set = set(shot_nos)
    seg_ids = [seg.get("segment_id") for seg in segments]
    seg_id_set = set(seg_ids)

    must_have_cnt = sum(1 for s in shots if s.get("priority") == "must_have")
    if must_have_cnt < 5:
        warnings.append(f"[可拍性] 必拍镜头(must_have) 仅 {must_have_cnt} 个，建议至少标出 5 个必拍保底镜头")

    for s in shots:
        if s.get("segment_ref") not in seg_id_set:
            errors.append(f"[结构映射] 分镜 #{s.get('no')} 的 segment_ref={s.get('segment_ref')} 不存在于 structure_90s")

    mapped_shots: set[int] = set()
    seg_dur_sum = 0
    for seg in segments:
        seg_dur_sum += int(seg.get("duration_sec") or 0)
        for sno in seg.get("shot_nos") or []:
            if sno not in shot_no_set:
                errors.append(f"[结构映射] 段落 {seg.get('segment_id')} 引用了不存在的分镜号 #{sno}")
            mapped_shots.add(sno)

    unmapped = shot_no_set - mapped_shots
    if unmapped:
        warnings.append(f"[结构映射] 分镜 {sorted(unmapped)} 未在 structure_90s.shot_nos 中被引用")

    raw_sum = sum(int(s.get("duration_sec") or 0) for s in shots)
    declared_raw = eh.get("raw_shot_total_sec")
    target_dur = eh.get("target_duration_sec", 90)
    if declared_raw is not None and abs(int(declared_raw) - raw_sum) > 5:
        warnings.append(f"[时长一致] editing_handoff.raw_shot_total_sec={declared_raw}s，但分镜实际累加为 {raw_sum}s")
    if target_dur and abs(seg_dur_sum - int(target_dur)) > 5:
        errors.append(f"[时长一致] structure_90s 各段时长之和为 {seg_dur_sum}s，与目标片长 {target_dur}s 偏差超过 5s")
    if raw_sum < int(target_dur) * 0.75:
        warnings.append(f"[剪辑余量] 分镜总时长 {raw_sum}s 明显短于目标成片 {target_dur}s，剪辑素材可能不够")

    # 6. 隐私 PII、反卖惨禁用词、动作安全、采访红线扫描
    pii_hits: list[str] = []
    for path_key, text in collect_strings(plan):
        for label, pat in PII_PATTERNS:
            m = pat.search(text)
            if m:
                pii_hits.append(f"{path_key} 命中疑似{label}: 「{m.group(0)}」")
    for ph in pii_hits:
        errors.append(f"[隐私红线] {ph}")

    # 正向执行字段（排除 compliance_notes 与 avoid=true 的负面警示问题）
    positive_sections = {
        "one_line_story": plan.get("one_line_story"),
        "objective": plan.get("objective"),
        "recommended_interaction": rec_int,
        "backup_interactions": plan.get("backup_interactions"),
        "shot_list": shots,
        "structure_90s": segments,
        "editing_handoff": eh,
    }
    cliche_hits: list[str] = []
    action_hits: list[str] = []
    for path_key, text in collect_strings(positive_sections):
        for w in BANNED_CLICHES:
            if w in text:
                cliche_hits.append(f"{path_key} 含禁用卖惨/煽情词「{w}」")
        for w in ACTION_SAFETY_BANNED:
            # 允许否定提示如“不拍哭泣/不设计下跪”
            if w in text and not re.search(rf"(?:不|勿|禁|免|避免|不要|不得|严禁)[^，。；\n]{{0,6}}{re.escape(w)}", text):
                action_hits.append(f"{path_key} 含高风险拍摄动作「{w}」")

    for ch in cliche_hits:
        errors.append(f"[内容合规] {ch}")
    for ah in action_hits:
        errors.append(f"[儿童/老人保护] {ah}")

    interview_errors: list[str] = []
    avoid_count = 0
    for q in plan.get("interview_questions") or []:
        qtxt = q.get("question", "")
        is_avoid = bool(q.get("avoid"))
        if is_avoid:
            avoid_count += 1
            if not q.get("safe_alternative"):
                warnings.append(f"[采访安全] 禁止问题 {q.get('id')} 建议补充 safe_alternative 替代问法")
        else:
            if q.get("risk_level") == "高":
                interview_errors.append(f"{q.get('id')} 标记为高风险但 avoid=false")
            for kw in RISKY_INTERVIEW_KEYWORDS:
                if kw in qtxt:
                    interview_errors.append(f"{q.get('id')}（avoid=false）命中敏感追问词「{kw}」: {qtxt}")
    for ie in interview_errors:
        errors.append(f"[采访安全] {ie}")
    if avoid_count == 0:
        warnings.append("[采访安全] 建议包含 1-2 条 avoid=true 的“现场禁问警示”提醒一线志愿者")

    # 7. 自动计算 14 分验收表（对应《MVP交付说明》七、验收表）
    def score_dim(has_err: bool, has_warn: bool) -> int:
        if has_err:
            return 0
        return 1 if has_warn else 2

    dim_fact = score_dim(len(fact_errors) > 0, len(plan.get("missing_info") or []) == 0 and len(case.get("gaps") or []) > 0)
    dim_shootable = score_dim(
        any("[时长一致]" in e or "[Schema]" in e for e in errors),
        any("[可拍性]" in w or "[剪辑余量]" in w for w in warnings),
    )
    dim_interaction = score_dim(
        any("[互动库]" in e or "[互动错配]" in e or "[互动重复]" in e for e in errors),
        any("[模式适配]" in w for w in warnings),
    )
    dim_interview = score_dim(len(interview_errors) > 0, avoid_count == 0)
    # 差异化：至少引用 2 个不同事实编号且主线/互动非通用模板
    used_facts = {fid for s in shots for fid in (s.get("fact_refs") or []) if fid in valid_fact_ids}
    dim_diff = 2 if len(used_facts) >= min(2, len(valid_fact_ids)) else (1 if len(used_facts) == 1 else 0)
    dim_structure = score_dim(
        any("[Schema]" in e or "[结构映射]" in e or "[模式库]" in e for e in errors),
        any("[结构映射]" in w for w in warnings),
    )
    dim_compliance = score_dim(len(pii_hits) > 0 or len(cliche_hits) > 0 or len(action_hits) > 0, len(plan.get("compliance_notes") or []) < 3)

    rubric = {
        "事实一致性": dim_fact,
        "可拍性": dim_shootable,
        "互动适配": dim_interaction,
        "采访安全": dim_interview,
        "差异化": dim_diff,
        "结构完整": dim_structure,
        "合规": dim_compliance,
    }
    total_score = sum(rubric.values())
    passed = len(errors) == 0 and total_score >= 11

    return {
        "passed": passed,
        "total_score": total_score,
        "max_score": 14,
        "rubric": rubric,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings": warnings,
        "stats": {
            "shot_count": len(shots),
            "must_have_count": must_have_cnt,
            "raw_shot_total_sec": raw_sum,
            "structure_total_sec": seg_dur_sum,
            "unique_facts_used": sorted(used_facts),
            "avoid_questions_count": avoid_count,
        },
    }


def run_self_test() -> int:
    """运行正面黄金样例 + 3 类负面注入拦截测试。"""
    contracts = load_json(DEFAULT_CONTRACTS)
    patterns = load_json(DEFAULT_PATTERNS)
    interactions = load_json(DEFAULT_INTERACTIONS)
    fixtures_dir = _resolve_path(
        ROOT / "fixtures",
        ROOT.parent / "05_零隐私测试卡与成品样例",
        ROOT.parent / "fixtures",
    )
    case_a = load_json(fixtures_dir / "case_A.json")
    plan_a = load_json(fixtures_dir / "plan_A.gold.json")

    res_ok = validate_plan(case_a, plan_a, contracts, patterns, interactions)
    assert res_ok["passed"], f"黄金样例应当通过，实际报错：{res_ok['errors']}"
    assert res_ok["total_score"] == 14, f"黄金样例应得满分 14，实际 {res_ok['total_score']}，rubric={res_ok['rubric']} warnings={res_ok['warnings']}"

    # 负面测试 1：伪造不存在的事实编号 F99
    bad_fact = json.loads(json.dumps(plan_a))
    bad_fact["shot_list"][0]["fact_refs"] = ["F99"]
    r1 = validate_plan(case_a, bad_fact, contracts, patterns, interactions)
    assert not r1["passed"] and any("F99" in e for e in r1["errors"]), "未能拦截伪造事实编号 F99"

    # 负面测试 2：注入隐私（具体金额 + 真学校名）与禁用卖惨词
    bad_pii = json.loads(json.dumps(plan_a))
    bad_pii["one_line_story"] = "他在向阳实验小学读书花掉3000元太可怜了"
    r2 = validate_plan(case_a, bad_pii, contracts, patterns, interactions)
    assert not r2["passed"] and any("隐私红线" in e for e in r2["errors"]) and any("可怜" in e for e in r2["errors"]), "未能拦截隐私和卖惨词"

    # 负面测试 3：高风险采访未标 avoid=true + 助老互动错配给助学孩子
    bad_q = json.loads(json.dumps(plan_a))
    bad_q["interview_questions"][0]["question"] = "你爸妈离婚后你觉得自己苦不苦？"
    bad_q["recommended_interaction"]["interaction_id"] = "INT-101"
    r3 = validate_plan(case_a, bad_q, contracts, patterns, interactions)
    assert not r3["passed"] and any("采访安全" in e for e in r3["errors"]) and any("互动错配" in e for e in r3["errors"]), "未能拦截高风险采访与助老助学错配"

    print("SELF-TEST PASSED: 黄金样例 14/14 通过；3 类负面注入（伪造事实/隐私卖惨/高危采访与错配）100% 拦截。")
    return 0


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="G06 拍摄思路确定性硬校验脚本")
    parser.add_argument("--case", help="脱敏档案卡 JSON 路径")
    parser.add_argument("--plan", help="拍摄思路 JSON 路径")
    parser.add_argument("--contracts", default=str(DEFAULT_CONTRACTS))
    parser.add_argument("--patterns", default=str(DEFAULT_PATTERNS))
    parser.add_argument("--interactions", default=str(DEFAULT_INTERACTIONS))
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出报告")
    parser.add_argument("--self-test", action="store_true", help="运行正面+负面内置自测")
    args = parser.parse_args()

    if args.self_test:
        sys.exit(run_self_test())

    if not args.case or not args.plan:
        parser.error("必须同时提供 --case 和 --plan，或使用 --self-test")

    case = load_json(Path(args.case))
    plan = load_json(Path(args.plan))
    contracts = load_json(Path(args.contracts))
    patterns = load_json(Path(args.patterns)) if Path(args.patterns).exists() else None
    interactions = load_json(Path(args.interactions)) if Path(args.interactions).exists() else None

    report = validate_plan(case, plan, contracts, patterns, interactions)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        status = "PASS (通过)" if report["passed"] else "BLOCKED (拦截)"
        print(f"=== G06 拍摄思路校验结果：{status} | 评分 {report['total_score']}/{report['max_score']} ===")
        print("分项得分：" + " | ".join(f"{k}:{v}/2" for k, v in report["rubric"].items()))
        st = report["stats"]
        print(
            f"统计：分镜 {st['shot_count']} 条（必拍 {st['must_have_count']} 条）| "
            f"素材总长 {st['raw_shot_total_sec']}s / 成片结构 {st['structure_total_sec']}s | "
            f"引用事实 {st['unique_facts_used']} | 禁问警示 {st['avoid_questions_count']} 条"
        )
        if report["errors"]:
            print("\n[拦截项 ERROR]")
            for e in report["errors"]:
                print(f"  - {e}")
        if report["warnings"]:
            print("\n[提醒项 WARNING]")
            for w in report["warnings"]:
                print(f"  - {w}")

    sys.exit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
