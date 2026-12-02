# Nightdesk（夜班）

[![CI](https://github.com/Defiabell/nightdesk/actions/workflows/ci.yml/badge.svg)](https://github.com/Defiabell/nightdesk/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

[English](README.md) | 简体中文

走之前把要查的、要起草的事丢进队列，回来读一分钟能看完的答案。

每个任务由四个无头 [Claude Code](https://docs.claude.com/en/docs/claude-code) agent 依次处理。闸门判断这活能不能接，探子上网查资料，执笔写文档，判官对照验收清单打分。不到 90 分的稿子带着判官的意见打回重写。本地有一个控制台，能实时看到流水线在干什么。

![控制台：任务依次经过闸门、探子、执笔、判官](docs/console.png)

## 产出是什么

每个任务最后是一份固定结构的 Markdown：一到三句话的答案，最多五条要点，下一步，没确认的事，最后是放依据的附录。附录之前的部分上限 350 字，超了的话「简短好读」这一项直接记零分，判官觉得写得再好也没用。

![阅读页里的一份交付物](docs/reading.png)

队列跑空以后会出一份晨报，列出每个任务和它的答案，多数时候不用点开文件。

## 它不做什么

- **只读。** 所有 agent 都不能写文件、不能跑命令、不能用 MCP。要发消息、合并、部署、删除、花钱的任务会被闸门拦下。
- **分数不等于正确。** 判官是一个对照清单审稿的模型。它会打开出处核对，能抓出不少问题，也会看走眼。
- **调研任务不便宜。** 下面有实测数字。

## 夜里出了状况怎么办

- **额度用完。** Claude Code 报用量上限时，整条线停下来等额度恢复，然后接着做。任务不会被判失败，控制台会显示几点再试。
- **重启。** 每做完一步都会存档。重启之后从上次做完的那一步接着做，不用从头来。
- **失败。** 失败的任务保留存档，控制台上有按钮从断点重跑。
- **花费失控。** `--task-budget` 设单个任务的上限，到了就不再改稿，交出最好的一版。`--budget` 设一次运行的总上限，到了整条线暂停。
- **白改一轮。** 改完只多了不到 3 分，就直接交最好的一版，不再花钱跑下一轮。

## 快速开始

需要 Python 3.10 以上、macOS 或 Linux，以及已安装并登录的 `claude` 命令行。

```bash
pipx install git+https://github.com/Defiabell/nightdesk
cd ~/some/project          # 本地任务可以读这个目录下的文件
nightdesk serve
```

打开 http://127.0.0.1:8791 ，在输入框里写任务。也可以在另一个终端里加：

```bash
nightdesk add "调研 OAuth 2.1 相比 2.0 去掉了哪些授权方式"
```

交付物在 `nightdesk-out/<日期>/`，事件日志在 `.nightdesk/`。目录是 git 仓库的话，把这两个加进 `.gitignore`。

服务跑起来之后，http://127.0.0.1:8791/?mock 会播放页面内置的示例事件。它不调用模型，也不碰真实任务。

控制台有六套皮肤：三套霓虹风格（霓虹、落日、终端），三套安静一些（午夜、暖灯、白昼）。在时钟旁边的按钮里选，阅读页会跟着换。

![六套皮肤](docs/skins.png)

不安装也能跑，没有任何依赖：

```bash
git clone https://github.com/Defiabell/nightdesk && cd nightdesk
python3 -m nightdesk serve --workspace ~/some/project
```

## 工作方式

```mermaid
flowchart LR
    Q[排队] --> G[闸门]
    G -- 不接 --> X[被拦下]
    G --> S[探子]
    S --> W[执笔]
    W --> J[判官]
    J -- "不到 90 分：带意见打回" --> W
    J -- "缺资料" --> S
    J -- "90 分以上" --> D[可直接用]
    J -- "轮数用完" --> R[要你过目]
```

1. **闸门**读任务，回答三件事：这活是不是只靠读资料和写文档就能做完，它属于上网调研、读本地文件起草还是两者都要，以及用哪两到四条标准判断做没做完。
2. **探子**上网搜索和阅读，交回带网址和日期的笔记。只需要本地文件的任务跳过这一步。
3. **执笔**根据笔记写交付物；本地任务则自己去读工作区里的文件。
4. **判官**按 100 分打分：验收清单 50 分，出处打开后是否属实 30 分，简短好读 20 分。同时列出问题和还缺的资料。
5. 没到出稿线时，缺的资料交回探子补查，意见交回执笔修改。三轮之后仍不到线，或者分数不再上涨，就把得分最高的一版照常交出来，标成「要你过目」，文末附上没解决的意见。

控制台显示的所有内容都从一份只追加的事件日志重建，重启服务不会丢已经完成的东西。

## 安全模型

设计原则只有一条：**没有任何一个 agent 同时拿到私有文件和对外通道。**

| 角色 | 工具 | 运行目录 |
|---|---|---|
| 闸门 | 无 | 空的临时目录 |
| 探子 | `WebSearch`、`WebFetch` | 空的临时目录 |
| 执笔（调研任务） | 无 | 空的临时目录 |
| 执笔（本地任务） | `Read`、`Grep`、`Glob` | 你的工作区 |
| 判官（调研任务） | `WebSearch`、`WebFetch` | 空的临时目录 |
| 判官（本地任务） | `Read`、`Grep`、`Glob` | 你的工作区 |

启动 agent 时用 `--tools` 限定为上表的工具，`--strict-mcp-config` 且不挂任何 MCP 服务，权限模式用默认值，表外的一律被拒。agent 不加载用户级和项目级配置，工作区自己 `.claude/` 目录里的 hook 和配置不会被执行。

Claude Code 的读文件工具并不限于 agent 的启动目录。所以本地任务的 agent 前面挂了一个 hook：[`nightdesk/pathguard.py`](nightdesk/pathguard.py)。`Read`、`Grep`、`Glob` 的路径只要解析到工作区之外就拒绝，符号链接也会跟过去检查。

测试会拿每一次调用的实际命令行来核对这张表、配置参数和这个 hook。

控制台只监听 `127.0.0.1`。`Host` 或 `Origin` 不是本机的请求会被拒绝，写操作必须是 `Content-Type: application/json`，交付物以纯文本返回，阅读页在严格的内容安全策略下渲染并只保留白名单里的 HTML 标签。

把它指向某个目录之前要知道两件事：

- 交付物、事件日志和任务存档默认写在工作区里面，所以后来的本地任务读得到之前的交付物和调研笔记，包括根据网页写出来的那些。想把它们隔开，用 `--out` 和 `--data` 指到工作区外面。
- 既要上网又要读本地文件的任务，会把来自网页的笔记交给一个能读你文件的 agent。这个 agent 没有联网能力，但它写出来的文档是给你读的。这类文档里的链接，点之前多看一眼。

详见 [SECURITY.md](SECURITY.md)。

## 实测的花费和质量

下面是最早跑的七个真实任务，模型是 Claude Sonnet。花费取自 Claude Code 命令行报告的数字，相当于按 API 标价折算。

| 任务 | 结果 | 耗时 | 单个花费 |
|---|---|---|---|
| 1 个要推送代码的 | 被闸门拦下 | 不到 10 秒 | $0.01 |
| 1 个读本地文件起草的 | 92 分，可直接用 | 2 分钟 | $0.82 |
| 5 个上网调研的 | 78 到 87 分，要你过目 | 7 到 14 分钟 | $1.05 到 $2.60 |

五个调研任务没有一个在三轮内到 90 分。最常见的卡点是判官打开出处后发现原文和稿子说的对不上，或者某个数字只在搜索摘要里见过。这说明判官确实在核对，也说明调研任务很难进「可直接用」这一档。想让更多稿子进这一档，用 `--pass` 调低分数线。

## 参数

```
nightdesk serve [--workspace DIR] [--out DIR] [--data DIR] [--port 8791]
                [--workers 3] [--pass 90] [--rounds 3] [--task-budget USD] [--budget USD]
                [--model sonnet] [--model-guard M] [--model-scout M] [--model-writer M] [--model-judge M]
                [--fallback-model M] [--claude-bin claude]
nightdesk add [--workspace DIR] [--data DIR] TEXT
```

| 参数 | 默认值 | 含义 |
|---|---|---|
| `--workspace` | 当前目录 | 本地任务可以读的范围 |
| `--out` | `<workspace>/nightdesk-out` | 交付物和晨报写到哪里 |
| `--data` | `<workspace>/.nightdesk` | 事件日志、收件箱文件、任务存档 |
| `--workers` | 3 | 同时处理几个任务 |
| `--pass` | 90 | 出稿分数线 |
| `--rounds` | 3 | 判官最多评几轮 |
| `--task-budget` | 不限 | 单个任务最多花多少美元，到了就交最好的一版 |
| `--budget` | 不限 | 一次运行最多花多少美元，到了整条线暂停 |
| `--model` | `sonnet` | 各角色用的模型，原样传给 `claude --model` |
| `--model-guard`、`-scout`、`-writer`、`-judge` | 同 `--model` | 给某个角色单独换模型，比如闸门用小模型 |
| `--fallback-model` | 无 | 原样传给 `claude --fallback-model`，主模型过载时用 |

花费取自命令行报告的数字，相当于按 API 标价折算。用订阅时，预算只是一个相对的刹车，不是账单。

## 开发

没有依赖，只用 Python 标准库。

```bash
python3 -m unittest discover -s tests -t .
```

测试用 `tests/fake_claude.py` 顶替真实命令行把整条流水线跑一遍，它说同样的 stream-json 协议，所以不需要账号，也不花钱。见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可证

[MIT](LICENSE)。内置了同为 MIT 许可的 [marked](https://github.com/markedjs/marked)，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
