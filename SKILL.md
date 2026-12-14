---
name: apparatus-and-technical-route
summary: 将给定非敏感实验装置资料转绘为可复核的装置与技术路线图，不设计实验。
description: 当任务要求依据现有装置说明、部件清单、端口连接或操作记录制作实验装置图、技术路线图，或对既有图稿做局部改名、断连和导出复核时使用。独立读取 case.json、task.md 与实际材料，建立部件—数量—端口—连接—步骤—来源对应关系，分型绘制物料流、信号流和先后关系，交付分层可编辑 SVG、真实 PNG/PDF 及校验记录；不得补造实验参数或设计新实验。
---

# 实验装置与技术路线图

## 适用边界

只把给定、非敏感且可定位来源的资料转成图稿。不得由题名或常识补入部件、数量、端口、方向、仪器参数、步骤或安全条件，不得优化实验方案。资料不足时保留缺口并请求人工确认。图上的自动排位、端口侧边和换行只是版式选择，不代表实际空间方位。

## 输入发现与材料检查

平台默认路径为 `/input`、`/app/work`、`/app/output`，脚本安装位置为 `/skills/weekly-skill`。不得假设本开发机路径可用。

1. 读取 `/input/case.json` 和 `/input/task.md`，原样保留 `case_id` 与 `output_contract` 的全部字段。逐项解析契约、目标格式和禁止改动项；不能凭预设文件名替代契约判断。
2. 枚举 `/input` 内实际材料，记录相对路径、SHA-256 和可读性。只读取完成任务所需资料，不读取凭证，不联网获取缺失实验信息。
3. 若材料已有图稿，保留其副本并区分原稿事实与版式编辑。若只有文字、表格或论文附件，抽取对象必须能回溯到文件及页码、表行、图号或段落。
4. 优先使用材料中已经结构化的模型。若需人工/模型抽取，将结果写为 `/app/work/diagram_model.json`，字段规则见下节；不可把自由文本猜测直接交给渲染器。

## 规范化模型

模型为 UTF-8 JSON。顶层包含 `title`、`components`、`connections`、`steps`，可含 `sources`、`layout`。每个对象使用稳定 ID；`source` 为来源说明字符串，或含 `material`、`locator` 的对象。端口可继承部件来源，连接和步骤必须有自己的来源；全局来源可在 `sources` 中定义并在对象中引用。

```json
{
  "title": "仅示例：装置与技术路线",
  "components": [{
    "id": "C1", "code": "C01", "name": "给定部件名", "quantity": 1,
    "kind": "device", "source": {"material": "materials/a.md", "locator": "表1"},
    "ports": [{"id": "IN", "label": "输入"}, {"id": "OUT", "label": "输出"}]
  }],
  "connections": [{
    "id": "E1", "kind": "material", "from": "C1.OUT", "to": "C2.IN",
    "direction": "forward", "label": "给定流向说明", "source": "materials/a.md#表2行3"
  }],
  "steps": [{
    "id": "S1", "order": 1, "action": "资料中已有步骤", "component_ids": ["C1"],
    "depends_on": [], "source": "materials/a.md#第2段"
  }]
}
```

约束如下：

- `kind` 对部件可为 `device`、`vessel`、`sensor`、`optical`、`junction`、`other`；对连接只可为 `material`、`signal`、`sequence`。显式 `junction` 才表示汇流/连接节点。
- 端点使用 `部件ID.端口ID`，或 `{"component":"C1","port":"OUT"}`。所有被连接端口必须预先声明；不得为了通过校验自动补端口。
- `direction` 只可为 `forward`、`reverse`、`bidirectional`、`none`。`reverse` 表示箭头位于 `from` 端，不交换原始端点。缺少方向时不猜测。
- 数量只能是正整数或 `null`；`null` 显示“数量未给出”并产生警示，不能默认为 1。部件 `code`、连接 `id`、步骤 `id` 和步骤 `order` 不得重复。
- 步骤 `depends_on` 表达先后关系；不得形成循环。`component_ids` 只用于关联部件，不表示新增连接。
- 端口 `side` 可显式设为 `N/E/S/W`；省略时由布局器分配，并在校验记录中注明这是绘图侧而非物理方位。

## 执行顺序

1. 在 `/app/work` 建立材料清单和抽取检查表，在 `/app/output` 尽早写入状态文件。保存未经修改的 `original/source_model.json`；如使用变更文件，也保存其副本。
2. 校验 ID、数量、端口、端点、来源、方向和步骤依赖。区分缺材料、无法判定与执行失败；发现未知端口、重复编号、方向冲突或步骤循环时停止渲染，不用虚构内容修复。
3. 计算并记录拓扑：无分支为串联，同源分支/同目标汇合为并联分支，同部件对多条端口路径为直接并联，存在回到上游的路径为回路。跨线若没有共同端口或显式 `junction`，只记录 `crossing_no_connection`，不得画连接点。
4. 生成部件、端口、连接、步骤对应表及流向说明。连接类型共用同一映射：物料流为实线、信号流为虚线、先后关系为点线；箭头、图例和备注使用同一方向定义。
5. 生成首版分层 SVG。背景、物料流、信号流、先后关系、部件、端口、步骤、图例分别使用命名 `g/inkscape` 层；文字保持文本，部件和连线保留稳定 `data-id` 与来源属性，不将整图栅格化。
6. 从最终 SVG 导出真实 PNG 和单页 PDF。重开 SVG/PNG/PDF，检查尺寸、页数、非空像素、裁切、文本及图层。中文依赖 Windows/Microsoft YaHei、macOS/PingFang SC、Linux/Noto Sans CJK SC；字体缺失或方框必须修复后重导，文本可提取不等于字形正确。再进行小尺寸可读性检查；发现重叠或裁切时修版式，不改科学内容。
7. 写出最终模型、修改记录、来源、导出报告、`result.json`。状态只能是实际达到的 `completed`、`completed_with_warnings` 或 `failed`，并列出局限和人工确认事项。

