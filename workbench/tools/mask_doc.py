#!/usr/bin/env python3
"""
G06 本地离线资料脱敏与档案卡初稿抽取脚本 (v0.2)
设计原则：
  - 全程 100% 本机离线运行，不调用任何外部 API，原文绝不出本机。
  - 支持 .doc / .docx / .txt / .md 输入。
  - 自动识别并替换：姓名（含文档标题/称谓标注姓名）、手机号、身份证号、银行卡/病历号、
    精确出生日期、详细地址（仅留省份）、学校全名、残疾等级、具体医疗/低保金额。
  - 替换对照表仅写入 .local_private/ 目录，绝不进入脱敏文本和外部交付物。
  - 内置脱敏后残留隐私二次扫描。
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PRIVATE_DIRNAME = ".local_private"

PROVINCES = [
    "北京", "天津", "上海", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江",
    "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南",
    "广东", "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海", "台湾",
    "内蒙古", "广西", "西藏", "宁夏", "新疆", "香港", "澳门",
]

RISK_PHRASES = [
    "可怜", "惨不忍睹", "令人心碎", "救命", "求求大家", "不转不是",
    "改变命运", "倾家荡产", "生不如死", "遍体鳞伤", "撑不住",
]

GRADE_RE = re.compile(r"(?:小学|初中|高中)?[一二三四五六七八九][年级]|(?:高|初)[一二三]|(?:幼儿园|学前班|[1-9]年级)")
AGE_RE = re.compile(r"(\d{1,2})\s*岁")
BIRTH_YEAR_RE = re.compile(r"((?:19|20)\d{2})\s*[年\-/\.]\s*(\d{1,2})(?:\s*[月\-/\.]\s*(\d{1,2})\s*日?)?(?:\s*月)?")
MONEY_RE = re.compile(r"(?:人民币|约|达|近|超|高达|共计|花费|支出|收入|补贴|低保)?\s*\d+(?:\.\d+)?(?:\s*[-~至到]\s*\d+(?:\.\d+)?)?\s*(?:万元|万余元|万多元|万块|千元|余元|多元|元|块钱)")
ID_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
BANK_CARD_RE = re.compile(r"(?<!\d)(?:62|4\d|5[1-5])\d{14,17}(?!\d)")
PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
WECHAT_QQ_RE = re.compile(r"(?:微信|微信号|WX|wx|QQ|qq|扣扣)(?:号)?[:：\s]*[A-Za-z0-9_\-]{5,24}")
MEDICAL_NO_RE = re.compile(r"(?:病历号|住院号|医保号|医保编号|社保卡号|社保号|卡号|编号)[:：\s]*[A-Za-z0-9\-]{4,24}")
BED_NO_RE = re.compile(r"(?:床位号[:：\s]*[A-Za-z0-9\-]+|\d{1,3}\s*号?床)")
CLASS_NO_RE = re.compile(r"(?:(?:[一二三四五六七八九]年级|初[一二三]|高[一二三])?\s*(?:\(\d+\)|（\d+）|\d{1,2}|[一二三四五六七八九十]+)\s*班)")
BUILDING_ROOM_RE = re.compile(r"(?:\d{1,3}|[一二三四五六七八九十]+)\s*(?:栋|幢|号楼|单元|室)(?:\s*\d{1,4}\s*(?:单元|楼|层|室|号))?")
DISABILITY_GRADE_RE = re.compile(r"(?:肢体|视力|听力|言语|智力|精神|多重)?(?:[一二三四1234]级)(?:残疾|残)|(?:肢体|视力|听力|言语|智力|精神|多重)残疾(?:[一二三四1234]级)")
SCHOOL_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]{2,16}(?:中心小学|实验小学|完全小学|初级中学|高级中学|职业中学|民族中学|九年一贯制学校|寄宿制学校|小学|中学|教学点|幼儿园)")
HOSPITAL_RE = re.compile(r"(?<!当地)(?<!本地)[\u4e00-\u9fffA-Za-z0-9]{1,14}(?:人民医院|中心医院|儿童医院|附属医院|中医院|第一医院|第二医院|州医院|县医院|市医院|卫生院|医院)")
ADDR_DETAIL_RE = re.compile(
    r"(?:[\u4e00-\u9fff]{1,6}(?:省|自治区|直辖市))?"
    r"(?:[\u4e00-\u9fff]{1,8}(?:市|州|盟|地区))?"
    r"(?:[\u4e00-\u9fff]{1,8}(?:县|区|旗))"
    r"(?:[\u4e00-\u9fff]{1,8}(?:镇|乡|街道|办事处))?"
    r"(?:[\u4e00-\u9fff0-9]{1,10}(?:村委会|自然村|村|社区|居委会))?"
    r"(?:[\u4e00-\u9fff0-9一二三四五六七八九十]{1,8}(?:组|屯|队|社|栋|单元|号|室))?"
)
VILLAGE_RE = re.compile(r"[\u4e00-\u9fff]{2,6}(?:村委会|自然村|村|镇|乡)(?:[\u4e00-\u9fff0-9一二三四五六七八九十]{1,6}(?:组|屯|队))?")

FAMILY_NAME_RE = re.compile(
    r"(父亲|母亲|爸爸|妈妈|爷爷|奶奶|祖父|祖母|外公|外婆|哥哥|兄长|姐姐|弟弟|之弟|一弟|妹妹|其妹|一妹|弟妹|监护人|户主|大伯|叔叔|姑姑|舅舅|阿姨)"
    r"[\s:：,，叫名（(]{0,3}([\u4e00-\u9fff]{2,3})(?=[，,。\s；;）)、\d（(]|今年|现年|于|在|因|患|系|是|务工|务农|本地|打零工|在家|读书|上学|就读)"
)
SELF_NAME_RE = re.compile(r"(?:姓名|学生姓名|受助人姓名|受助人|孩子姓名)[:：\s]*([\u4e00-\u9fff]{2,4})")


def read_docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    lines: list[str] = []
    for elem in root.iter():
        if elem.tag == "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p":
            txt = "".join(t.text or "" for t in elem.findall(".//w:t", ns)).strip()
            if txt:
                lines.append(txt)
    return "\n".join(lines)


def read_legacy_doc_text(path: Path) -> str:
    """尝试用本机 Word/WPS COM 将 .doc 转为临时 .docx 再读取，失败时尝试 soffice 或纯文本提取。"""
    tmp_dir = Path(tempfile.mkdtemp(prefix="g06_doc_"))
    try:
        out_docx = tmp_dir / "converted.docx"
        # 方式 1：PowerShell 调用 Word / WPS COM（纯本机离线）
        ps_code = (
            "$ErrorActionPreference='Stop';"
            "$src=[System.IO.Path]::GetFullPath($args[0]);"
            "$dst=[System.IO.Path]::GetFullPath($args[1]);"
            "$app=$null;"
            "foreach($prog in @('Word.Application','Kwps.Application','WPS.Application')){"
            "  try{$app=New-Object -ComObject $prog; break}catch{}"
            "}"
            "if(-not $app){exit 2};"
            "$app.Visible=$false; $app.DisplayAlerts=0;"
            "$doc=$app.Documents.Open($src,$false,$true);"
            "$doc.SaveAs([ref]$dst,[ref]16);"
            "$doc.Close($false); $app.Quit();"
        )
        p = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_code, str(path.resolve()), str(out_docx)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45,
        )
        if p.returncode == 0 and out_docx.exists():
            return read_docx_text(out_docx)

        # 方式 2：LibreOffice soffice
        soffice = shutil.which("soffice") or shutil.which("libreoffice")
        if soffice:
            subprocess.run(
                [soffice, "--headless", "--convert-to", "docx", "--outdir", str(tmp_dir), str(path)],
                capture_output=True, timeout=45,
            )
            converted = tmp_dir / f"{path.stem}.docx"
            if converted.exists():
                return read_docx_text(converted)

        # 方式 3：若文件实际是 zip/docx 或 XML/RTF/UTF-16LE OLE 流，直接离线提取中文段落
        raw = path.read_bytes()
        if raw[:2] == b"PK":
            return read_docx_text(path)
        if b"<w:document" in raw or b"<html" in raw.lower():
            text = raw.decode("utf-8", errors="ignore")
            return re.sub(r"<[^>]+>", "\n", text)
        # OLE2 Word 97-2003 二进制流中提取连续 UTF-16LE 中文/标点段落，并过滤错位 ASCII 伪汉字
        decoded = raw.decode("utf-16le", errors="ignore")
        chunks = re.findall(r"[\u4e00-\u9fff0-9A-Za-z，。！？、；：（）()《》“”\"'—\-·\s]{12,}", decoded)
        cleaned = []
        for ch in chunks:
            c = re.sub(r"[\r\x07\x0b\x0c]+", "\n", ch).strip()
            cjk_chars = re.findall(r"[\u4e00-\u9fff]", c)
            if len(cjk_chars) < 8:
                continue
            # 错位 UTF-16LE 的 ASCII 字符串低字节为 0x00（如 0x5400='吀', 0x6900='椀'）
            shifted_ascii = sum(1 for ch2 in cjk_chars if (ord(ch2) & 0xFF) == 0)
            if shifted_ascii > len(cjk_chars) * 0.3:
                continue
            cleaned.append(c)
        if cleaned:
            return "\n".join(cleaned)
        raise RuntimeError(f"无法解析老版 .doc 文件: {path.name}")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def read_document(path: Path) -> str:
    suf = path.suffix.lower()
    if suf in (".txt", ".md"):
        return path.read_text(encoding="utf-8")
    if suf == ".docx":
        return read_docx_text(path)
    if suf == ".doc":
        return read_legacy_doc_text(path)
    raise ValueError(f"暂不支持的文件格式: {suf}")


def extract_province(text: str) -> str:
    for p in PROVINCES:
        if p in text:
            return p
    return "未披露"


def infer_subject_name_from_filename(path: Path) -> str | None:
    stem = path.stem
    m = re.match(r"^([\u4e00-\u9fff]{2,4})(?:家庭|情况|资料|介绍|档案|走访|学生|老人)", stem)
    return m.group(1) if m else None


def mask_text(
    raw_text: str,
    alias: str,
    extra_names: list[str] | None = None,
    subject_name_hint: str | None = None,
    ref_year: int = 2026,
) -> dict[str, Any]:
    replacements: list[dict[str, str]] = []
    masked = raw_text
    province = extract_province(raw_text)

    def record_replace(original: str, target: str, kind: str) -> None:
        nonlocal masked
        if not original or original == target:
            return
        if original in masked:
            masked = masked.replace(original, target)
            replacements.append({"original": original, "replaced_with": target, "type": kind})

    # 1. 受助人本人姓名
    subject_names: list[str] = []
    if subject_name_hint:
        subject_names.append(subject_name_hint)
    for m in SELF_NAME_RE.finditer(raw_text):
        n = m.group(1).strip()
        if n not in subject_names:
            subject_names.append(n)
    for n in extra_names or []:
        if n and n not in subject_names:
            subject_names.append(n)

    # 2. 家庭成员姓名
    family_pairs: list[tuple[str, str]] = []
    for m in FAMILY_NAME_RE.finditer(raw_text):
        role, fname = m.group(1), m.group(2)
        if fname not in subject_names and not any(bad in fname for bad in ["今年", "现年", "在家", "外出", "务工", "小学", "中学", "身体", "患有", "没有", "已经", "一直"]):
            family_pairs.append((fname, role))

    # 先替换较长人名，避免子串误替
    for n in sorted(subject_names, key=len, reverse=True):
        record_replace(n, alias, "姓名")
        if len(n) == 3:
            # 处理文中偶尔只称呼后两字名字的情况（需避开常见词）
            given = n[1:]
            if given in masked and given not in ("学校", "小学", "家庭", "父母", "生活", "学习", "成绩", "困难"):
                record_replace(given, alias, "名(简称)")
    for fname, role in sorted(family_pairs, key=lambda x: len(x[0]), reverse=True):
        # 若紧跟在称谓后（如“父亲张三”），直接删去姓名避免变成“父亲父亲”
        prefixed = f"{role}{fname}"
        if prefixed in masked:
            record_replace(prefixed, role, "家人姓名")
        if fname in masked:
            record_replace(fname, role, "家人姓名")

    # 3. 证件/银行卡/社保医保号/电话/微信QQ/床位号（对齐机构官方《素材脱敏规则》）
    for pat, label, repl in [
        (ID_RE, "身份证号", "[身份证号已删除]"),
        (BANK_CARD_RE, "银行卡号", "[银行卡号已删除]"),
        (PHONE_RE, "电话", "[电话已删除]"),
        (WECHAT_QQ_RE, "微信/QQ", "[联系方式已删除]"),
        (MEDICAL_NO_RE, "医保/社保/病历号", "[编号已删除]"),
        (BED_NO_RE, "床位号", "[床位号已删除]"),
    ]:
        for m in list(pat.finditer(masked)):
            record_replace(m.group(0), repl, label)

    # 4. 精确出生日期 → 年龄段模糊化
    detected_age_range = ""
    for m in list(BIRTH_YEAR_RE.finditer(masked)):
        yr = int(m.group(1))
        full = m.group(0)
        if 1930 <= yr <= ref_year:
            age = ref_year - yr
            if 5 <= age <= 20:
                detected_age_range = f"{max(6, age - 1)}-{age + 1}"
            elif age >= 55:
                detected_age_range = f"{(age // 5) * 5}-{(age // 5) * 5 + 5}"
        record_replace(full, "[日期已脱敏]", "精确日期")

    # 5. 学校、幼儿园、班级、医院名称（按官方规则统一替换为“本地学校 / 当地医院”）
    for m in list(SCHOOL_RE.finditer(masked)):
        val = m.group(0)
        if val not in ("本地学校", "某学校") and not val.startswith("本地"):
            record_replace(val, "本地学校", "学校")
    for m in list(HOSPITAL_RE.finditer(masked)):
        val = m.group(0)
        if val not in ("当地医院", "本地医院"):
            record_replace(val, "当地医院", "医院")
    for m in list(CLASS_NO_RE.finditer(masked)):
        val = m.group(0)
        if "在班" not in val and "全班" not in val and "上班" not in val and "下班" not in val and "随班" not in val:
            # 保留年级词，只去掉具体班号
            cleaned_grade = re.sub(r"(?:\(\d+\)|（\d+）|\d{1,2}|[一二三四五六七八九十]+)\s*班", "", val).strip()
            record_replace(val, cleaned_grade or "[班级已脱敏]", "班级")

    # 6. 详细地址与楼栋门牌号（保留省份，删除市/县/镇/村/组/楼栋房间）
    for m in list(ADDR_DETAIL_RE.finditer(masked)):
        val = m.group(0)
        if len(val) >= 4:
            repl = f"{province}某乡村" if province != "未披露" else "某乡村"
            record_replace(val, repl, "详细住址")
    for m in list(VILLAGE_RE.finditer(masked)):
        val = m.group(0)
        if not any(g in val for g in ("某村", "某乡村", "乡村", "村口", "村小")):
            record_replace(val, "某地", "村镇名")
    for m in list(BUILDING_ROOM_RE.finditer(masked)):
        record_replace(m.group(0), "[门牌已脱敏]", "楼栋房间")

    # 7. 具体金额
    for m in list(MONEY_RE.finditer(masked)):
        record_replace(m.group(0), "[具体金额已脱敏]", "金额")

    # 8. 残疾等级模糊化
    def repl_disability(m: re.Match) -> str:
        s = m.group(0)
        cat = re.sub(r"[一二三四1234]级", "", s)
        if cat.endswith("残") and not cat.endswith("残疾"):
            cat = cat + "疾"
        replacements.append({"original": s, "replaced_with": cat, "type": "残疾等级"})
        return cat

    masked = DISABILITY_GRADE_RE.sub(repl_disability, masked)

    # 9. 检测风险情绪词
    risk_found = []
    for kw in RISK_PHRASES:
        if kw in masked:
            risk_found.append({"original": kw, "reason": "含情绪渲染/卖惨风险词，不得进入对外文案"})

    # 提取结构化线索（基于脱敏后文本）
    grade_m = GRADE_RE.search(masked)
    grade = grade_m.group(0) if grade_m else "待确认"
    if not detected_age_range:
        age_m = AGE_RE.search(masked)
        if age_m:
            a = int(age_m.group(1))
            detected_age_range = f"{max(6, a - 1)}-{a + 1}" if a < 25 else f"{(a // 5) * 5}-{(a // 5) * 5 + 5}"
        else:
            detected_age_range = "待确认"

    # 10. 二次残留扫描
    residual_warnings = []
    for label, pat in [("手机号", PHONE_RE), ("身份证号", ID_RE), ("具体金额", MONEY_RE)]:
        if pat.search(masked):
            residual_warnings.append(f"脱敏后仍疑似残留 {label}")
    for n in subject_names:
        if n in masked:
            residual_warnings.append("脱敏后仍疑似残留受助人姓名")

    return {
        "province": province,
        "grade": grade,
        "age_range": detected_age_range,
        "masked_text": masked.strip(),
        "replacements": replacements,
        "sensitive_types": sorted({r["type"] for r in replacements}),
        "risk_phrases_removed": risk_found,
        "residual_warnings": residual_warnings,
    }


def build_draft_case_card(case_id: str, alias: str, project_type: str, res: dict[str, Any]) -> dict[str, Any]:
    # 将脱敏后的非空句切成候选事实条目，便于人工/LLM 精简
    raw_sentences = [
        s.strip()
        for s in re.split(r"[。！？\n]+", res["masked_text"])
        if len(s.strip()) >= 6
    ]
    facts = [
        {
            "id": f"F{i}",
            "text": sent,
            "source": f"本地脱敏原文第 {i} 句",
            "sensitive": any(k in sent for k in ("病", "残", "低保", "去世", "离异")),
        }
        for i, sent in enumerate(raw_sentences[:15], 1)
    ]
    if not facts:
        facts = [{"id": "F1", "text": "待人工核对脱敏原文补充核心事实", "source": "本地脱敏原文", "sensitive": False}]

    return {
        "case_id": case_id,
        "project_type": project_type,
        "display_name": alias,
        "province": res["province"],
        "grade": res["grade"] if project_type == "助学" else "不适用",
        "age_range": res["age_range"],
        "gender": "不披露",
        "personality": ["未提及"],
        "physical_constraints": [],
        "family_structure": ["待根据脱敏事实提炼"],
        "hardship_types": ["经济困难"],
        "schooling_status": "在读" if project_type == "助学" else "不适用",
        "daily_routine": ["待根据脱敏事实提炼"],
        "strengths": ["待根据脱敏事实提炼"],
        "emotional_anchors": ["待根据脱敏事实提炼"],
        "support_received": ["助学/公益帮扶"],
        "facts": facts,
        "gaps": ["孩子日常作息与最常做的小事", "个人兴趣与物件锚点", "监护人书面出镜授权状态"],
        "sensitive_removed": res["sensitive_types"],
        "risk_phrases_removed": res["risk_phrases_removed"],
        "fact_boundaries": [
            "严禁出现原始姓名、村名、学校全名、精确日期、具体医疗或低保金额",
            "严禁拍摄病历、低保公示、残疾证或渲染苦难",
        ],
        "consent": {"guardian_consent": False, "media_use": "pending_confirmation"},
        "data_note": f"由 mask_doc.py 本地离线脱敏生成的真实样本初稿（{datetime.now().strftime('%Y-%m-%d')}），原文替换表已隔离存放在 .local_private/",
    }


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="G06 纯本地离线脱敏与档案卡抽取脚本")
    parser.add_argument("--input", required=True, help="原始资料文件（.doc/.docx/.txt/.md）")
    parser.add_argument("--case-id", required=True, help="案例编号，如 REAL-01")
    parser.add_argument("--alias", required=True, help="脱敏代称，如 小A")
    parser.add_argument("--project-type", default="助学", choices=["助学", "助老"])
    parser.add_argument("--names", default="", help="可选：额外需要强制脱敏的人名，逗号分隔")
    parser.add_argument("--out-card", required=True, help="输出脱敏档案卡 JSON 路径")
    parser.add_argument("--out-masked-txt", help="可选：输出脱敏纯文本路径")
    parser.add_argument(
        "--private-dir",
        help="可选：替换审计表存放目录；默认放在 --out-card 同级的 .local_private/，不写入 Skill 安装目录",
    )
    args = parser.parse_args()

    in_path = Path(args.input)
    raw_text = read_document(in_path)
    extra = [x.strip() for x in args.names.split(",") if x.strip()]
    hint = infer_subject_name_from_filename(in_path)

    res = mask_text(raw_text, alias=args.alias, extra_names=extra, subject_name_hint=hint)
    card = build_draft_case_card(args.case_id, args.alias, args.project_type, res)

    out_card = Path(args.out_card)
    out_card.parent.mkdir(parents=True, exist_ok=True)
    out_card.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.out_masked_txt:
        out_txt = Path(args.out_masked_txt)
        out_txt.parent.mkdir(parents=True, exist_ok=True)
        out_txt.write_text(res["masked_text"] + "\n", encoding="utf-8")

    private_dir = Path(args.private_dir) if args.private_dir else out_card.parent / DEFAULT_PRIVATE_DIRNAME
    private_dir.mkdir(parents=True, exist_ok=True)
    audit_path = private_dir / f"mask_audit_{args.case_id}.json"
    audit_path.write_text(
        json.dumps(
            {
                "case_id": args.case_id,
                "alias": args.alias,
                "source_file": in_path.name,
                "masked_at": datetime.now().isoformat(),
                "replacement_count": len(res["replacements"]),
                "replacements": res["replacements"],
                "residual_warnings": res["residual_warnings"],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    print(
        f"[OK] {args.case_id} ({args.alias}) | 省份:{res['province']} | 年级:{res['grade']} | "
        f"年龄段:{res['age_range']} | 脱敏项:{len(res['replacements'])} 处 ({','.join(res['sensitive_types'])}) | "
        f"抽取事实:{len(card['facts'])} 条"
    )
    if res["residual_warnings"]:
        print(f"  [WARN] {'; '.join(res['residual_warnings'])}")
    print(f"  档案卡: {out_card}")
    print(f"  替换审计表（仅本地）: {audit_path}")


if __name__ == "__main__":
    main()
