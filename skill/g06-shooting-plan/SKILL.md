---
name: g06-shooting-plan
description: "北京扬帆公益基金会短视频全流程技能 v1.0（适配 Trae、豆包工作及 AgentSkills 智能体）。覆盖：原始受助人资料本机离线脱敏、助学(P7)/助老(P8)拍摄与 90 秒剪辑思路文字生成、14 分硬校验与手机一页式拍摄单渲染、实拍原片 PySceneDetect 切镜打标与剪映粗剪草稿导出、抖音链接/飞瓜表双路径爆款拆解与暖色看板/一体页启动、以及一键热加载到《暖阳公益视频工坊》桌面端。不适用于纯闲聊、商业带货剧本、未脱敏外传原文或 AI 合成虚假受助人正脸。"
compatibility: "Requires Python 3.10+ (jsonschema) for offline masking/validation/rendering; optional scenedetect, opencv-python, faster-whisper, rapidocr, pyJianYingDraft for raw footage tagging & Douyin video breakdown."
metadata:
  version: "1.0"
  author: "G06 奶王组（北京扬帆公益基金会项目）"
  standard: "AgentSkills.io v1"
---

# G06 公益短视频全流程助手（拍摄 · 剪辑 · 拆解 · 桌面联动）

本技能统筹北京扬帆公益基金会筹款短视频的 **六个闭环环节**：① 原始档案离线脱敏 → ② P7 助学 / P8 助老拍摄思路与 **90 秒剪辑思路文字** 生成 → ③ 14 分硬校验与手机拍摄单/场记表渲染 → ④ 实拍原片切镜打标与剪映草稿骨架导出 → ⑤ 抖音链接 / 飞瓜表双路径爆款拆解与反哺 → ⑥ 热加载进《暖阳公益视频工坊》桌面端。

全程严守 **真实性、隐私安全、儿童/老人保护** 三条红线：**不做全自动 AI 无人成片，不用 AI 生成受助人正脸，不替代机构人工合规终审**。

---

## 内置资源（全部自包含于本 Skill 目录）

- **核心拍摄单脚本**：
  - `scripts/mask_doc.py`：纯本机离线脱敏（`.doc`/`.docx`/`.txt`/`.md`），替换表默认隔离到输出目录 `.local_private/`（支持 `--private-dir`）
  - `scripts/validate_plan.py`：确定性 14 分硬校验（Schema + 100% `fact_refs` 事实溯源 + 隐私/卖惨/高危采访/年龄错配拦截）
  - `scripts/render_field_card.py`：渲染手机/A4 打印版 `field_card.html`、飞书版 `field_card.md`、剪辑场记 `editing_sheet.csv`
- **原片打标、爆款拆解与桌面安装脚本**：
  - `scripts/tag_raw_footage.py`：志愿者实拍原片自动切镜、画质/曝光/抖动评级（可用/待定/不可用）与剪映粗剪草稿导出
  - `scripts/auto_decompose.py`：抖音高赞视频双路径采集拆解总控（路径 A 飞瓜/蝉妈妈表，路径 B 零费用 `links.txt`，路径 C 本地目录）
  - `scripts/aggregate_patterns.py`：温暖纸张风高频规律汇总与可筛选交互看板生成器（`breakdown_report.html` / `.md` / `pattern_candidates.json`）
  - `scripts/decompose_server.py`：零额外依赖本机 HTTP 一体页（抓取 + 实时日志 + 看板同屏）
  - `scripts/run_batch.py`、`scripts/enrich_cards.py`、`scripts/ocr_utils.py`、`scripts/import_feigua.py`、`scripts/screen_and_fetch.py`、`scripts/tools/dydl.mjs`：拆解流水线底层模块
  - `scripts/install_to_app.ps1`：一键将助学/助老画布（含节点 3 剪辑思路文字）与双合规 Skill 热装入《暖阳公益视频工坊》桌面端
  - `scripts/audit_skill.py`：AgentSkills 规范与安全扫描体检工具
- **规则、知识库与桌面端热加载资产（按需读取）**：
  - `references/contracts.json`：档案卡、互动库、拍摄思路 v0.2 JSON Schema
  - `references/pattern_library_v0.2.json`：8 个结构模式（助学默认 **P7**、助老默认 **P8**）
  - `references/interaction_library_v1.json`：20 条分龄分体力互动库（13 条助学 + 7 条助老）
  - `references/generate_shooting_plan.md`：拍摄思路生成规则与约束
  - `references/openfilm_hotdrop/skills/g06-shooting-plan-and-compliance.md`：桌面端合规与拍摄/剪辑指导 Skill
  - `references/openfilm_hotdrop/skills/g06-douyin-learned-patterns.md`：11 条真实抖音拆解样本反哺的防同质化规则库
  - `references/openfilm_hotdrop/workflows/g06-shooting-plan-canvas.json` & `references/openfilm_hotdrop/workflows/g06-elderly-shooting-plan.json`：含「90 秒剪辑思路文字」节点的 5 节点助学/助老画布
- **评测集**：`evals/evals.json`

---

## 按用户需求直达的执行流

### 场景 A：原始资料离线脱敏（红线第一步，严禁跳过）
只要用户输入未脱敏的 `.doc`/`.docx`/`.txt`，先本机离线运行，**严禁将未脱敏原文发给外部大模型**：

```powershell
python <skill_dir>/scripts/mask_doc.py `
  --input "<原始资料路径>" `
  --case-id "<案例编号，如 REAL-01>" `
  --alias "<脱敏代称，如 小A / 陈爷爷>" `
  --project-type "<助学 或 助老>" `
  --out-card "<工作目录>/case_masked.json"
