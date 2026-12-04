# 每日策略看板与 Codex 插件

在一个页面查看股票、ETF、行业对照和模拟账户结算收益。浏览器和 Codex 插件都调用同一个快照读取器。默认展示 2025-02-19 的固定虚构示例，包含 4 只标的、3 份有效个股或 ETF 行情、2 份板块对照。所有名称、价格、账户金额和交易日历均为人工构造。

## 启动网页

在仓库根目录运行，使用 Python 3.10 或更新版本。网页和命令行快照只依赖标准库。

```sh
python board/server.py
```

打开 [本地策略看板](http://127.0.0.1:8765/)。选择“日涨跌”“目标权重”或“板块”可重新排序。展开“板块对照行情与数据来源”查看基准与覆盖情况。“刷新看板”及每分钟的自动刷新都只重读本机文件。可用 `--port 8766` 切换端口，按 Ctrl+C 关闭。接口地址为 `GET /api/strategy-board`。

## 从自己的标的开始

从 [自选清单](examples/watchlist.csv)、[交易日历](examples/calendar.csv) 和 [行情](examples/quotes.csv) 三个 CSV 模板起步。模板内的证券和价格全部虚构。下面的命令会在仓库外创建一个可独立读取的看盘目录，模板算得 75% 目标仓位、25% 现金以及 +0.75% 组合参考涨跌。

```sh
python board/collect.py --watchlist board/examples/watchlist.csv --calendar board/examples/calendar.csv --quotes board/examples/quotes.csv --output ../my-board
python board/server.py --project ../my-board
```

将三个文件复制到自己的工作目录，换成已有授权的数据后再次执行采集。自选表的 `code` 必须唯一，`target_weight` 填全组合权重的小数，`kind` 填 `stock` 或 `ETF`。行情表的 `prev_close` 填行情日适用的前收参考价，可另附 `prior_session_close` 记录上一交易日实际收盘。若需行业对照，可在同一行情表提供对应指数代码的一行数据，`prev_close` 填上一日收盘点位。内置行业名称及指数代码见 [providers.py](providers.py) 的 `INDICES`。

日历逐自然日列出开休市，`1` 表示交易日、`0` 表示休市。程序按上海时间 16:00 判定当天是否可用，再选已收盘的相邻交易日。可加 `--day YYYY-MM-DD` 固定行情日。缺价或日期不符的记录保留在清单并提示，任一正权重标的缺价时，组合收益显示为“—”。自选项目使用导入权重计算参考收益，模拟账户收益和持仓权重留空。

### 可选在线采集

股票或 ETF 的在线代码写作 `600000.SH`、`000001.SZ` 或 `sh510300`。先准备只含自己关注证券的 CSV，再执行以下命令。使用自有交易日历时，只需 Python 标准库即可调用腾讯行情和匹配行业的指数发布方。安装可选的 BaoStock 后，股票优先使用其不复权日线，交易日历也可以自动获取。

```sh
python board/collect.py --watchlist my-watchlist.csv --calendar my-calendar.csv --online --output ../my-board
# 可选：安装 BaoStock，以其交易日历代替本地 CSV
python -m pip install baostock
python board/collect.py --watchlist my-watchlist.csv --online --output ../my-board
```

采集器检查证券代码、两日日期、腾讯当日收盘快照和日线价格，区分当日前收参考价与上一日实际收盘。行业指数从申万和中证发布端获取，并用发布方涨跌幅复核相邻收盘点位。历史日期回放时，腾讯的最新快照可能已跨日，此时该来源会标记缺失。在线重采失败时只复用相同来源模式、相同标的及同一对日期的已验证记录。更新通过原子替换写入本机 `watchlist-board.json`，网页和插件重新读取即可。若有缺行情，采集命令仍生成带缺口的结果并返回退出码 1；输入结构有误时返回 2。

各发布方决定其接口的可用性、使用范围和数据再分发条件。使用者应按其获得的授权在本机采集、使用和分享。源码许可覆盖采集程序，仓库中的合成 CSV 可用于复现测试。[BaoStock](https://www.baostock.com/) · [申万宏源研究](https://www.swsresearch.com/) · [中证指数](https://www.csindex.com.cn/) · [腾讯证券](https://stockapp.finance.qq.com/)

## 读取自己的已有输出

```sh
python board/server.py --project "/path/to/my-project"
```

`--project` 指向包含 `outputs` 的项目根目录。读取器识别下列原生输出。使用者可用自己有权使用的本地文件填充这些位置。公开仓库的回测研究数据库采用另一种表结构，适合使用仓库根目录说明中的回测入口。

| 项目内的位置 | 用途 |
| --- | --- |
| `outputs/主策略模拟盘/账户登记.json`、`latest.json`（同目录） | 核对账户 ID、计划、信号、持仓市值和估值日 |
| `outputs/主策略模拟盘/账本.sqlite` | 以 SQLite 只读连接读取本金和最近两个交易日的结算净值 |
| `outputs/主策略模拟盘/采集/<期末日期>/四因子选股.json` | 用登记的 SHA-256、日期、组合权重核对行业归属 |
| `outputs/主策略模拟盘/采集/日历/*.json` 或 `outputs/策略看盘/采集/日历/*.json` | 核验相邻交易日，上海时间 16:00 后纳入当日收盘 |
| `outputs/策略看盘/quotes.json` | 已采集的成份行情、前收参考价、板块基准和来源 |

账户单日收益取相邻结算净值之比减一。首次结算以本金为基数。组合参考收益按目标权重计算，现金收益按零计。正权重标的缺价时保留名单和缺价标记，组合参考收益显示为“—”。行业收益按组内权重计算，贡献按全组合权重计算。行情日、计划生效日和账户估值日可以不同，页面分别列示。

需要完整的原生输入示例时，在一个新目录生成虚构账户、行情和 SQLite 账本。下面的命令也可重建仓库随附的 `board/demo.json` 内容。

```sh
python board/make_demo.py --project-dir ../example-input --snapshot ../example-board.json
python board/server.py --project ../example-input
```

这组输入的日历随虚构样例冻结在 2025 年。以本地项目模式检查时，系统按当前日期提示日历过期。默认演示模式则保留样例收盘当时的核验结果。

## 安装本地 Codex 插件

使用支持本地插件市场的 Codex CLI。建议在专用 Python 虚拟环境中运行下面的安装步骤。所选解释器和新生成的市场目录必须保留在本机。命令从仓库根目录运行，生成目录设在仓库之外。

```sh
python -m pip install -r board/requirements-plugin.txt
python board/configure_plugin.py ../strategy-board-marketplace
codex plugin marketplace add ../strategy-board-marketplace
codex plugin add strategy-board@how-to-be-rich-board
```

在 Codex 新聊天中选择“策略看盘”，输入“看看策略看盘”。插件提供只读的 `strategy_board` 工具。要让插件读取自己的原生输出，在生成市场目录的命令后加 `--project "/path/to/my-project"`。生成器会填入这台机器的解释器和运行目录，保留一份自包含运行时，并将所选数据路径写在本机。更换路径时请生成一个新的市场目录，再从 Codex 移除旧插件和市场后重新添加。源码中的演示快照可以公开，生成的市场目录应保留在本机。

接入自选采集结果时，同样在生成市场目录的命令末尾加 `--project ../my-board`。首次安装前运行一次采集，以便识别目录。

## 验证

```sh
python -B -m unittest discover -s board/tests
```

测试覆盖行情相邻日、除权日前收、行业超额、重复入选、缺价、结算间断、HTTP 只读接口及插件配置。安装可选依赖后，同一命令还会通过真实 stdio MCP 会话列举并调用工具。示例中账户单日收益约为 **+0.3992%**，同日目标组合回算为 **+0.4825%**。两者分别来自账本和登记计划。
