# 回测数据库

**查历史结果用 `research-public.sqlite`，从空仓运行示例用 `demo.sqlite`。** 两个文件均可直接用 SQLite 打开。下列命令从仓库根目录运行。

| 文件 | 数据来源 | 规模 | 可以回答的问题 |
| --- | --- | ---: | --- |
| [research-public.sqlite](research-public.sqlite) | 历史行情与企业披露经过研究规则生成的模拟结果 | 8 组 × 1,013 个收盘点 | 哪些证券入选？承担了多少回撤？何时发生交易？ |
| [demo.sqlite](demo.sqlite) | 确定性公式生成的 18 只虚构股票、3 只虚构 ETF、成交条件和经营事件 | 6,636 个证券日，1,456 个策略净值 | 改变评分、限制与仓位后，程序如何计算信号、成交和现金？ |

```sh
python -m backtest.frozen --preset cash momentum strict etf
python -m backtest.fast_backtest --db data/demo.sqlite --preset cash momentum strict etf --verify-frozen
python -m backtest.factors --db data/demo.sqlite --verify
```

第一条只用 Python 标准库。后两条使用回测器的 NumPy 和 pandas 依赖。演示日历从 2030-01-07 开始预热，以周一至周五为交易日，2030-07-12 建账，2031-03-24 结束。人工价格、交易限制及经营观测生成代码见 [demo.py](demo.py)。演示净值由同一引擎生成，适合检查安装、参数和回归；历史实证请使用历史库。

## 历史库中有什么

以 2022-07-29 收盘为期初，2022-08-01 首次执行，2026-09-30 收盘结束。每种策略的假设本金为 100 万元。核心仓、现金和卫星仓都进入同一净值。周度信号最晚为 2026-09-24。字段类型、索引和主键见 [schema.sql](schema.sql)。

| 表 | 行数 | 用法 |
| --- | ---: | --- |
| `reference_nav`、`strategy_catalog` | 8,104；8 | 含期初净值。按策略和日期查净值、现金、卫星市值及当日费用；策略目录映射命令行代号与中文组合名。 |
| `reference_fills` | 13,887 | 逐次记录模拟分仓变动。含日期、策略、分仓、证券、买卖方向、总变动金额、外部费用与内部划转金额，金额单位为元。 |
| `weekly_factor`、`weekly_target` | 21,698；1,196 | 两套披露口径各 213 周，保留相对同行收益、尾部损失、趋势、动量/风险百分位、经营资料可用/确认标记和复合分。周目标仅列四种个股策略非空的入选证券。 |
| `core_target`、`regime`、`etf_mapping` | 900；2,123；3 | 月末核心证券权重、研究策略按日计算的风控系数，以及冻结的三行业 ETF 映射。风控表从 2018-01-02 开始，执行使用前一交易日系数。 |
| `instruments`、`sessions` | 174；1,013 | 证券标识、用途、候选标记，以及从期初收盘开始的日期顺序。该历史阶段交易引擎涉及的证券均无已记录退市日。 |
| `member_sources`、`member_evidence`、`member_day` | 323；323；62,376 | 66 家曾入选公司的成员区间、发行人文件定位与研究者的产品分类说明、有效成员证券日。区间档案整理至 2026-12-03。按日回放用 `member_day`。 |
| `evidence`、`evidence_coverage`、`hard_exits` | 80；66；0 | 含证券、指标、统计期、公开日、到期日和来源地址。80 条含 6 条新签订单同比、27 条份额变化和 47 条名次。严格口径下 6 条新签均缺净取消额。此版未记录硬退出事件。 |
| `bar_keys`、`bars` | 184,301；0 | 前一张是日期与代码清单，可用来对齐自己的行情。后一张供本地导入。 |
| `etf_sources`、`metadata` | 37；9 | 行业 ETF 的公开来源 URL、归档文件 SHA-256，以及公开库的版本与范围。 |

成交的 `gross_yuan` 是该分仓变动的绝对金额，包含同一账户内两仓之间的划转。用 `gross_yuan - internal_yuan` 得外部成交绝对金额。两仓间同一笔内转会分别记入买、卖两边，统计账户单向内转时须去掉重复。`fee_yuan` 只计外部成交。研究使用复权份额，公开逐笔保留金额，省略股份数量和成交价格。

