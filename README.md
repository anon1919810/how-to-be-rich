# how to be rich · A 股策略研究与看盘

一套面向 A 股和 ETF 的本地研究工具。看盘页把成分股日涨跌、行业基准、目标组合表现和模拟账户收益放在同一张表里。回测器使用同一核心仓，研究最多占全账户 15% 的卫星仓能带来多少增益和额外回撤。

## 从这里开始

| 想做什么 | 入口 |
| --- | --- |
| 用 SQLite 或 Python 查真实历史回测结果 | [下载公开研究库](https://github.com/anon1919810/how-to-be-rich/releases/download/v1.0.0/research-public.sqlite) · [数据说明、来源与许可](data/README.md) |
| 调参数并从头运行一次撮合 | [回测器说明](backtest/README.md) · [合成演示库](data/demo.sqlite) |
| 查看股票、红利 ETF 和行业的日涨跌，或接入 Codex | [看盘程序与本地插件](board/README.md) |

克隆后，在仓库根目录运行以下命令，即可从真实历史净值复算各方案的收益和回撤。这个查询只需 Python 标准库。

```sh
git clone https://github.com/anon1919810/how-to-be-rich.git
cd how-to-be-rich
python -m backtest.frozen --preset cash momentum strict etf
```

要改变入场阈值、退出规则或持股上限，请使用回测器。随仓库提供的合成库可检验程序逻辑；使用自己的获授权行情后，可以回放真实证券。数据库按交易日区分归属、信号和成交，经营证据另存统计期与公开日。

单独体验看板可运行 `python board/server.py`。要建立自己的看板，可编辑示例自选清单、交易日历和行情 CSV，再运行以下命令。收盘行情采集与 Codex 插件安装步骤见[看盘说明](board/README.md)。

```sh
python board/collect.py --watchlist board/examples/watchlist.csv --calendar board/examples/calendar.csv --quotes board/examples/quotes.csv --output ../my-board
python board/server.py --project ../my-board
```

## 研究问题与原始结果

从 100 万元模拟本金起步，全部方案沿用相同的股票核心仓、红利低波 ETF 和普跌减半规则。研究覆盖 **2022-08-01 至 2026-09-30**，共 1,012 个成交日，另有一条期初估值。下表是全账户扣除模型费用后的结果。

| 卫星方案 | 期末资产 | 复合年化 | 最大回撤 |
| --- | ---: | ---: | ---: |
| 留现金 | 168.97 万元 | 13.40% | 9.88% |
| 只看价格动量 | 202.77 万元 | 18.46% | 12.64% |
| 动量、订单和份额综合评分（严格口径） | 174.50 万元 | 14.27% | 9.88% |
| 三行业 ETF 各配固定预算 | 197.20 万元 | 17.67% | 13.52% |

纯动量方案每周观察光模块、半导体设备和算力芯片。比较个股相对当时同行的 63 日及 126 日收益，跳过最近 5 个交易日。正常行情下最多持有 5 只，单只上限为账户净值的 3%，每个细分行业最多两席。订单和市场份额仅在研究对照组中影响评分。严格口径资料有限，读者可查看各组实际仓位来判断这一差异如何影响表现。

真实历史库收录模拟策略的研究结果。原始第三方行情的再分发授权未获确认，公开下载使用经过字段筛选的数据库。历史回放默认采用连续权重，最低申报预算敏感性测试另有选项。行业和关注的龙头经过事后选择，这一轮历史收益不能代表未来表现。

## 许可

项目代码使用 [MIT License](LICENSE)。数据库的许可、引用方法和第三方数据边界见[数据说明](data/README.md)。
