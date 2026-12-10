# G06 奶王组 × 北京扬帆公益基金会 · 暖阳公益视频工坊（v2.0 最终完整版）

> **AI向善实战营第5期**｜成员：**张国志** × **刘慧涛**｜本仓库为**严格零隐私公开版**（不含任何真实受助人原始档案或原片）。

## 一、聚合主页与在线直达链接

| 入口 | 说明 | 访问地址 |
|---|---|---|
| **项目聚合主页（总入口）** | 一站式预览、成品下载、全流程架构与团队分工 | https://juice-butterfly.github.io/g06-yangfan-showcase/ |
| **抖音爆款拆解聚合看板** | 11 条真实视频 `PySceneDetect` 切镜 ASL、关键帧缩略图与多维筛选 | https://juice-butterfly.github.io/g06-yangfan-showcase/dashboard/breakdown_report.html |
| **一页式手机拍摄单样例** | 小A 黄金案例 14/14 渲染版（含勾选框与禁问警示） | https://juice-butterfly.github.io/g06-yangfan-showcase/samples/field_card_A.html |
| **机构使用说明书 v2.0** | 覆盖《暖阳》v2 桌面端 + 6-Tab 工作台 + 8710 一体页完整指引 | https://juice-butterfly.github.io/g06-yangfan-showcase/manual/index.html |
| **Release v2.0 完整下载** | 含 324.5 MB《暖阳》桌面便携端完整交付包、Skill v1.0、Word 说明书 | https://github.com/juice-butterfly/g06-yangfan-showcase/releases/tag/v2.0 |

---

## 二、仓库目录结构

- `workbench/`：6-Tab 暖色 Streamlit 全功能工作台（`app.py`）、离线脱敏（`tools/mask_doc.py`）、14 分硬校验（`validate_plan.py`）、拍摄单渲染（`render_field_card.py`）、8 模式 + 20 互动知识库、`fixtures/` 零隐私测试卡与 `启动_G06全功能工作台.bat`。
- `douyin-decompose/`：零依赖「抓取 + 拆解 + 看板」一体页（`decompose_server.py`）、双路径总控（`auto_decompose.py`）、暖色看板生成器（`aggregate_patterns.py`）、实拍原片打标与剪映粗剪骨架（`tag_raw_footage.py`）、11 张公开公益拆解结构卡（`cards/*.json`）及 `启动_抖音拆解一体页.bat`。
- `skill/g06-shooting-plan/`：自包含全功能 AgentSkills v1.0 包（通过 `audit_skill.py` 100/100 体检，覆盖全部 6 大场景）。
- `openfilm-hotdrop/`：《暖阳公益视频工坊》桌面端一键热加载套件（`install_to_app.ps1`、5 节点助学 P7 / 助老 P8 画布、合规与爆款规律双 Skill）。
- `docs/`：`G06_北京扬帆公益基金会_使用说明书_v2.0.md` 与 `.docx`。

---

## 三、本地快速启动

```powershell
# 1. 启动 6-Tab 全功能暖色工作台
streamlit run workbench/app.py

# 2. 启动零依赖抖音拆解一体页（http://127.0.0.1:8710）
python douyin-decompose/decompose_server.py

# 3. 验证 14 分硬校验与 Skill 规范
python workbench/validate_plan.py --self-test
python workbench/tools/audit_skill.py --skill-dir skill/g06-shooting-plan
```
