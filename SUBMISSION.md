# SUBMISSION｜实验装置与技术路线图

## 好任务

本题将已有、非敏感且能定位出处的装置资料转化为可编辑、可导出、可复核的图稿，而不是生成实验方案。任务中的关键困难是保持部件、数量、端口、连接、步骤、流向和来源之间的一致关系，并准确表达串并联、回路、方向及交叉无连接。本 Skill 将这些关系显式建模，适合正式案例材料不完整时先完成结构化抽取、再确定性绘制的工作流。

边界已写入 `SKILL.md`：不猜缺失参数，不自动补端口或连线，不把自动布局解释为实际空间方位。输入冲突会阻止成品导出；悬空端口、缺数量和缺来源会保留警示。

## 好作品

### 独立实现

- `scripts/apparatus_route.py`：模型规范化、局部变更、端口/方向/编号/步骤校验、串并联与回路分析、确定性布局、分层 SVG、对应表和导出重开检查。
- `SKILL.md`：输入发现、对象 schema、执行顺序、脚本接口、失败分支与复核要求。
- `examples/minimal/`：仅用于说明接口的最小合成输入，不是正式案例答案。
- `requirements.txt`：实际导出与检查依赖。

SVG 使用命名 Inkscape 图层和稳定 `data-id`；部件、端口、连线、步骤和文字均可单独编辑。物料流、信号流、先后关系共用固定颜色、线型、箭头和图例映射。PNG 与 PDF 均从最终 SVG 生成，避免三套绘图逻辑产生差异。

### 来源与许可

GitHub 调研与采用决定记录在 `REFERENCES.md`。方法参考 svgwrite 的语义分组、Mermaid 的图模型/诊断分离，以及 CairoSVG 的统一 SVG 导出接口；核心代码未复制自这些项目。CairoSVG 以 LGPL-3.0-or-later 外部依赖方式调用，不随包 vendoring；Mermaid 与 svgwrite 不是运行依赖。

### 安装、依赖与最小调用

要求 Python 3.10+。CairoSVG 2.9.1 的仓库元数据支持 Python 3.10–3.14；实际运行还需可用的 Cairo 系统后端。PNG 检查需要 Pillow，PDF 深度检查需要 PyMuPDF。中文导出还依赖系统字体：Windows/Microsoft YaHei、macOS/PingFang SC、Linux/Noto Sans CJK SC；字体缺失会导致方框，必须通过真实渲染目检，不能只看 PDF 文本提取结果。

在 `submission/` 目录执行：

```bash
python -m pip install -r requirements.txt
python scripts/apparatus_route.py \
  --input examples/minimal \
  --work /tmp/apparatus-work \
  --output /tmp/apparatus-output
```

预期输出位于 `/tmp/apparatus-output`：`apparatus_route.svg`、真实 `apparatus_route.png`、单页 `apparatus_route.pdf`、`diagram_model.json`、`mapping_table.md/csv`、`validation.json`、`export_report.json`、`sources.json`、`changes.json`、`original/source_model.json` 和 `result.json`。该最小合成例无缺失字段，预期 `result.json.status` 为 `completed`；这是接口预期，不是预先写入的正式案例结果。

平台安装后的标准调用：

```bash
python /skills/weekly-skill/scripts/apparatus_route.py \
  --input /input --work /app/work --output /app/output
```

若由执行代理从论文或附件抽取模型，先写 `/app/work/diagram_model.json`，再增加 `--model /app/work/diagram_model.json`。局部改名和断连可增加 `--changes /app/work/changes.json`；只支持 `rename_component` 与 `disconnect`，未知操作不会静默忽略。

### 输出复核

- 模型错误：退出码 2，写失败 `result.json` 与对象级 `validation.json`，不输出冒充成品的 PNG/PDF。
- 导出或重开错误：退出码 3，保留已生成的真实文件并标明失败，不改扩展名补缺。
- 未预期错误：退出码 4，工作目录保留 `error.log`。
- 正常但有悬空端口等警示：退出码 0，状态为 `completed_with_warnings`，人工确认事项写入 `result.json`。

## 好效果

预期使用收益是减少重复整理对应表、逐条核对端口和分别维护多格式图稿的操作，并使局部改名、断连能够联动更新图稿、表格和校验记录。创新点集中于端口级约束、流向/拓扑分型、交叉无连接语义和原稿—变更—导出证据链。

当前没有正式案例、真实白板对照或平台重复实验结果，因此不声称得分、提速比例或相对其他方案的增益。可核验效果以合成正常、变更、异常三条路径的实际运行记录为准；这些测试证明软件行为，不证明正式案例中的科学内容已被人工确认。

### 可复核合成对照

基线 Zrescent/zzu-p2-04-apparatus-3 的 b4d8530 与本版均使用 Python 3.11、无 CairoSVG 的环境。将 minimal 中 A、B 改为光源和光屏，连接改为 signal 光信号，S1 核对连接，增加 S2（order 2，依赖 S1，核对光屏编号，关联 B，来源 task.md#步骤S2），同步更新 task.md。各组独立运行。

|输入|基线|本版|
|---|---|---|
|正常与单独将 B 改名为观察屏|两次均在导出时退出 3|两次均退出 0，备用 PNG 与栅格 PDF，提示 PDF 深检未执行|
|仅把 S1.order 改为 3|通过模型校验，进入导出|退出 2，dependency_order_conflict|
|仅把终点改为 B.GONE|退出 2，unknown_port|同样拦截|

以上仅说明该环境的合成测试。原仓库没有独立 LICENSE，本版基于作者自有代码，不授予额外第三方许可。
