# G06 机构交付与双人联调指南（豆包工作 / Trae 优先版）

> **核心定位**：面向 **北京扬帆基金会** 的最终交付必须做到国内直连、零翻墙、剪辑师 5 分钟上手——即 **Trae Skill + 豆包工作 / 豆包网页版** 为主交付形态；队友内部原型调试若用 Gemini，也可无缝复用同一套 JSON 契约。

---

## 一、给机构的 2 种零门槛使用方式

### 方式 1：Trae 一句话全自动（最推荐，已封装标准 Skill）
本仓库已内置标准 Skill：`.trae/skills/g06-shooting-plan/SKILL.md`（同时可直接用于训练营 MVP Skill 提交）。
机构工作人员用 **Trae** 打开本项目文件夹，只需直接说：
> 「把 `G06_样本/某某家庭情况介绍.doc` 离线脱敏，生成一页式拍摄单和剪辑场记表」

Trae 会自动按顺序完成：
1. 调用 `mask_doc.py` 纯本机离线脱敏（原文不上传云端）；
2. 读取 `pattern_library_v0.2.json`（助学默认 P7 / 助老默认 P8）+ `interaction_library_v1.json`（20 条）；
3. 生成结构化 `shooting_plan.json`；
4. 自动跑 `validate_plan.py` 14 分硬校验，不通过自动修正；
5. 自动跑 `render_field_card.py` 输出手机/打印版 `field_card.html` + 飞书版 `field_card.md` + 剪辑场记 `editing_sheet.csv`。

### 方式 2：豆包工作 / 豆包网页版 + 本地轻工作台（不会用 IDE 的老师用这套）
1. 双击/终端启动本地轻工作台：`streamlit run G06_拍摄思路MVP/app.py`；
2. **Tab 1**：拖入 `.doc/.docx`，点「执行本地离线脱敏」得到零隐私档案卡；
3. **Tab 2**：点「方式 B」一键复制装配好的 Prompt，粘贴进 **豆包网页版 / 豆包工作**（或在左侧填 `ARK_API_KEY` 直连火山方舟豆包模型），把豆包返回的 JSON 粘回框内；
4. **Tab 3**：自动亮出 14 分体检红绿灯 → 机构老师勾选 3 项人工合规确认 → 一键下载发给一线志愿者的手机版拍摄单 `field_card.html`。

---

## 二、给队友的 Agent 工作流建议（国内落地 vs Gemini 原型）

- **最终交付给机构时**：请把 Agent 封装在 **豆包工作 / 扣子（Coze）** 或 **Trae Skill**（复用 `.trae/skills/g06-shooting-plan/SKILL.md`），模型走国内豆包 / DeepSeek / 通义千问（开 `JSON Mode`）。
- **如果开发期你先用 Gemini 跑原型**：直接用 `G06_拍摄思路MVP/shooting_plan.gemini_schema.json` + [GEMINI_AGENT_HANDOFF.md](file:///d:/Trae%20use/抖音AI向善训练营/G06_拍摄思路MVP/GEMINI_AGENT_HANDOFF.md)，跑通后因为 Prompt 和 JSON 契约 100% 通用，切回豆包工作或 Trae 零重写成本。
## 三、爆款视频「抓取 + 自动分析」双合规路径（A / B 同时保留）

为避开平台反爬封号与维护崩溃风险，机构更新爆款模式库时按预算与频次在 **路径 A** 和 **路径 B** 之间自由选择，共用同一个总控脚本 `research/douyin-decompose/auto_decompose.py`（自动增量去重，已拆视频不重复跑）：

| 路径 | 费用与前提 | 操作方式 | 一键命令 | 适用场景 |
|---|---|---|---|---|
| **路径 A：第三方数据平台导出** | **需飞瓜 / 蝉妈妈 / 新榜付费会员** | 按“助学/助老/公益筹款”筛近 30 天高赞视频，导出 `.csv/.xlsx` | `python research/douyin-decompose/auto_decompose.py --csv "<导出文件>"` | 季度/月度批量更新爆款库，自带准确播放与互动筛选 |
| **路径 B：零费用链接清单** | **完全免费（0 会员费）** | 剪辑师刷抖音看到好片，2 秒点“复制链接”贴进 `links.txt`（或汇总自飞书表格） | `python research/douyin-decompose/auto_decompose.py --links research/douyin-decompose/links.txt` | 日常零成本积累，脚本自动通过 `dydl.mjs v2` 补齐公开点赞/评论/转发指标 |

两条路径都会自动走完：**增量去重 → 下载 → PySceneDetect 切镜 → faster-whisper 转写 → RapidOCR 字幕识别 → 豆包视觉自动填卡（无 Key 时自动导出可拖进豆包的 Prompt 包）→ 刷新可视化看板 `breakdown_report.html`**。
