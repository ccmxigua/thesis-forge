# thesis-forge

**来源驱动的论文格式审查 skill**：普通 agent 对话使用当前 agent 和当前模型进行语义分析，本地 Python 校验、合并和生成 DOCX 草稿。无需默认切换到 Codex、OpenClaw 或某个固定模型。

## 可移植包与当前主机能力

`python scripts/skill_bundle.py build --output /absolute/thesis-skill.zip` 生成显式资源清单和逐文件 SHA256；解包后独立校验。`scripts/skill_runtime.py --request docx` 只读检查依赖及工具版本，不调用模型、不生成或渲染文档。运行依赖固定在 `requirements-runtime.txt`，实测 Python 3.12/Linux。安装及验收边界见 [安装说明](docs/install-dot.md)。源码交付、个人 skill 安装、当前会话真实运行分别记录。

**1.0.4-rc.14：** 修复参考文献上下文误拦正文编号规范。只有原文可核的同主题正向引导和连续编号才能解除此类误拦；明确题录、文献类型标志和已标明的样例区域不转成排版义务。缺少范围证据时保留原有判定，不跳过语义复核或更改运行账本。

**1.0.4-rc.13：** 当前会话可以确认从同一份已核论文 DOCX 中唯一定位的封面字段范围。校方规范引用和论文单元格定位分开绑定；多张相似表格、来源不一致或目标经独立组装而成为另一份文件时，不猜选、不改成全文规则。[适用范围与验收边界](docs/ordered-cover-scope-confirmation.md)。

## 普通 agent 对话使用（默认入口）

让能读写文件、执行 Python 的 agent 加载本仓库 [SKILL.md](SKILL.md)，同时提供学校文字要求和真实 Word 模板（若两者存在），以及论文源文件。下列步骤由 agent 执行，用户不必配置模型参数：

```bash
python3 scripts/validation_budget.py init --campaign /absolute/campaign
python3 scripts/current_session.py run /absolute/requirements.docx /absolute/thesis.docx \
  --style-template /absolute/official-template.docx \
  --work-dir /absolute/new-run --campaign /absolute/campaign --author-task-id ACTUAL_TASK_ID
# 当前会话按全部包完成响应并使用原 merge_host_agent_review.py 合并后：
python3 scripts/current_session.py resume --work-dir /absolute/new-run
python3 scripts/current_session.py generate --work-dir /absolute/new-run --operation-id STABLE_OPERATION_ID
```

两个学校来源必须共同回读、抽取、协调、绑定至独立审查。如果确实只有文字要求而无真实模板，使用 `--requirements-only` 替代 `--style-template` 并明示缺项；不得忽略已提供的模板。明确冲突不静默覆盖；模板未出现的内容不视为禁止。

同一 campaign 跨候选复用，最多2个候选、每候选2次完整渲染和1次WPS保存关闭重开。普通 resume 只读，不重发不确定操作。独立内部审阅与WPS检查的证据导入见 SKILL.md；其限定状态不等于正式Word发布。旧 thesis_format.py 接口保留兼容，但不是绕过当前预算的入口。

默认续跑只接受本轮来源及合并回执，生成可编辑审查草稿，`submission_ready=false`；不冒充独立复核或 Word/PDF 发布验收。当前对话不暴露模型名时，不猜测实际模型身份。没有文件/Python 工具的纯聊天环境不能执行本地项目。

`--auto-host-agent` 是另行显式授权的原生 CLI 批跑，不是普通 skill 默认。该 Codex 子进程默认 `gpt-6-luna` 是批跑策略，不能宣称继承了当前聊天模型；显式 BSU 验证可继续固定它。正式发布门禁不受上述默认入口变化影响。

若生成 DOCX 含动态 TOC 字段，且当前环境只有 LibreOffice headless PDF 导出能力，可在语义审查和 DOCX 生成完成后，使用 `scripts/toc_materializer.py` 写入来源绑定的目录缓存：

```bash
python3 scripts/toc_materializer.py /absolute/source.docx /absolute/review-baseline.docx \
  /absolute/new-review-draft.docx --work-dir /absolute/new-toc-render-evidence
python3 scripts/audit_toc_materialization.py /absolute/source.docx /absolute/new-review-draft.docx \
  /absolute/final-rendered.pdf --out /absolute/new-toc-render-evidence/independent-toc-audit.json
```

该入口只从来源 DOCX 的目录域深度和语义标题读取条目，要求输出标题唯一匹配；使用 LibreOffice 实际 PDF 书签页码填入动态 `PAGEREF` 字段缓存，并重渲染直到缓存与最终分页一致。它不会调用或声称 Word/LibreOffice 更新了字段；分节重启、非十进制页码、重复或缺失书签、缓存不收敛以及不可见目录行均失败关闭。新 DOCX、渲染及审计报告必须放在新路径。该结果仍是 `submission_ready=false` 的可编辑审查草稿，不能代替 Word 发布验收或人工格式审查。

