# GitHub 开源资料核验记录

核验日期：2026-12-12。检索围绕“端口/有向连线建模、可编辑 SVG 分组、SVG 到 PNG/PDF 导出”。仅阅读原始仓库的 README、LICENSE、打包元数据和关键实现；未运行仓库脚本，未读取其他参赛者提交或预制答案。以下采用决定均指本题独立实现，不复制源代码。

## 1. mozman/svgwrite

- 原始仓库：https://github.com/mozman/svgwrite
- 核验版本：`1.4.3`；`master` commit [`cd10a7ed1982de77ba85ff4556e154187d7f14bc`](https://github.com/mozman/svgwrite/commit/cd10a7ed1982de77ba85ff4556e154187d7f14bc)，commit API 显示日期 2022-07-14、消息 `release v1.4.3`。
- README：<https://raw.githubusercontent.com/mozman/svgwrite/master/README.rst>。说明输入为 Python 绘图对象，输出为新 SVG；明确“不读取既有 SVG、不导入既有 SVG”。纯 Python、无外部依赖；仓库处于 inactive/maintenance 状态。
- LICENSE：<https://raw.githubusercontent.com/mozman/svgwrite/master/LICENSE.TXT>。MIT，Copyright (c) 2012 Manfred Moitzi，要求副本或实质部分保留版权和许可通知。
- 关键实现：[`svgwrite/container.py`](https://raw.githubusercontent.com/mozman/svgwrite/cd10a7ed1982de77ba85ff4556e154187d7f14bc/svgwrite/container.py) 的 `Group`、`Defs`、`Marker`、`SVG`。`Group` 用命名 `g` 组织相关图形并保留文档语义；`Marker` 可设置 `refX/refY`、`markerWidth/markerHeight` 和 `orient`；`SVG` 将 `defs` 置于文档前部。[`setup.py`](https://raw.githubusercontent.com/mozman/svgwrite/cd10a7ed1982de77ba85ff4556e154187d7f14bc/setup.py) 用于核对版本读取和打包方式。
- 可借鉴方法：用语义化 `g` 分组维持可编辑结构；集中定义箭头 marker；给组与对象稳定 ID。
- 限制：不是既有 SVG 编辑器，也不负责科学连接校验或 PNG/PDF 导出；维护状态不适合作为本题新增核心依赖。
- 采用决定：借鉴分组和 marker 组织方法，使用 Python 标准库 `xml.etree.ElementTree` 独立生成 SVG；不复制其实现，不引入 svgwrite 依赖。

## 2. Kozea/CairoSVG

- 原始仓库：https://github.com/Kozea/CairoSVG
- 核验版本：`2.9.1`；`main` commit [`3b7a250c9e955db9c3cdf525d5b5027a9a396201`](https://github.com/Kozea/CairoSVG/commit/3b7a250c9e955db9c3cdf525d5b5027a9a396201)，commit API 显示日期 2026-09-07、消息 `Version 2.9.1`。
- README：<https://raw.githubusercontent.com/Kozea/CairoSVG/main/README.rst>。基于 Cairo，将 SVG 转为 PDF、EPS、PS、PNG；支持 Python 3.10+。
- LICENSE：<https://raw.githubusercontent.com/Kozea/CairoSVG/main/LICENSE>。`setup.cfg` 进一步标明 LGPL-3.0-or-later；许可证文本允许按 LGPL 条款使用、复制和修改，并包含对应通知与再分发条件。
- 关键实现：[`cairosvg/__init__.py`](https://raw.githubusercontent.com/Kozea/CairoSVG/3b7a250c9e955db9c3cdf525d5b5027a9a396201/cairosvg/__init__.py) 的 `SURFACES`、`svg2png`、`svg2pdf`。接口接受 `bytestring`、`file_obj` 或 `url`，支持 `write_to`、`output_width`、`output_height` 等参数。
- 依赖：[`setup.cfg`](https://raw.githubusercontent.com/Kozea/CairoSVG/3b7a250c9e955db9c3cdf525d5b5027a9a396201/setup.cfg) 列出 `cairocffi`、`cssselect2`、`defusedxml`、`pillow`、`tinycss2`，Python `>=3.10`；实际运行还需 Cairo 后端。
- 可复用点：同一最终 SVG 分别栅格化 PNG 和矢量化 PDF，避免两条独立绘图路径造成内容不一致。
- 限制：转换保真度受 Cairo、字体和 SVG 特性影响；生成文件仍需重开、检查像素和页面，不能以转换调用返回代替验收。
- 采用决定：作为未打包进提交包的外部运行依赖调用公开 API；不复制 CairoSVG 代码。依赖声明保留项目名、版本范围和许可证说明。若环境缺少 Cairo，则明确部分失败，不伪造导出。

## 3. mermaid-js/mermaid

- 原始仓库：https://github.com/mermaid-js/mermaid
- 核验版本：`13.0.0-beta.6`；默认分支 `develop`，commit [`37aed1afb1cba9288486adfc4e586b4785714bb1`](https://github.com/mermaid-js/mermaid/commit/37aed1afb1cba9288486adfc4e586b4785714bb1)，commit API 显示日期 2026-12-12。仓库元数据标记 MIT。
- README：<https://raw.githubusercontent.com/mermaid-js/mermaid/37aed1afb1cba9288486adfc4e586b4785714bb1/README.md>。说明 Markdown-like 文本到图；当前 v13 重构为多个包，可输出一致结果。根 `packages/mermaid/package.json` 标明 Node `>=20` 及多个 workspace 依赖。
- LICENSE：<https://raw.githubusercontent.com/mermaid-js/mermaid/37aed1afb1cba9288486adfc4e586b4785714bb1/LICENSE>。MIT，Copyright (c) 2014–2022 Knut Sveidqvist，要求保留版权和许可通知。
- 关键实现：
  - [`packages/diagram-flowchart/README.md`](https://raw.githubusercontent.com/mermaid-js/mermaid/37aed1afb1cba9288486adfc4e586b4785714bb1/packages/diagram-flowchart/README.md)：输入为 flowchart 文本，经 parser、model、layout、SVG renderer 输出；警告 beta API 可变化并建议固定精确版本。
  - [`src/parser/model.ts`](https://raw.githubusercontent.com/mermaid-js/mermaid/37aed1afb1cba9288486adfc4e586b4785714bb1/packages/diagram-flowchart/src/parser/model.ts)：`FlowModel` 分离 `vertices` 与 `edges`；边保留 `type`、`stroke` 等属性，诊断与绘制分开。
  - [`src/render/prepare.ts`](https://raw.githubusercontent.com/mermaid-js/mermaid/37aed1afb1cba9288486adfc4e586b4785714bb1/packages/diagram-flowchart/src/render/prepare.ts)：布局前测量标签并构造节点/边视图。
  - [`src/render/render.ts`](https://raw.githubusercontent.com/mermaid-js/mermaid/37aed1afb1cba9288486adfc4e586b4785714bb1/packages/diagram-flowchart/src/render/render.ts)：按 clusters、edgePaths、edgeLabels、nodes 等结构写 SVG，对象带 `data-id`、语义类和箭头。
- 可复用点：顶点与边分型存储；抽取/诊断与布局/绘制分离；先测量文本再布局；SVG 对象保留稳定标识。
- 限制：通用流程图不自动保证物理端口、方向冲突或交叉无连接规则；v13 beta 和 Node/workspace 依赖增加运行负担。
- 采用决定：借鉴模型分层、文本测量和对象标识方法；独立实现端口约束与装置校验，不复制代码，不引入 Mermaid/Node 依赖。

## 未能核验的尝试：Graphviz

- 目标仓库：https://github.com/graphviz/graphviz 。先后尝试 `web_fetch` 读取 commit API、README、LICENSE、`lib/dotgen/dotsplines.c`，以及本机只读 HTTP 请求。
- 实际结果：抓取工具报告页面不可用/404；GitHub commit API 返回 HTTP 409 `Git Repository is empty`，README 与 LICENSE 原始地址返回 404。搜索结果主要落到第三方 fork，未将其冒充原始仓库，也未据 fork 推断当前官方许可或实现。
- 采用决定：不使用 Graphviz，不记录未经当前原始仓库核验的版本、许可证或代码结论。布局由本题确定性 Python 算法完成。

## 总采用边界

本题只复用上述公开方法：显式图模型、语义 SVG 分组、统一 marker、同一 SVG 多格式导出。核心模型、校验、布局、SVG 生成和测试均独立编写；没有复制三个项目的源代码，因此没有需随代码附入的第三方源码片段。CairoSVG 作为外部依赖使用，其项目与许可证在 `requirements.txt` 和 `SUBMISSION.md` 明示。包内装置数据只用于接口演示，不是正式案例答案。
