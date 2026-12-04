# 成长卫星仓回测

从仓库根目录运行命令。公开历史账本、合成演示和使用自备行情的历史模拟分别回答三个问题。

| 问题 | 命令 |
| --- | --- |
| 原研究八种组合的收益、回撤、费用各是多少？ | `python -m backtest.frozen --json` |
| 在合成数据上，开仓门槛调到 75 分后会怎样？ | `python -m backtest.fast_backtest --db data/demo.sqlite --preset momentum strict --enter 75` |
| 取得同一历史版本的完整执行输入后，能否逐日复现？ | `python -m backtest.fast_backtest --db local/research.sqlite --preset cash momentum strict etf confirmed-momentum disclosed matched-momentum matched-strict --verify-frozen` |

第一条命令只需要 Python 标准库。模拟和因子计算需要 Python 3.10+、NumPy 和 pandas，可在虚拟环境中运行 `python -m pip install -r backtest/requirements.txt`。已在 Python 3.14、NumPy 2.5.4、pandas 3.1.1 环境核验原历史快照。SQLite 均以只读模式打开。[数据与导入说明](../data/README.md)

## 历史账本

`backtest.frozen` 从公开库的 `reference_nav` 逐日计算收益和回撤。100 万元初始资金从 2022-07-29 收盘记账，至 2026-09-30 共计 1,012 个执行交易日。组合年化按实际日历天数除以 365.25 折算，最大回撤显示为正数，平均卫星仓位排除初始日。成交计数取自 `strategy_catalog`。缺少该表的旧版完整库会输出 `fills: null`。公开库不含原始行情，不能用于修改交易规则后重跑历史。

## 交易模拟

八个预设共用同一核心仓。名称 `cash` 表示卫星预算留现金，核心仓照常交易。`momentum` 仅按动量排名。`strict` 加入经营证据与尾部风险。`confirmed-momentum` 要求与严格组合相同的证据准入后只按动量排序。`disclosed` 放宽新签订单口径。`etf` 为三个行业 ETF 各分配 5% 预算。`matched-momentum` 和 `matched-strict` 按对应个股组合实际成交后的开盘行业暴露，构建 ETF 对照。

默认每周按收盘信号选股，次一交易日开盘执行。满足趋势且得分至少 70 才能新买，连续两周失去趋势或得分低于 55 退出。全仓至多五只股票，同一行业至多两只，每只卫星预算 3%，同股核心加卫星上限 6%，普跌减半时按比例缩减。核心与卫星共用现金，先处理内部转仓，外部买卖费用分别按成交额的 0.08% 和 0.13% 收取。无法成交的目标可顺延。默认采用复权单位连续份额。`--min-entry-lot` 会对新建卫星股票仓位额外检查一笔最低申报所需金额，后续交易仍使用连续份额。

```sh
python -m backtest.fast_backtest --help
python -m backtest.fast_backtest --preset momentum strict --max-names 3 --per-theme 1 --exit 60 --exit-weeks 3 --export run-01
python -m backtest.fast_backtest --db local/research.sqlite --preset momentum --min-entry-lot --through 2024-06-30 --json
```

`--through` 接受数据窗口内的自然日，回放截至该日的最后一个收盘。`--export` 要求新目录，写出运行参数、逐日净值及逐笔成交。命令行和 JSON 都标明数据种类。`--verify-frozen` 要求原始规则，对比所选组合和区间每日的净值、现金、卫星市值、费用，容差人民币 0.0001 元。

## 因子重建

```sh
python -m backtest.factors --db data/demo.sqlite --verify
python -m backtest.factors --db local/research.sqlite --verify --export reconstructed.csv
```

重建需要候选股的日复权收盘价、成交量、逐日有效行业成员、退市日期、含披露日期与有效期的原始经营指标，以及至少 126 个交易日的预热行情。动量取 63、126 日两段同行业超额收益的横截面百分位均值，窗口均跳过最近五个交易日。同行均值排除个股自身且要求至少四个有效同业；按窗口起点确定群组。尾部风险按最近 126 个交易日收益中最差 5% 的均值排名，至少需要 100 项观测。复合分默认权重依次为动量 40%、订单同比 30%、份额变化 20%、份额排名 5%、尾部风险 5%。严格面板仅使用符合严格口径的订单。两个面板均要求披露日期严格早于信号日；缺失的经营指标按中性分处理，经营证据准入另行判定。

常规模拟直接使用库内已冻结的周因子。`backtest.factors --verify` 从每日原料独立重算两套面板，对照全部周、股票、有效资格和数值。仅导入执行行情且保留公开周因子的库可以回放默认预设；重新计算因子或自定义复合权重还需要完整披露观察值。模拟核心仓以库内提供的月末目标及每日风险系数为输入。

## 验证

运行 `python -m unittest backtest.test_release -v` 检查真实归档数值、合成交易账本、因子重建和截止日一致性。原历史快照另以原始成交和每日 CSV 比对，八种组合共 13,887 笔成交、8,104 行日账本均一致。原始快照的两套股票周因子共 21,698 行，重建容差为绝对误差 1e-10 或相对误差 1e-12。