已有匹配的 LibreOffice/Java UNO 安装时，可以显式选择 `--backend libreoffice-uno`，刷新内存中的现有目录后仅导出新 PDF。此模式要求来源/基线 SHA256 和运行时组件指纹，只接受可核验的文本、目录及内部引用子集；复杂对象或保护范围失败关闭，不回存 DOCX。默认缓存路径保持不变，所有结果仍为 `submission_ready=false`，不能代替 Word/WPS、指定字体或整稿验收。命令、配置及边界见 [可选 UNO 目录后端](docs/libreoffice-uno-toc.md)。

PDF 导出审计共用[字形完整性检查](docs/pdf-glyph-integrity.md)，按 PDF 资源、页和字体对象保守绑定字形；不支持或不能唯一确定的字体映射保持待核，不能以另一字体覆盖率代替。字体名称比较保留中文字体身份，宋体与仿宋保持不同。该检查不等于指定字体、Word/WPS 或全稿验收。

显示公式的通用布局会按正文、等宽分栏或固定表格的实际文本宽度居中，保护行内公式、数学内容及已有内部对齐。非空公式需要 LibreOffice/PyMuPDF 实渲染检查；公式过宽、过高、编号碰撞或容器无法可靠判定时，返回人工处理项并保留已有输出。依赖、证据和适用边界见 [公式几何安全检查](docs/equation-geometry-safety.md)；该局部探针不等于 Word/WPS 或整篇论文视觉验收。

对能严格识别的平直加法链，横向溢出时会尝试在原有 `+` 前生成连续行，逐次实渲染并保留完整源 XML 的可逆重演证明；这会改变版式容器，不改变原字符、顺序或字体。已有分数、矩阵、括号和内部对齐不自动改写，超页高整组和宽于单元格的编号仍需版面选择。可用 `equations.wrap_simple_sums=false` 关闭该后备布局。

多行矩阵／数组的括号会将规范已有的默认伸展值显式写为 `m:grow=1`，保留作者的显式设置和全部数学内容，并记录可逆证明。WPS／Word 原生导出还需用 `scripts/audit_equation_export.py` 检查实际 PDF 的字符映射和括号覆盖高度；缺少证据或检测失败会返回非零状态。该兼容处理不代表原生渲染已经验收，操作与证据格式见上述文档。

需要把长篇机器评分明细从论文草稿中分离时，使用 `scripts/review_package_export.py` 的 source-bound 导出协议：`strip` 只接受与当前 scorecard JSON 逐字匹配的前置评分块和人工标记原文，将每个 `MR-*` 缩为带唯一编号的简短待审提示，并只改写 `word/document.xml`；完整理由、来源映射和处理要求保留在外置台账。随后必须对新 DOCX 重新物化目录、渲染并审计。用 `scripts/reconcile_current_output.py --external-scorecard-out <new-scorecard.json>` 将新 PDF/DOCX 的当前状态写入外部 scorecard，不把评分段落插回论文；最后运行 `review_package_export.py export` 生成可编辑审查台账 DOCX、完整机器 JSON 和中文人工复核指引。指引将明确区分失败、未核验和待人工，列出来源原文、下一步和缺失的论文定位，不把内部代码或未知状态解释成通过；逐项编号和完整机器映射写入独立技术 JSON。`review_draft` 的单项属性检查状态不是论文总分；只有完整、来源绑定且人工确认的义务范围以及适用的评分权重都已明确时才允许显示总体分数。当前来源范围合同仍将重要性标为未评估，因此总体分数保持未评分；有完整证据时，范围覆盖率和满足率作为单独的无权重指标显示。主流程可用 `--obligation-scope-inventory <source-first-scope.json>` 接入该范围清单，并将源文件哈希与当前 run/source 绑定后转交应用层。未知、待人工、范围缺失或不完整不会折算成 0。若需从格式契约回查原始条款，可传入 `--source-requirements-dir <review/requirements>`、`--requirements-docx <exact-requirements.docx>` 和 `--technical-json <report-technical.json>`。该入口核验要求 DOCX 与抽取清单、条款目录、格式契约的字节绑定，并确认引述能在 DOCX 原文中找到；缺失、冲突或不可信映射保持未决。外置台账保留完整当前/历史条目和哈希绑定；任何一步均不提高 `submission_ready`，也不表示完成新的语义审查。

以下 V2 overlay、`convert.sh` 和 API 说明属于旧版兼容工具，不是新文档的来源审查入口，也不能证明学校要求已满足。

**V2 通用毕业论文 LaTeX → DOCX 转换管线（旧版）** — 支持多校配置及转换工具。