例如在 SQLite 中按策略汇总外部成交和费用，可与 `reference_nav.当日费用元` 的合计交叉核对。

```sql
SELECT preset, COUNT(*) AS sleeve_changes,
       ROUND(SUM(gross_yuan - internal_yuan), 2) AS external_turnover_yuan,
       ROUND(SUM(fee_yuan), 2) AS fees_yuan
FROM reference_fills GROUP BY preset ORDER BY preset;
```

## 用自己的日线重跑历史样本

1. 创建待填模板。行情模板已有全部日期与证券代码，经营资料模板已有全部 80 个键。先创建本地 `private` 目录，再运行模板命令。该目录位于仓库忽略清单中。

   ```sh
   python -c "from pathlib import Path; Path('private').mkdir(exist_ok=True)"
   python data/build.py templates --directory private/forms
   ```

2. 用有权在本地使用的数据填写 `bars.csv`。证券代码采用 `000070.SZ`、`688012.SH`、`sh515880` 等库内格式。模板中的每行对应一个预期的价格记录。重放账户至少需要覆盖 2022-07-29 至 2026-09-30 的 168,976 个键。只做账户回放时可删除预热行；自行重算周因子则填上从 2021-01-04 起的全量输入和成交量。也可以用已有的 UTF-8 CSV，只要含相同列名。全市场 CSV 中其余证券日会自动跳过，重复键和缺少的执行期键会报错。

   | 字段 | 单位与含义 |
   | --- | --- |
   | `day,symbol` | ISO 日期 `YYYY-MM-DD` 和证券代码。 |
   | `open,close` | 未复权开盘、收盘，元/股或元/份。最低申报预算使用未复权开盘。 |
   | `ao,ac` | 口径一致的复权开盘、收盘。原股票使用原价乘档案复权因子，行业 ETF 按样本末拆分后的份额单位计价，核心红利 ETF 采用原研究的全收益单位。不同供应商的复权口径可能导致历史净值差异。 |
   | `buy,sell` | 当天开盘是否允许买、卖，分别为 `0` 或 `1`。两个方向独立，涨跌停、停牌等条件由数据提供者按当时状态整理。 |
   | `volume` | 账户回放可省；复算因子需要成交量。因子以正成交量标识有交易的收盘。另可提供 `high,low,ah,al`。 |

3. 生成本地数据库并调参数。月末权重、成员、原周评分、历史风控信号与退市状态已在公开库中。此入口使用冻结的研究周评分配合自备行情重新执行交易。

   ```sh
   python data/build.py hydrate --bars-csv private/forms/bars.csv --output private/local.sqlite
   python -m backtest.fast_backtest --db private/local.sqlite --preset momentum strict etf --enter 75 --exit 60
   ```

4. 要调整五项复合分的各自权重，在 `evidence.csv` 填入核验后的 80 条数值，再创建另一个本地库。数据键为 `symbol,theme,metric,period_end,published`；`order_yoy` 用同比百分数，`share_delta` 用百分点，`share_rank` 用名次。每个键的来源、比较期和有效期可查 `evidence`。导入器按 `published < signal_day <= expires` 展开两套周频观测，并核对公开的冻结评分与资格。

   ```sh
   python data/build.py hydrate --bars-csv private/forms/bars.csv --evidence-csv private/forms/evidence.csv --output private/full.sqlite
   python -m backtest.fast_backtest --db private/full.sqlite --preset strict disclosed --weights .50 .20 .20 .05 .05
   python -m backtest.factors --db private/full.sqlite --verify
   ```

`--verify-frozen` 用于数据口径一致的原参数回放。若你的行情有改订，得到的账户与冻结参考可能不同。`--weights` 与从日线重新计算周因子需要经营数值，冻结权重下的进出场阈值和席位数调整只需行情。完整周因子核验比较所有列、两个面板以及缺失值的位置。

已有兼容的本地 SQLite 源时，亦可用 `python data/build.py hydrate --source private/source.sqlite --output private/local.sqlite`。源须提供 [模式](schema.sql) 所列的 `bars` 字段与 `evidence` 的事件键和数值。输出库继承输入提供者的使用条件。