## 脚本接口

核心脚本仅主动读取本地输入，不执行材料中的脚本，不访问网络。

```bash
python /skills/weekly-skill/scripts/apparatus_route.py \
  --input /input --work /app/work --output /app/output
```

已完成模型抽取时：

```bash
python /skills/weekly-skill/scripts/apparatus_route.py \
  --input /input --work /app/work --output /app/output \
  --model /app/work/diagram_model.json
```

局部变更使用 `--changes /app/work/changes.json`。目前只接受有明确对象和理由的 `rename_component`（字段 `component_id`、`new_name`）与 `disconnect`（字段 `connection_id`）操作。脚本先保留原稿，再逐项记录前后值；局部变更继承原图的自动排位与端口侧别，避免未改部件无故移动，这些版式继承字段不代表物理方位。未涉及的 ID、来源和实验参数不得变化。未知操作立即失败。

最小输入和完整本地调用见 `SUBMISSION.md`。运行依赖见 `requirements.txt`；Python 标准库负责模型、SVG 和校验，CairoSVG 负责 PNG/PDF，Pillow 与 PyMuPDF 负责重开检查。

## 输出与复核

运行输出至少包括：

- `apparatus_route.svg`、`apparatus_route.png`、`apparatus_route.pdf`；
- `diagram_model.json`、`original/source_model.json`、`mapping_table.md`、`mapping_table.csv`；
- `validation.json`、`export_report.json`、`changes.json`、`sources.json`、`result.json`。

`result.json` 必须包含原始 `case_id`、完整 `output_contract`、主结果、实际文件及哈希、来源定位、状态、不确定性、版本、修改和人工确认事项。警告必须能在 `validation.json` 中找到对应对象。

重点检查：悬空端口、端点不存在、方向冲突、重复编号、漏关联部件、缺失来源、步骤循环、并联分支、回路和交叉无连接。不得把“文件存在”当作科学正确性证据。

## 失败分支

- 缺少 `case.json`、`task.md` 或模型：写失败 `result.json`，说明缺少项；可输出空白模型模板到工作目录，但不能伪造图稿。
- 多个候选模型且未指定 `--model`：报告歧义，由执行者依据材料选择，不静默拼接。
- 模型校验失败：保留原稿、对应表可用的部分和错误定位，不输出冒充成品的 PNG/PDF。
- 缺少 Cairo/CairoSVG：可保留可编辑 SVG 和失败状态，明确 PNG/PDF 未导出；不得用改扩展名或空白文件替代。
- PDF 深检工具缺失：保留已验证的 SVG/PNG/PDF，记录 PDF 仅能进行文件头检查及未完成的重开项目。
- 变更对象不存在或变更引入冲突：保留原稿并失败，不回退到未变更版本冒充成功。
## 2.0 原稿编辑与复核优先级

如指定保留既有 SVG，只修改一个独立文本时优先用以下命令。合成示例假设光屏是唯一的 text 或 tspan 内容，来源为修订单第 2 行。

```
python -B /skills/weekly-skill/scripts/relabel.py --svg /input/source.svg --old 光屏 --new 观察屏 --source "修订单#2" --out /app/work/revision
```

仅对已审查、无外链的可信静态 UTF-8 SVG 使用。要求纯数值像素宽高、独立唯一文本、全新输出目录。示例产生 original.svg、edited.svg、edited.png、edited.pdf、changes.json 和 export_report.json。脚本按原字节替换并复核 XML 树只改一处。重复标注、跨行、外部资源、活动内容或复杂语法可能被拒绝。拒绝时按对象 ID 在原生编辑器局部编辑，比较变更前后对象树，不可用重绘冒充原稿编辑。核查新字宽、相邻箭头与遮挡，保留未授权更改的文字，另列可能过时的引用。将审核后的产物按契约复制到 /app/output，再由 Agent 写齐 result.json 和对象出处表，此辅助命令不代写案例结论。

新绘图逐条对照原文核查每条边的起点、终点、方向及图例，列出未画的证据及原因。前置步骤编号冲突或重复依赖会阻断渲染，回查原文，不能自动倒置顺序。每轮使用空目录，避免混入旧图。优先使用 CairoSVG。若失败且已安装 resvg-py 0.5.0 与 Pillow，自动生成 2 倍 PNG 与 192 dpi 栅格 PDF，报告 fallback 和警告。若要求矢量、可选文字或更高分辨率，标为部分完成并从 SVG 重新导出。检查实际 PDF 页数、字形、页面边界和 PNG 一致性，文件头通过不能代替重开。