[![Status](https://img.shields.io/badge/status-beta-orange)](https://github.com/ccmxigua/thesis-forge)
[![Python](https://img.shields.io/badge/python-3.9+-blue)](https://www.python.org/)
[![Pandoc](https://img.shields.io/badge/pandoc-3.1+-green)](https://pandoc.org/)

---

<div align="center">

## 🤖⚠️ 本项目由 AI 生成 ⚠️🤖

**本项目（包括全部代码、配置文件、文档及 README）由 [OpenClaw](https://github.com/openclaw/openclaw) + DeepSeek 大模型辅助生成。**

所有内容均已经过人工审核和测试验证，但如有疑问请以实际运行结果为准。

</div>

---

## 目录

- [项目简介](#项目简介)
- [设计架构](#设计架构)
- [环境要求](#环境要求)
- [快速开始](#快速开始)
- [目录结构](#目录结构)
- [核心概念](#核心概念)
- [完整使用流程](#完整使用流程)
  - [第一步：准备 Overlay 配置文件](#第一步准备-overlay-配置文件)
  - [第二步：构建参考文档](#第二步构建参考文档)
  - [第三步：运行转换](#第三步运行转换)
  - [第四步：检查输出](#第四步检查输出)
  - [第五步：红队验证（可选）](#第五步红队验证可选)
- [添加新学校](#添加新学校)
- [LLM 辅助提取配置](#llm-辅助提取配置)
- [管线详解](#管线详解)
  - [预处理（preprocess_tex.py）](#预处理preprocess_texpy)
  - [Pandoc 转换](#pandoc-转换)
  - [后处理（postprocess_docx.py）](#后处理postprocess_docxpy)
- [参考文档（reference.docx）](#参考文档referencedocx)
- [红队验证系统](#红队验证系统)
- [常见问题](#常见问题)
- [管线状态](#管线状态)
- [贡献指南](#贡献指南)

---

## 项目简介

写毕业论文时，LaTeX 排版虽然精美，但很多学校要求提交 Word（.docx）格式。手动转换费时费力，而且极难保证格式完全符合学校规范。

**thesis-forge** 解决的就是这个问题：

- 📄 **一条命令转换**：`./convert.sh thesis.tex output.docx overlay.yaml`
- 🏫 **多学校支持**：通过 overlay 配置覆盖学校特有规则，不改核心代码
- 🤖 **LLM 辅助**：提供标准 prompt，用 LLM 从学校规范文档中提取排版参数
- 🔧 **可扩展管线**：预处理 → Pandoc 转换 → 后处理，每步可独立定制
- ✅ **红队验证**：自动对比输出与基线，检测排版回归

本项目的参考实现基于**天津财经大学博士论文规范**，但通过通用 schema 设计，可适配任意高校的论文格式要求。

---

## 设计架构

```
                    ┌─────────────────────────┐
                    │  学校规范文档（PDF/Word）  │
                    └───────────┬─────────────┘
                                │ LLM 提取
                                ▼
┌─────────────────┐    ┌───────────────────────┐
│ config-schema-   │◄───│ config-<school>-       │
│ v2.yaml          │    │ overlay.yaml           │
│ (通用 schema)    │    │ (学校特有配置)          │
└────────┬────────┘    └───────────┬───────────┘
         │                         │
         │         ┌───────────────┘
         │         ▼
         │  ┌──────────────────────┐
         │  │ mapper-v2-to-tjufe.py │
         │  │ (schema → Pandoc meta)│
         │  └──────────┬───────────┘
         │             │
         │             ▼
         │  ┌──────────────────────┐
         │  │   Pandoc metadata     │
         │  └──────────┬───────────┘
         │             │
         ▼             ▼
  ┌─────────────────────────────────────────┐
  │              convert.sh                  │
  │                                         │
  │  ① preprocess_tex.py  ← 预处理 LaTeX    │
  │  ② pandoc + lua filter ← 核心转换       │
  │  ③ postprocess_docx.py ← 后处理 DOCX    │
  └─────────────────────┬───────────────────┘
                        │
                        ▼
               ┌────────────────┐
               │  output.docx   │
               └────────────────┘
```

**设计理念**：

- **单一 Schema，多校 Overlay**：`config-schema-v2.yaml` 定义完整的通用论文配置结构，每个学校只需提供一个轻量 overlay 覆盖差异字段。核心代码（mapper、filter、预处理/后处理脚本）对任何学校通用。
- **LLM 辅助提取**：由 LLM 从学校官方模板规范中提取字段值，经人工审核后形成 overlay。`prompts/extract-config.md` 提供了完整的提取指南。
- **Mapper 桥接**：`mapper-v2-to-tjufe.py` 将 V2 schema 映射为下游 Pandoc 管线可用的 metadata YAML。

---

## 环境要求

| 依赖 | 最低版本 | 安装方式 | 用途 |
|------|---------|---------|------|
| **Python** | 3.9+ | [python.org](https://www.python.org/) | 预处理/后处理/mapper 脚本 |
| **Pandoc** | 3.1+ | `brew install pandoc` 或 [pandoc.org](https://pandoc.org/installing.html) | LaTeX → DOCX 核心转换 |
| **PyYAML** | 6.0+ | `pip install pyyaml` | YAML 配置文件解析 |
| **Git**（可选） | — | `brew install git` | 克隆仓库 |
| **LLM API**（可选） | — | 任意 OpenAI 兼容 API | 用 LLM 自动提取学校配置 |

**快速安装**（macOS）：

```bash
# 安装 Pandoc
brew install pandoc

# 安装 Python 依赖
pip3 install pyyaml
```

---

## 快速开始

### 三步体验

```bash
# 1. 克隆仓库
git clone https://github.com/ccmxigua/thesis-forge.git
cd thesis-forge

# 2. 填写你的个人信息到 overlay 文件
cp schema/config-tjufe-overlay.example.yaml my-config.yaml
# 编辑 my-config.yaml，将 <...> 占位符替换为你的真实信息

# 3. 运行转换
./convert.sh thesis.tex output.docx my-config.yaml
```

转换完成后，`output.docx` 就是符合格式要求的 Word 文档。

### 完整流程（五步）

详见下方 [完整使用流程](#完整使用流程) 章节。

---

## 目录结构

```
thesis-forge/
│
├── convert.sh                              # 🚀 主入口：一键转换脚本
├── validate.sh                             # 🔍 红队验证：对比输出与基线
├── reference.docx                          # 📐 参考样式文档（Pandoc --reference-doc）
│
├── schema/                                 # 配置层
│   ├── config-schema-v2.yaml               #    V2 通用 schema（所有字段定义 + 默认值）
│   └── config-tjufe-overlay.example.yaml   #    天财 overlay 示例（脱敏版）
│
├── scripts/                                # 工具脚本
│   ├── mapper-v2-to-tjufe.py               #    schema overlay → Pandoc metadata 桥接
│   ├── preprocess_tex.py                   #    LaTeX 预处理（交叉引用/公式标记等）
│   ├── postprocess_docx.py                 #    DOCX 后处理（页面/样式/页码修正）
│   ├── build_reference_docx.py             #    从 schema 构建 reference.docx
│   ├── patch_preprocess_generic_markers.py #    通用标记预处理补丁
│   ├── patch_preprocess_bibliography.py    #    参考文献预处理补丁
│   ├── patch_postprocess_labels.py         #    标签后处理补丁
│   ├── patch_postprocess_marker_regex.py   #    标记正则后处理补丁
│   └── ...
│
├── filters/                                # Pandoc Lua 过滤器
│   └── thesis-v2.lua                       #    论文专用 Lua filter
│
├── csl/                                    # 参考文献格式
│   └── china-national-standard-gb-t-7714-2015-numeric.csl  # GB/T 7714-2015
│
├── prompts/                                # LLM prompt 模板
│   └── extract-config.md                   #    从学校规范文档提取 overlay 的 prompt
│
├── tests/                                  # 测试文件
│   └── sample-thesis.tex                   #    样本论文（用于验证）
│
├── redteam/                                # 红队验证系统
│   ├── extract_docx.py                     #    提取 DOCX 内部属性为 JSON
│   ├── compare.py                          #    对比基线 vs 候选输出
│   ├── report.md                           #    验证报告
│   ├── baseline/                           #    基线数据（参考输出）
│   │   ├── styles.json
│   │   ├── paragraphs.json
│   │   ├── numbering.json
│   │   └── page.json
│   └── candidate/                          #    候选数据（当前输出）
│       └── ...
│
└── README.md                               # 本文件
```

---

## 核心概念

### Schema（通用配置模型）

`schema/config-schema-v2.yaml` 定义了一套跨高校的论文排版规范描述语言，涵盖：

| 分类 | 涵盖内容 |
|------|---------|
| **school** | 学校名称、规范版本 |
| **metadata** | 作者、导师、专业、题目等论文元数据 |
| **degree_levels** | 博士/硕士/专硕的摘要字数、正文字数要求 |
| **page** | 纸张大小、页边距（twips） |
| **cover** | 封面文字、信息表字段、样式 |
| **title_page** | 扉页布局、英文标题、信息表 |
| **declarations** | 独创性声明、授权书 |
| **cn_abstract / en_abstract** | 中英文摘要 |
| **cn_keywords / en_keywords** | 关键词格式、分隔符、数量限制 |
| **toc / list_of_figures / list_of_tables** | 目录和图表目录 |
| **sections** | 章节标题格式、编号深度 |
| **appendix** | 附录编号方式 |
| **bibliography** | 参考文献格式、最低数量 |
| **typography** | 中英文字体、行距、字号 |
| **figures_tables** | 图表标题格式、编号、边框 |
| **equations** | 公式编号格式 |
| **header_footer** | 页眉页脚模式、页码格式 |

所有字段都有合理的默认值。Overlay 只需覆盖与默认值不同的字段。

### Overlay（学校特有配置）

Overlay 是学校特异性的轻薄配置文件，只包含**与通用 schema 默认值不同的字段**。

示例（天津财经大学，脱敏版）：
```yaml
school:
  name: "天津财经大学"
  spec_version: "2026.03"

metadata:
  author: "<作者姓名>"

page:
  margins:
    top: 1134     # 2.0cm → twips
    left: 1134    # 2.0cm → twips
```

> ⚠️ 所有单位必须显式标明。长度单位统一使用 **twips**（1 pt = 20 twips，1 cm ≈ 567 twips）。

### Mapper（桥接器）

`mapper-v2-to-tjufe.py` 读取 overlay YAML，映射为 Pandoc 和 Lua filter 可识别的 metadata YAML。不同学校可能需要不同的 mapper，但映射逻辑类似。

### Pipeline（转换管线）

`convert.sh` 串联以下步骤：

1. **预处理**：处理 LaTeX 交叉引用、公式标签、参考文献引用等 Pandoc 不能完美处理的结构
2. **Pandoc 转换**：使用 Lua filter + reference docx + metadata 将 TeX 转为 DOCX
3. **后处理**：修正 DOCX 的页面设置、样式继承、页码格式、图表题注等

---

## 完整使用流程

### 第一步：准备 Overlay 配置文件

有两种方式获得 overlay 文件：

#### 方式 A：人工编写（适合已有天财模板）

```bash
# 复制示例文件
cp schema/config-tjufe-overlay.example.yaml my-thesis-config.yaml

# 用编辑器打开，替换所有 <...> 占位符
# 需要填写的内容包括：
#   - 个人信息：姓名、学号、专业、导师等
#   - 论文信息：题目、提交日期、答辩日期等
#   - 学校信息：学院名称等
vim my-thesis-config.yaml
```

#### 方式 B：LLM 提取（适合新学校）

详见 [LLM 辅助提取配置](#llm-辅助提取配置) 章节。

### 第二步：构建参考文档

`reference.docx` 是 Pandoc 的 `--reference-doc` 参数使用的样式模板。首次使用或修改 schema 后需重新构建：

```bash
python3 scripts/build_reference_docx.py
```

这会根据 `config-schema-v2.yaml` 中的样式定义生成 `reference.docx`。如果仓库中已有预构建的 `reference.docx`，此步可跳过。

### 第三步：运行转换

```bash
# 基本用法
./convert.sh <input.tex> <output.docx> [overlay.yaml] [extra pandoc args...]

# 示例：使用天财 overlay 转换
./convert.sh my-thesis.tex my-thesis.docx schema/config-tjufe-overlay.example.yaml

# 不使用 overlay（使用 schema 默认值）
./convert.sh my-thesis.tex my-thesis.docx

# 传递额外的 Pandoc 参数
./convert.sh my-thesis.tex my-thesis.docx my-config.yaml --bibliography=refs.bib
```

**脚本做了什么**：

1. 运行 mapper 从 overlay + schema 生成 Pandoc metadata
2. 检查并构建 reference.docx（如需要）
3. 运行 preprocess_tex.py 预处理 LaTeX
4. 运行 pandoc 进行转换（with Lua filter + metadata + reference docx）
5. 运行 postprocess_docx.py 后处理输出

### 第四步：检查输出

用 Word 打开 `output.docx`，检查：

- [ ] 封面信息是否正确
- [ ] 扉页布局是否对齐
- [ ] 目录页码是否正确
- [ ] 中英文摘要格式是否规范
- [ ] 章节标题编号是否正确
- [ ] 图表题注格式是否正确（图下、表上）
- [ ] 参考文献格式是否符合 GB/T 7714-2015
- [ ] 页眉页脚是否显示正确
- [ ] 公式编号是否正确

### 第五步：红队验证（可选）

```bash
./validate.sh <config-overlay.yaml>
```

此脚本会：
1. 用你的 overlay 转换 `tests/sample-thesis.tex`
2. 提取输出 DOCX 的内部属性（样式、段落、编号、页面）
3. 与基线对比，生成合规报告

结果示例：
```
✅ Validation PASSED — no CRITICAL or HIGH findings.
```

---

## 添加新学校

假设要为「XX 大学」添加配置支持：

### 1. 获取学校排版规范文档

找到该校研究生院发布的**毕业论文格式规范**（通常为 PDF 或 Word 文档）。

### 2. 用 LLM 生成 Overlay

使用 `prompts/extract-config.md` 中的 prompt，配合你的 LLM 工具：

```bash
# 将规范文档内容 + prompts/extract-config.md 一起发给 LLM
# LLM 会输出一个 YAML overlay 文件
```

你也可以手动编写 overlay：

```bash
cp schema/config-tjufe-overlay.example.yaml config-xxu-overlay.yaml
# 根据 XX 大学的规范修改所有字段
```

### 3. 填写关键参数

至少需要确认以下参数：

| 参数 | 说明 | 常见取值 |
|------|------|---------|
| `page.margins` | 页边距（cm→twips） | 天财：上 2.0/下 1.5/左 2.0/右 2.0 cm |
| `typography.body_font_cn` | 中文正文字体 | 宋体 SimSun |
| `typography.body_line_spacing` | 正文行距 | 固定值 20pt |
| `font_sizes.body` | 正文字号 | 小四 = 12pt |
| `sections.heading1_format` | 一级标题格式 | `第{chapter}章  {title}` |
| `figures_tables.figure.caption_position` | 图题位置 | below（图下） |
| `figures_tables.table.caption_position` | 表题位置 | above（表上） |
| `bibliography.citation_format` | 引用格式 | numeric |
| `cover.top_lines` | 封面顶部文字 | `["XX大学", "博士毕业（学位）论文"]` |

### 4. 测试

```bash
# 使用样本论文测试
./convert.sh tests/sample-thesis.tex test-output.docx config-xxu-overlay.yaml

# 用 Word 打开检查
open test-output.docx

# 运行红队验证
./validate.sh config-xxu-overlay.yaml
```

### 5. （可选）编写新的 Mapper

如果 overlay 结构与天财差异较大，可复制并修改 mapper：

```bash
cp scripts/mapper-v2-to-tjufe.py scripts/mapper-v2-to-xxu.py
# 根据 XX 大学的字段映射关系修改
# 然后在 convert.sh 中切换 mapper
```

---

## LLM 辅助提取配置

`prompts/extract-config.md` 包含一个完整的、逐字段说明的 LLM prompt，用于从学校规范文档中提取排版参数。

### 使用方法

1. 获得学校规范文档的**纯文本内容**（PDF 可用 OCR/转换工具，Word 可直接复制）
2. 将 `prompts/extract-config.md` 的内容 + 规范文档文本一起发送给 LLM
3. LLM 会输出一个 YAML 格式的 overlay 文件
4. 人工审核输出，核对：
   - 单位换算是否正确（cm → twips）
   - 字号转换是否正确（号数 → pt）
   - 空格数是否正确（如 `"第{chapter}章  {title}"` 中"章"后的两个空格）
5. 保存为 `config-<school>-overlay.yaml`

### Prompt 涵盖的内容

- **17 个字段分类**：从 school 基本信息到 header_footer 页眉页脚
- **单位换算表**：cm/inch/mm/pt → twips；中文号数 → pt
- **4 条特殊规则**：脱敏、单位显式、多值选择、缺失参数处理
- **10 项质量检查清单**：输出前的自检项目

---

## 管线详解

### 预处理（preprocess_tex.py）

LaTeX 有许多 Pandoc 不能完美处理的结构，预处理脚本负责：

1. **交叉引用标记**：将 `\ref{fig:xxx}` / `\autoref{tab:xxx}` 转换为 `[[[TJUFE_XREF:label|text]]]` 标记，供 Pandoc 透传
2. **公式编号标记**：为 `equation`/`align` 等环境插入 `[[[TJUFE_EQLABEL:xxx]]]` 标记
3. **\label 处理**：将 `\label{xxx}` 转换为 `TJUFE_LABEL__xxx__` 透传标记
4. **参考文献预处理**：处理 BibTeX 引用，支持 `\cite`/`\citep`/`\citet` 等变体
5. **辅助文件解析**：读取 `.aux` 文件获取交叉引用信息

这些标记在 DOCX 后处理阶段被还原为标准格式。

### Pandoc 转换

```bash
pandoc preprocessed.tex \
  --from=latex+raw_tex \
  --to=docx \
  --standalone \
  --reference-doc=reference.docx \
  --lua-filter=filters/thesis-v2.lua \
  --metadata-file=<mapper-output>.yaml \
  -o raw.docx
```

- **`--reference-doc`**：提供样式模板（字体、字号、间距等）
- **`--lua-filter`**：`thesis-v2.lua` 处理 Pandoc AST，负责章节编号、图表标题前缀、中英文摘要布局等
- **`--metadata-file`**：传递 mapper 生成的 metadata

### 后处理（postprocess_docx.py）

DOCX 本质是 ZIP 包，后处理脚本直接操作 XML：

1. **页面设置**：修正 sectPr 中的页面尺寸、页边距
2. **样式修正**：修正 Pandoc 生成的样式继承关系
3. **页码格式**：设置前置页码（罗马数字）和正文页码样式
4. **图表题注**：从透传标记还原交叉引用
5. **脚注格式**：设置脚注编号样式（如 ①②③）
6. **表格边框**：设置三线表样式
7. **目录占位**：插入 TOC 域代码

---

## 参考文档（reference.docx）

`reference.docx` 是 Pandoc 样式参考的核心。它定义了 Word 文档中所有可用样式的外观：

- 标题样式（Heading 1/2/3）
- 正文样式（Normal、Body Text）
- 封面/扉页专用样式（CoverDate、TitlePageDegree 等）
- 图表题注样式（Image Caption、Table Caption）

**构建方式**：

```bash
python3 scripts/build_reference_docx.py
```

此脚本从 `config-schema-v2.yaml` 读取样式定义（字体、字号、行距等），生成对应的 `reference.docx`。

**何时需要重新构建**：
- 修改了 schema 中的字体/字号/行距设置
- 添加了新的自定义样式
- 首次克隆仓库（如果预构建的 reference.docx 不可用）

---

## 红队验证系统

`validate.sh` 实现了一套**自动化排版合规验证**：

```
validate.sh overlay.yaml
    │
    ├── [0/3] 提取基线 reference.docx 属性
    │
    ├── [1/3] convert.sh → 生成候选 DOCX
    │
    ├── [2/3] extract_docx.py → 提取候选 DOCX 属性
    │
    └── [3/3] compare.py → 对比基线 vs 候选
            │
            ├── 页面：宽度、高度、页边距
            ├── 样式：样式列表、基本属性
            ├── 段落：段落数量、样式分布
            ├── 编号：编号定义
            └── → report.md
```

**严重级别**：
- **CRITICAL**：页面尺寸不一致（A4 vs 非标）
- **HIGH**：页边距偏差
- **MEDIUM**：段落数差异
- **LOW**：可忽略的微小差异

**使用方法**：

```bash
# 首次运行：建立 baseline（只需一次）
./validate.sh config-tjufe-overlay.example.yaml

# 修改代码后重新验证
./validate.sh config-tjufe-overlay.example.yaml
```

如果验证失败，检查 `redteam/report.md` 了解具体差异。

---

## 常见问题

<details>
<summary><b>Q: 转换后中文变成乱码/方框？</b></summary>

检查 `reference.docx` 中是否正确设置了中文字体（如 SimSun 宋体）。重新运行 `python3 scripts/build_reference_docx.py` 构建参考文档。
</details>

<details>
<summary><b>Q: 页码不连续或格式错误？</b></summary>

这是 Pandoc 的已知限制。后处理脚本会自动修正分节符和页码格式。如果仍有问题，在 Word 中手动检查「布局 → 分隔符 → 下一页」，确保前置部分和正文之间有正确的分节符。
</details>

<details>
<summary><b>Q: 参考文献格式不符合 GB/T 7714-2015？</b></summary>

项目使用 `csl/china-national-standard-gb-t-7714-2015-numeric.csl`。确认你的 `.bib` 文件中条目信息完整。如果缺少必要字段（如 `language`、`location`），CSL 可能无法正确渲染。
</details>

<details>
<summary><b>Q: 公式编号变成了 (1) 而不是 (1-1)？</b></summary>

检查 overlay 中 `equations.numbering` 是否设为 `chapter-seq`，以及 `equations.label_format` 是否为 `（{chapter}-{seq}）`。
</details>

<details>
<summary><b>Q: 图/表的题注跑到了错误的位置？</b></summary>

中国高校标准：图题在图**下方**（`figure.caption_position: "below"`），表题在表**上方**（`table.caption_position: "above"`）。检查你的 overlay 配置是否正确。
</details>

<details>
<summary><b>Q: 如何调试管线中的某一步？</b></summary>

```bash
# 只运行预处理，查看输出
python3 scripts/preprocess_tex.py input.tex preprocessed.tex

# 只运行 Pandoc（不经过 convert.sh）
python3 scripts/mapper-v2-to-tjufe.py my-config.yaml metadata.yaml
pandoc preprocessed.tex --from=latex+raw_tex --to=docx \
  --reference-doc=reference.docx \
  --lua-filter=filters/thesis-v2.lua \
  --metadata-file=metadata.yaml \
  -o raw.docx

# 只运行后处理
python3 scripts/postprocess_docx.py raw.docx final.docx
```
</details>

<details>
<summary><b>Q: 我不是天财的学生，能用吗？</b></summary>

完全可以。天财只是参考实现。按照 [添加新学校](#添加新学校) 的步骤，创建你学校的 overlay 即可。核心管线（preprocess → pandoc → postprocess）对所有学校通用。
</details>

---

## 管线状态

| 模块 | 状态 | 说明 |
|------|------|------|
| V2 通用 Schema | ✅ 完成 | `config-schema-v2.yaml` |
| 天财 Overlay | ✅ 完成 | 脱敏示例版 |
| Mapper 桥接 | ✅ 完成 | `mapper-v2-to-tjufe.py` |
| LaTeX 预处理 | ✅ 完成 | 交叉引用、公式、参考文献处理 |
| Pandoc Lua Filter | ✅ 完成 | `thesis-v2.lua` |
| DOCX 后处理 | ✅ 完成 | 页面、样式、页码修正 |
| 参考文档构建 | ✅ 完成 | `build_reference_docx.py` |
| 红队验证 | ✅ 完成 | 基线对比 + 合规报告 |
| LLM Prompt | ✅ 完成 | `prompts/extract-config.md` |
| GB/T 7714 CSL | ✅ 完成 | 中文参考文献标准格式 |
| 集成测试 | ⏳ 开发中 | 多校样本测试 |
| 更多学校 Overlay | ⏳ 待社区贡献 | 欢迎 PR |

---

## 贡献指南

欢迎贡献！以下是几种参与方式：

### 添加你的学校

1. Fork 本仓库
2. 按照 [添加新学校](#添加新学校) 创建 overlay 文件
3. 使用 `tests/sample-thesis.tex` 测试通过
4. 提交 PR（包含脱敏后的 overlay + 更新的 README）

### 改进管线

- **过滤器增强**：`filters/thesis-v2.lua` 欢迎更多 LaTeX 结构的支持
- **后处理完善**：`scripts/postprocess_docx.py` 欢迎更多格式修正
- **新 Mapper**：如果你的学校需要不同的 metadata 映射，欢迎贡献新的 mapper

### 报告问题

在 [Issues](https://github.com/ccmxigua/thesis-forge/issues) 中提交：
- 你的学校名称和规范文档来源
- 遇到的具体问题（最好附上截图）
- 使用的 overlay 配置（脱敏后）
- 日志输出

---

# Native image-based page review

The existing `pdf_visual_audit.py` is a deterministic raster sanity check; it
does not interpret page layout. The optional `visual_page_review.py` workflow
renders every physical page of the final PDF to PNG, binds the final DOCX, PDF,
Word render report, format spec, extracted source clauses, prompts, images, and
responses by SHA-256, and sends exactly one native image-attached Codex request
per page. The CLI must expose `--image` and `--output-schema`; there is no
text-only fallback, provider fallback, retry, or resume. The project default
model remains `gpt-6-luna`. The requested model and effort are recorded; actual
route identity and model-side image consumption are not observable from the
local CLI and are not claimed as verified.

Preparation is local and makes no model request:

```sh
python scripts/visual_page_review.py FINAL.docx FINAL.pdf \
  --render-report word-render-report.json \
  --format-spec format-spec.json \
  --source-clauses requirement-clauses.json \
  --work-dir build/visual-review-new
```

To deliberately invoke the existing native Codex route, add both
`--auto-host-agent --host-runtime codex`. This permits at most one request per
PDF page; the run stops at the first failed, invalid, or unassessable response
and never retries or resumes. It can consume substantial model budget. Each
response is checked against a strict page schema, normalized image-region bounds, and the current
requirement-to-source-clause graph. A page issue, uncertainty, missing page,
timeout, malformed response, stale input hash, or changed review code blocks
the visual gate. Reports retain the attempted/completed distinction and an
unreviewed-page ledger. The `--preflight-only` option only checks locally
installed Codex CLI flags and never contacts a model.

Full post-render acceptance requires verified per-page visual evidence and
independent native observation receipts from WPS and Microsoft Word for the
same final DOCX, along with Word's signed export, PDF checks, and source and
format audits. Review the [native capture and signing steps](docs/dual-native-release.md).

After both editors' native reviews pass, the acceptance coordinator can
continue using the matching final DOCX, Word PDF and signed Word render report.

```sh
python scripts/post_render_acceptance.py PRE_RENDER.docx FINAL_WORD.docx FINAL.pdf \
  --render-report word-render-report.json \
  --visual-audit pdf-visual-audit.json \
  --format-spec format-spec.json \
  --pre-validation pre-render-validation.json \
  --submission-audit final-submission-audit.json \
  --format-comparison final-format-comparison.json \
  --acceptance-out post-render-acceptance.json \
  --official-template official-template.docx \
  --official-style-map official-style-map.json \
  --generated-style-map generated-style-map.json \
  --visual-review-report visual-review-human-manifest.json \
  --word-native-receipt word-native-receipt.json \
  --wps-native-receipt wps-native-receipt.json \
  --reuse-existing-word-render \
  --source-clauses requirement-clauses.json
```

This mode requires an exact path/hash match and a Word-scoped render report;
it does not render or update fields. The normal visual verifier, submission
audit (including both native receipts), and format comparison still run.
The normal path starts a fresh Word render when the reuse flag is omitted.

## 许可证

本项目仅供学术用途。各学校的排版规范版权归相应学校所有。
