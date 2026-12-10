# G06 公益短视频全流程助手 Skill · 安装与调用说明（v1.0 完整版）

> 适配工具：**Trae**、**豆包工作**（以及所有兼容 AgentSkills.io 规范的智能体）  
> 运行环境：Windows / macOS，Python 3.10+（基础脱敏校验仅需 `jsonschema`；全功能原片打标与抖音拆解支持 `scenedetect`、`opencv-python`、`faster-whisper`、`rapidocr`、`pyJianYingDraft`）

---

## 一、安装方式

1. **在 Trae 中使用（推荐）**
   - 将本 `g06-shooting-plan/` 文件夹解压放到项目根目录的 `.trae/skills/g06-shooting-plan/` 下（或 Trae 全局 skills 目录）；
   - 用 Trae 打开工作区，Skill 会自动被识别加载，覆盖全套 6 大模块能力。
2. **在豆包工作中导入**
   - 上传 `SKILL.md` 与 `references/` 下文件即可零代码策划与审核；如需本机执行离线脱敏、14 分硬校验、原片打标或抖音拆解，直接调用 `scripts/` 对应脚本。

---

## 二、典型一句直达指令示例

- **脱敏 + 拍摄单 + 剪辑思路**：「把 `某某家庭情况.doc` 本地脱敏，出明天志愿者手机拍摄单、90 秒剪辑思路和剪辑场记表。」
- **助老体力过滤**：「78 岁独居老人不能久站、爱听旧收音机，出不卖惨的 90 秒助老拍摄与剪辑思路并过 14 分硬校验。」
- **原片自动打标与剪映草稿**：「用 `tag_raw_footage.py` 把刚拍回来的素材文件夹筛废片打标，并导出剪映粗剪草稿。」
- **抖音链接拆解与一体页**：「用 `decompose_server.py` 启动抖音拆解一体页（或跑 `auto_decompose.py --links links.txt`），抓完更新看板。」
- **桌面端热加载**：「把最新 G06 助学/助老画布（含 90 秒剪辑思路节点）和脱敏/爆款规律 Skill 热加载进《暖阳公益视频工坊》。」

---

## 三、交付包完整结构

```text
g06-shooting-plan/
├── SKILL.md                  # v1.0 全流程主技能（符合 AgentSkills.io 规范）
├── INSTALL.md                # 本安装说明
├── scripts/                  # 全套本地执行脚本
│   ├── mask_doc.py           # 纯本机离线脱敏（替换表隔离存 .local_private/）
│   ├── validate_plan.py      # 确定性 14 分硬校验
│   ├── render_field_card.py  # HTML / MD / 场记 CSV 三件套渲染
│   ├── tag_raw_footage.py    # 实拍原片切镜打标 + 剪映粗剪草稿导出
│   ├── auto_decompose.py     # 抖音链接 / 飞瓜表 / 本地目录拆解总控
│   ├── aggregate_patterns.py # 温暖纸张风交互看板聚合器
│   ├── decompose_server.py   # 零依赖抓取+看板一体页 (8710端口)
│   ├── run_batch.py / enrich_cards.py / ocr_utils.py / import_feigua.py / screen_and_fetch.py / tools/dydl.mjs
│   ├── install_to_app.ps1    # 热装入《暖阳公益视频工坊》桌面端
│   └── audit_skill.py        # Skill 规范与安全体检
├── references/               # 契约、8 模式、20 互动、生成规则、桌面端热加载资产（含 P7/P8 画布）
├── fixtures/                 # 黄金测试样例，供 --self-test 使用
└── evals/evals.json          # 6 条全场景评测用例
```

---

## 四、安装后一键自检

```powershell
python scripts/validate_plan.py --self-test
python scripts/audit_skill.py --skill-dir .
```