```

确认终端无 `residual_warnings` 后，只读取 `case_masked.json`（严格替换真实姓名/昵称、证件号、联系方式、村镇门牌，学校与医院统一替换为「本地学校 / 当地医院」，不留具体金额）。

### 场景 B：生成「拍摄思路 + 90 秒剪辑思路文字」并过 14 分硬校验
1. 按需读取 `references/generate_shooting_plan.md`、`references/pattern_library_v0.2.json`、`references/interaction_library_v1.json` 及 `references/openfilm_hotdrop/skills/g06-douyin-learned-patterns.md`（用于防止套路同质化）。
2. 先按 `project_type`、年龄段与 `physical_constraints` 硬过滤互动库，选 **1 个推荐互动 + 2 个备选互动**，绑定 `fact_refs` 与 `fallback_if_refused`。
3. 助学单人片默认主模式 **P7**，助老片默认 **P8**；编排 **8–12 个单人 9:16 竖屏分镜**（含优先级、构图收音、志愿者不出镜禁区、拍不到兜底）、**5–8 个采访问题**（必含 1–2 条 `avoid: true` 禁问警示）与完整 `editing_handoff`。
4. **同步输出 90 秒剪辑思路文字**：给出 S1–S5 分段时长、A-Roll 原声与 B-Roll 手部/环境空镜交替垫画方案、BGM 闪避与 2 秒呼吸留白、3–5 条 ≤16 字暖白字幕短句（带 `F编号`）及需原地柔光虚化镜头清单。
5. 写入 `<工作目录>/plan.json` 后运行确定性校验与渲染：

```powershell
python <skill_dir>/scripts/validate_plan.py `
  --case "<工作目录>/case_masked.json" `
  --plan "<工作目录>/plan.json" `
  --contracts "<skill_dir>/references/contracts.json" `
  --patterns "<skill_dir>/references/pattern_library_v0.2.json" `
  --interactions "<skill_dir>/references/interaction_library_v1.json"

python <skill_dir>/scripts/render_field_card.py `
  --case "<工作目录>/case_masked.json" `
  --plan "<工作目录>/plan.json" `
  --out "<工作目录>/output"
```

若校验非零退出，按报错修正直至 `PASS`（得分 ≥ 12/14），再向用户交付 `field_card.html`、`field_card.md`、`editing_sheet.csv` 及 90 秒剪辑思路文字。

### 场景 C：志愿者实拍原片自动打标与剪映粗剪骨架
当用户提供志愿者拍回来的本地素材目录，要求筛选废片、梳理剪辑大纲或导出剪映粗剪草稿时，调用 `scripts/tag_raw_footage.py`：

```powershell
python <skill_dir>/scripts/tag_raw_footage.py `
  --footage-dir "<实拍素材目录>" `
  --plan "<工作目录>/plan.json" `
  --out-dir "<工作目录>/editing_pack" `
  --export-jianying "<工作目录>/jianying_drafts" `
  --draft-name "G06_RoughCut"
```

需要提取采访金句时追加 `--with-asr`；向用户汇报可用 / 待定 / 不可用片段数、`editing_outline.md` 关键建议与剪映草稿路径。

### 场景 D：抖音链接 / 飞瓜表爆款拆解、看板聚合与一体页
当用户发来抖音视频链接、`links.txt` 或飞瓜/蝉妈妈导出 `.csv`/`.xlsx` 要求拆解结构规律，或要求在本地打开实时抓取+看板一体页时：
- **命令行拆解（双路径）**：调用 `scripts/auto_decompose.py --links <links.txt>`（零费用日常积累）或 `--csv <导出表.xlsx>`（付费平台批量表）或 `--local-dir <视频目录>`，完成后自动调用 `scripts/aggregate_patterns.py` 生成交互看板 `breakdown_report.html`。
- **一体页（推荐给剪辑师）**：指导启动 `python <skill_dir>/scripts/decompose_server.py`，浏览器访问本机 `8710` 端口即可同屏贴链接/传表、看滚动日志并刷新看板。

### 场景 E：一键热加载到《暖阳公益视频工坊》桌面端
当用户需要将更新后的 G06 助学/助老工作流（含节点 3 剪辑思路文字）或合规/爆款规律 Skill 装入解压后的《暖阳公益视频工坊》目录时：

```powershell
powershell -ExecutionPolicy Bypass -File "<skill_dir>/scripts/install_to_app.ps1" -AppDir "<暖阳桌面端根目录>"
```

若同时更新了抖音爆款拆解卡，可将提炼后的 Markdown 规则同步写入桌面端 `user-workspace/skills/`（`install_to_app.ps1` 已自动包含 `references/openfilm_hotdrop/skills/` 下全部 `.md` 文件并保留软件内置 FFmpeg）。

---

## 交付前人工终审提醒（红线）

每次输出末尾必须提醒机构项目与合规负责人人工核对，绝不替代人工给出“已合规”结论：
1. 是否已取得受助人监护人（助学）或老人本人及家属（助老）书面知情同意；
2. 画面、字幕、口播及截图是否均无真实姓名、昵称、学校全名、村镇门牌、低保/病历/药盒/车牌与具体金额；
3. 敏感正脸是否已采用背影/手部机位或桌面端「原地柔光局部虚化」处理；
4. 志愿者未抢主角戏、无卖惨词与效果承诺，背景音乐具备商用授权。