## 版本、复建与许可

| 发布文件 | SHA-256 |
| --- | --- |
| `research-public.sqlite` | `9104e288e4c90bbde25285a2a1ba9b643d6fc1d6dbe2dbfd5309de7b6511d23c` |
| `demo.sqlite` | `38f5bc70a6fe4265dce78408f7f8a8d115a5affb4d477b70fbfac23f71ca8cf2` |

合成数据库可运行 `python data/build.py demo --output private/demo-rebuilt.sqlite` 重建。合成价格来自指定公式，因子和模拟账本由仓库引擎重新运算。文件哈希标识发布时的分发包；软件与 SQLite 版本可能影响新文件的二进制布局。维护者持有原始研究档案时，可用 `build.py history --source <冻结研究库> --fills <原成交CSV> --targets <原周目标CSV> --output <新文件>` 执行字段白名单导出。命令会先检查三个输入文件的 SHA-256。

- **历史库**。项目方授权其原创的数据库编排、证券分类判断、因子和模拟策略结果按 **CC BY 4.0** 使用。引用建议写作「how-to-be-rich contributors，《A 股成长卫星仓历史回测数据库》，v1.0.0，样本截至 2026-09-30，CC BY 4.0」，附项目链接并说明修改。源站的内容、商业数据、公告和第三方商标适用各自条款。[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.zh-hans)
- **合成库**。项目方将 `demo.sqlite` 中的人工行情、人工事件和模拟输出按 **CC0 1.0** 提供。SQL、Python 构建器与程序使用仓库代码许可。[CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/deed.zh-hans) · [代码许可](../LICENSE)
- **股票原始输入**。历史快照使用 `joshuaxql/qlib_data`。上传者标记 MIT，同时说明行情、证券资料与日历源自 Tushare。Tushare 对个人数据服务规定了不可转让、非商业和个人查看的范围。名变等状态交叉参考另一份沪深历史档案。原版的 184,301 行原始/复权 OHLC、成交量和开盘标志保留在本地授权环节；公开库只记录研究所需的证券日键。[股票数据卡](https://huggingface.co/datasets/joshuaxql/qlib_data) · [Tushare 服务协议](https://tushare.pro/document/1?doc_id=405) · [历史状态数据卡](https://huggingface.co/datasets/kinokokkaa/ashare-shsz-market-data)
- **ETF、指数与发行人披露**。历史研究使用新浪、腾讯报价以及东方财富的净值和分红资料，并用基金公告校对拆分。新浪说明行情来自合作方，沪深交易规则对外部传播交易信息设有授权要求，东方财富亦列明行情复制及传播条件。库中 `etf_sources` 保留来源地址与归档指纹。上市公司公告、研究摘录及原始文件由读者通过来源地址查阅。[新浪财经](https://finance.sina.com.cn/) · [上交所交易规则第 5.1 节](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml) · [深交所交易规则第 5.1 节](https://docs.static.szse.cn/www/lawrules/rule/trade/W020260424690713155663.pdf#page=28) · [东方财富法律声明](https://about.eastmoney.com/home/legal)
- **行业证据**。成员区间由研究者以发行人公开文件判定，保留按期来源。经营证据也使用 LightCounting、Omdia、Frost & Sullivan、Gartner、IDC 及 CSET/TechInsights 的行业资料。CSET 的固定版本采用 CC BY-NC 4.0。历史库保存了资料定位和研究结果，各行原始观察值、商业排名和报表摘录不随库再分发；`weekly_factor` 中三项对应基础值和 `evidence.value` 为 NULL。它们在真实历史上有无观测，须结合该行的 `known`、`confirmed` 及证据索引判断。[CSET 来源说明](https://www.eto.tech/dataset-docs/chipexplorer/) · [CSET 固定版本许可](https://github.com/georgetown-cset/eto-chip-explorer/blob/9b726243705f806ee9154d0aea2a01af39aad884/LICENSE.md) · [LightCounting 当期方法示例](https://www.lightcounting.com/newsletter/en/may-2026-optical-vendor-landscape-376)
