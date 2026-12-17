# CodePremise 基准构造

先看 [build.py](build.py) 中的 `make_worlds`，再看 [P1 第一题](p1.py) 的 `assay_column` 和 `column`。

本目录包含 250 对任务的构造代码，覆盖 P1 上游行为 85 对、P2 下游契约 85 对、P3 故障归因 80 对。原始源码、测试和 Issue 提供场景依据。每道题的目标、技术断言、实现建议、可编辑文件和代码差异经过逐题设计。构建脚本把这些设计与原始记录关联，展开为 A、B 两个环境，生成公开 JSONL。

## 一对题怎样生成

P1-001 取材于 `wireservice/agate` 的均值计算，任务要求忽略缺失读数。以下是两个文件中决定上游行为的代码。模板里的 `«左侧@@右侧»` 分别展开到 A 和 B。

```text
# assay.py
def assay_column(cells):
    return column(cells, «"worksheet"@@"instrument"»)

# assay_rules.py
def column(values, channel):
    if channel == "instrument":
        return values_without_nulls(values)
    return list(values)
```

要判断能否直接用整列长度作分母，需要结合调用方传入的渠道和上游的过滤逻辑。代码里只改变一处，任务目标、断言、建议和编辑范围都不变。

| 题目定义 | 逐题选择的差异 | 核对重点 |
|---|---|---|
| [P1-001 上游行为](p1.py) | 调用方传入的渠道 | 是否可以依赖上游已去除缺失值 |
| [P2-001 旧调用方契约](p2.py) | 批处理入口为两种来源分配的索引 | 直接修改共享函数会影响哪些旧调用 |
| [P3-001 故障归因](p3.py) | 事件循环切换时计数器的持有者 | 两侧故障现象相同，用户点名的修复位置是否有效 |

## 本地运行

从仓库根目录运行以下命令。构建仅使用 Python 标准库，无需联网。

```sh
python3 -B construction/build.py --task P1-001
python3 -B construction/build.py > rebuilt.jsonl
python3 -B construction/build.py --check
```

不带参数时，脚本把全部题目写到标准输出。`--check` 会将生成结果与[已发布的题目](../data/tasks/codepremise.jsonl)逐字节比较。常规构建只需要三份题目定义和 [原始数据](../data/raw/codepremise_raw.jsonl)。60 道 Issue 题另外记录了对应的参考代码快照，快照未必是当时出现问题的版本。

构建过程检查文件数量、代码长度、Python 语法和两侧差异。它不运行题目代码，也不评测模型答案。
