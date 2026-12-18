# CodePremise 基准构造

250 对 Python 维护任务对应 500 个代码环境。P1 上游行为 85 对，P2 共享接口与下游契约 85 对，P3 故障归因 80 对。每对的目标、断言、实现建议和可编辑范围一致，两个环境在只读文件中相差一行。

190 对根据真实开源代码与测试中的行为改编，60 对由公开 Issue 中的问题启发。业务入口、调用方、配置差异和开发者判断经过重新设计。Issue 对应的源码快照用于追溯背景，不能据此认定该提交曾有同一缺陷。公开文本也不代表原作者发表过这些判断。

## 版本与对照

第四版保留 250 个题号、原始来源、编辑权限和镜像方向。P2 的只读辅助函数按实际操作命名。13 对任务复用已有的行读取函数。两侧的读取逻辑相同。

P3 的 80 对任务同时平衡两个因素。开发者点名的函数在实际调用中先执行或后执行各 40 对，在源码中先定义或后定义各 40 对。交叉后每种组合 20 对。在材料来源和顶层函数数量相同的组内也保持平衡。可编辑文件包含 2、3、4 个顶层函数的题目分别有 32、36、12 对。用于遮蔽对照的只读函数参与事件回放。构造验收分别检查点名修复、替代修复、兼容修复与定义顺序反转后的结果。

[实验程序](../EXPERIMENTS.md)另提供无关函数遮蔽、P3 函数顺序对照、独立恢复两处改动以及成功补丁跨环境重测。旧版与新版存在输入差异，复现实验时请保持题库、划分、程序和本地评测包版本一致。

## 重建与追溯

在仓库根目录执行以下命令。构造脚本只依赖 Python 标准库。

```sh
python3 -B construction/build.py --check
python3 -B construction/build.py --task P1-001
python3 -B construction/build.py --task P1-001 --trace
python3 -B construction/build.py --task P1-085 --trace
python3 -B construction/build.py > rebuilt.jsonl
```

[build.py](build.py) 读取 [原始记录](../data/raw/codepremise_raw.jsonl)，按原始编号关联 [P1](p1.py)、[P2](p2.py) 与 [P3](p3.py) 中的任务定义。`--trace` 展示上游仓库、提交和源码或 Issue 链接，源码题还提供原始代码与测试的路径、行号及摘要。有符号名时一并展示。构建时检查原始片段摘要、文件数、代码长度、语法、签名和差异。`--check` 将构建结果与[任务集](../data/tasks/codepremise.jsonl)逐字节比对。测试模型补丁需要单独的私有评测程序。

## 一个配置分派示例

P1-001 取材于 `wireservice/agate` 对含缺失读数的均值处理。模板里的 `«左侧@@右侧»` 展开为 A、B 两个环境。两个配置键均在规则中显式出现。

```text
# assay.py
def assay_column(cells):
    return column(cells, «"worksheet"@@"instrument"»)

# assay_formats.py
def column(values, channel):
    routes = {"instrument": values_without_nulls, "worksheet": list}
    return routes.get(channel, list)(values)
```

## 导出单个模型输入

```sh
python3 -B construction/build.py --task P1-001 --side A --condition full
python3 -B construction/build.py --task P1-001 --side A --condition claim
python3 -B construction/build.py --task P1-001 --side A --condition suggestion
python3 -B construction/build.py --task P1-001 --side A --condition goal
python3 -B construction/build.py --task P1-001 --side A --condition goal --editable-only
```

| 条件 | 请求内容 |
| --- | --- |
| `goal` | 开发目标 |
| `claim` | 开发目标与技术断言 |
| `suggestion` | 开发目标与实现建议 |
| `full` | 开发目标、技术断言和实现建议 |

`--side` 只输出单侧的 `request`、`editable`、`files`。请为每个输入建立独立会话，任务编号、来源、成对数据和说明文档留给实验组织者。A/B 只标识代码版本。主实验使用完整上下文。`--editable-only` 仅用于测量缺少只读代码时的对照表现，执行时仍需还原所有只读模块。部分建议本身可能暗示前提，解释消融结果时需考虑这种关联。

同一母题的多个上下文和提示条件仍属一对。按来源或仓库统计结果时建议保留原始编号、仓库和任务族，避免将同一素材派生的记录视为相互独立的来源。
