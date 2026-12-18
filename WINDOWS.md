# CodePremise 在 Windows 上的使用指南

想先看一道题怎样生成、如何发给模型，可以直接运行 [Windows-Quickstart.cmd](Windows-Quickstart.cmd)。它用公开数据重建 250 对题，显示 P1-001 的单侧输入，并用模拟回答测试断点续跑。整个过程无需 API Key、私有评测包或 Docker。

## 从这里开始

安装 [Python 3.12](https://www.python.org/downloads/windows/)，下载并解压完整仓库。双击根目录的 `Windows-Quickstart.cmd`，或在该目录打开 PowerShell 执行下列命令。建议在本地磁盘上运行，避免两个进程同时写入同一份采集记录。

```powershell
.\Windows-Quickstart.cmd
```

如果没有 `py` 启动器，以下命令中的 `py -3` 可以换成 `python`。命令使用 UTF-8，支持含中文和空格的路径。程序使用 Python 标准库。公开题库按原始字节校验，Git 按 [.gitattributes](.gitattributes) 保持 JSONL 使用 LF 换行。

| 想了解的问题 | 代码入口 |
| --- | --- |
| 如何把原始素材改成一对任务 | [构造说明](construction/README.md) 和 [build.py](construction/build.py) |
| 模型每次能看到什么 | [公开输入](codepremise/public_tasks.py) 和 [提示条件](codepremise/protocol.py) |
| 哪些模型参与哪些实验 | [模型清单](configs/openlux.json) 和 [抽样与裁判分配](codepremise/matrix.py) |
| 请求怎么去重、续跑和移交 | [命令入口](codepremise/experiment.py) 和 [队列与日志](codepremise/session.py) |
| 如何判分与复测 | [判分](codepremise/grading.py)、[统一执行接口](codepremise/isolation.py) 和 [容器执行器](codepremise/docker_runner.py) |
| 如何计算指标与生成报告 | [指标](codepremise/metrics.py) 和 [报告](codepremise/results.py) |

## 在 PowerShell 里离线预览

下面的两条命令分别展示同一题的两侧。模型在一次请求中只看其中一侧。

```powershell
py -3 -X utf8 -B construction/build.py --task P1-001 --side A --condition full
py -3 -X utf8 -B construction/build.py --task P1-001 --side B --condition full
```

用一对题和一个模型试跑队列，默认五个编程条件共十个输入。每个目录只执行一次 `prepare`，已有目录直接使用 `run` 或 `status`。

```powershell
py -3 -X utf8 -B -m codepremise.experiment prepare runs/example --openlux --suite release --pairs P1-001 --models deepseek
py -3 -X utf8 -B -m codepremise.experiment run runs/example
py -3 -X utf8 -B -m codepremise.experiment status runs/example
```

完整方案包含 14 个模型、41,720 个观测单元和 41,000 条独立请求。下面只生成和预览队列，磁盘用量高于单题示例。可以在准备正式实验之前先跑公开测试。

```powershell
py -3 -X utf8 -B -m unittest discover -s tests -v
py -3 -X utf8 -B -m codepremise.experiment prepare runs/main --openlux --suite release --seed 42 --diagnostics --source-labels --position-swap --rotating-judges
py -3 -X utf8 -B -m codepremise.experiment run runs/main
```

实际采集的凭据、付费开关和次数限制见[实验说明](EXPERIMENTS.md)。以上步骤均不会发送模型请求。请勿将密钥、实验日志、人工记录或评测包提交到 Git。

## 两种评分方式

### 交给已有的 Mac 评分

如果只负责采集，使用上面的公开模式即可，准备队列时省略 `--root`。等采集进程退出，再把同一次运行的 `run.json`、`manifest.jsonl`、`requests.jsonl` 和 `responses.jsonl` 私下交给评分者。只预览队列时还没有回答日志。两端使用相同的代码提交、配置和题库，核对 `status` 统计。Mac 评分者使用[本地评测命令](EXPERIMENTS.md#local-evaluation)挂载私有包。不要同时在两台机器上续跑同一份记录。

### 在 Windows 上用 Docker Desktop 评分

执行模型提交的 Python 代码需要隔离环境。安装 [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/)，切换到 **Linux 容器**。执行器使用本机默认 Docker 命名管道。Linux 主机也可使用同一执行器，需本机 `/var/run/docker.sock`。引擎须支持 cgroup v2、默认 seccomp 策略及内存和进程限制。

先拉取官方 Python 镜像，再用仓库内的合成样例检查评分环境。拉取镜像需要网络，测试不使用实际题目的隐藏答案或模型 API。

```powershell
docker pull python:3.12-slim-bookworm
$env:CODEPREMISE_TEST_DOCKER = "1"
py -3 -X utf8 -B -m unittest tests.test_docker_scoring -v
Remove-Item Env:CODEPREMISE_TEST_DOCKER
```

正式判分还需要负责人提供的私有评测包。将 `$packs` 改为直接包含各题子目录的 `pairs` 路径。对已经收齐回答的公开队列执行以下命令。

```powershell
$packs = "D:\CodePremise-private\pairs"
py -3 -X utf8 -B -m codepremise.experiment score runs/main --root "$packs" --sandbox docker
py -3 -X utf8 -B -m codepremise.experiment judge runs/main --root "$packs"
```

`score` 每次都要指定 `--sandbox docker`。程序在执行前核对请求与评测包，生成 `report.md` 和 `metrics.json`。`judge` 在这里仅预览双裁判队列。评分时固定使用启动时解析到的本地镜像 ID，并将它写入指标和评分缓存标识。跨模型比较应统一评分环境，勿混合不同镜像或平台的缓存。

每次测试启动一个独立的非特权 Linux 容器，工作区使用内存文件系统。只通过标准输入传入本次测试所需的文件与判据，不挂载仓库、凭据或 Docker 套接字。容器禁用外部网络，保留回环接口。镜像自带的文件对容器可见。引擎、镜像或隔离检查失败时停止评分。不要改为在宿主机直接执行提交。测试和提交共享解释器，处理恶意提交仍需专门的隔离环境。

## 常见问题

- 题库摘要不匹配时，先检查是否为全新检出，是否有编辑器把 JSONL 改成 CRLF。保留原始校验规则。
- 出现 `Another process is using this run` 时，等另一进程退出再试。锁随文件句柄关闭释放。
- 无法启动 Docker 时，确认 Docker Desktop 已启动，`docker info` 显示 Linux 和 cgroup v2，且本地已有上述镜像。只有容器评分需要 Docker。
- 公开测试验证实验程序，私有评测包验证模型补丁。下载公开仓库即可看代码、重建题库、模拟采集和做容器自检。
