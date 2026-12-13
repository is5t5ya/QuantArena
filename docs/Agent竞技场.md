# Agent 竞技场

[返回项目](../README.md) · [本机竞技场](http://127.0.0.1:8787/?view=arena) · [交易规则与账本](运行与模型.md)

想知道多一次质询有没有用，可以在相同的股票池、资金、交易时钟和费用下比较独立投票与多空博弈。两组都保留初始意见，博弈组多做一轮反证。历史回放评估的是可复算的规则。可选的大模型评论单独保存，不能用这些历史曲线证明语言模型提高了收益。

## 如何查看

启动 `python -B main.py`，选择页首的“Agent 竞技场”。首次需要一份完整的日终档案。没有档案时会显示等待提示。主账户的持仓和委托仍在“行情工作台”。

- 在策略对照图里移动光标，或用方向键逐日核对净值。点图例可以突出其中一组。整段回放从相同本金开始，表格按期末收益率排序。
- 在“标的评议”切换股票。先查看独立判断，再打开“交叉质疑”，可核对哪些支持票被撤回以及原因。右侧的目标是持股数，成交取决于下一时段的模拟撮合。
- 下方账户只跟踪实验启用后的实际运行时段。查看旧档案时显示登记计划时的快照。没有当时的前瞻记录就只显示历史模拟，不用后来的成交补写。

## 参考框架及取舍

以下是 2026 年 12 月核对的版本。项目采用独立的 Python 标准库实现，不引入上游框架的运行依赖、模型权重或交易接口。

| 参考资料 | 仓库中可复查的位置 | 在本项目中的取舍 |
|---|---|---|
| [TradingAgents 论文第 6 页，多空研究员讨论](https://arxiv.org/pdf/2412.20138#page=6) | [v0.7.1 讨论与风险节点](https://github.com/TauricResearch/TradingAgents/blob/v0.7.1/tradingagents/graph/setup.py) · [Apache-2.0](https://github.com/TauricResearch/TradingAgents/blob/v0.7.1/LICENSE) | 先独立取证再交叉质询。这里限制为一轮，用可检查的数值条件决定是否撤票。另设可选的两方独立语言模型与裁判。 |
| [AI Hedge Fund](https://github.com/virattt/ai-hedge-fund) | [限制仓位](https://github.com/virattt/ai-hedge-fund/blob/4b9a91e472baa05fe7c6fed0804fee8370b2fdb0/hedge_fund/risk/limits.py) · [成交前校验](https://github.com/virattt/ai-hedge-fund/blob/4b9a91e472baa05fe7c6fed0804fee8370b2fdb0/hedge_fund/portfolio/validation.py) · [MIT](https://github.com/virattt/ai-hedge-fund/blob/4b9a91e472baa05fe7c6fed0804fee8370b2fdb0/LICENSE) | 把意见、目标仓位与成交约束分开。保留原模拟账本的整手、可卖股数和现金检查。 |
| [Microsoft Qlib 论文](https://arxiv.org/abs/2009.11189) | [滚动切分](https://github.com/microsoft/qlib/blob/8a165037314818e6d6b93dc165841e5582063a74/qlib/contrib/rolling/base.py#L153-L182) · [风险评价](https://github.com/microsoft/qlib/blob/8a165037314818e6d6b93dc165841e5582063a74/qlib/contrib/evaluate.py#L24-L84) · [MIT](https://github.com/microsoft/qlib/blob/8a165037314818e6d6b93dc165841e5582063a74/LICENSE) | 每个交易日截断可见行情，完整标签仅使用已经出现的两次开盘。以扣费后账户总资产计算收益和回撤。 |
| [AI-Trader 论文第 8 页，最大回撤](https://arxiv.org/pdf/2512.10971#page=8) | [评测实现](https://github.com/HKUDS/AI-Trader/blob/c8b24a00b106279ec17f434421b8978e0b5e341d/tools/calculate_metrics.py#L178-L225) · [对应版本 MIT](https://github.com/HKUDS/AI-Trader/blob/c8b24a00b106279ec17f434421b8978e0b5e341d/LICENSE) | 分账、同一行情时钟、记录首个可用交易机会。历史模拟与启动后的前瞻记录分区显示，不沿用美股小时年化。 |
| [FinMem 论文第 6–9 页，分层记忆](https://arxiv.org/pdf/2311.13743#page=6) | [检索打分](https://github.com/pipiku915/FinMem-LLM-StockTrading/blob/be814aa47970de9bf2fdd6a1d5a60ae5cf361b46/puppy/memory_functions/compound_score.py) · [MIT](https://github.com/pipiku915/FinMem-LLM-StockTrading/blob/be814aa47970de9bf2fdd6a1d5a60ae5cf361b46/LICENSE) | 只按日期分开保存当时意见和后续结果。没有引入向量库、相似事件检索或自动反思调参。 |

[一项交易辩论研究的局限说明，原文第 9 页，5.1 节](https://arxiv.org/pdf/2609.29701#page=9)提到预训练信息泄漏和未模拟交易成本。这里限制模型输入并把生成日期与行情日期分开，同时保留独立投票作为对照。即使评论写得更好，也需要用后续独立数据验证效果。

## 可复算的对照

| 组别 | 决策规则 |
|---|---|
| 岭回归 | 调用原 `ridge-cn-01`，保持原来的样本、特征、10 bp 门槛及目标仓位。 |
| 独立投票 | 各席先独立表态。至少两张支持票才入围。 |
| 多空博弈 | 先得到完全相同的票，再测试每张支持票是否依赖单个交易日或单个已披露因素。至少保留两张才入围。 |
| 等权基准 | 每日把模拟总资产的 80% 均分给固定八股，各目标按 100 股向下取整。未用的资金保留现金，实际权重可能不等。 |

量化席按分值是否超出 ±10 bp 表态。趋势席要求 5 日和 20 日涨跌同向。量价席统计近 5 个交易日上涨日成交量减去下跌日成交量，占 5 日总量的比例，阈值为 ±15%。这是成交量代理指标，无法表示真实订单方向。

质询时分别扣掉已披露的最大正因子贡献、剔除近 5 日最强上涨日、剔除近 5 日成交量最大的上涨日。重新计算对应的证据，未达到原支持条件时撤票。量化席只检查原模型公开的两项主要贡献。以上阈值是实验设定，未经最优性验证。

两种投票策略按原始支持数、模型分值和代码排序，20 日波动率高于 4% 时退出候选。最多四个名额，每只按资产的 20% 取整手。缺少足够历史或有效行情的已持仓标的保留原仓位并占一个名额。组合目标与实际成交可能不同。

## 回放与前瞻模拟

历史模拟用最近最多 60 个完整交易日，每组从 10 万元开始。至少 102 根日线才有首个信号，初始净值计入回撤。收盘决策，下一交易日按日线开盘价尝试一次成交，再以收盘价盯市。最新收盘生成的目标还没有成交，不能计入历史收益。单边按 0.05% 的示例费率计费。日线只说明当日是否有量，无法核实开盘一刻的成交深度。涨跌停等未能成交的意向在当日作废。

前瞻模拟使用四个独立 SQLite 账本。后台从完成的日终档案登记下一工作日目标，周五顺延至周一。只在目标日的模拟交易时段按实际接收的有效报价先卖后买。服务错过全天不补成交。首次在盘中启用不会追发昨晚的订单。尚无完整节假日日历，下一工作日若休市则机会过期。初始计划中的“待执行”统计需要调整的标的数，成交数按累计模拟成交统计。

回放和前瞻都使用固定股票池和不复权日线。只靠日线不能重建历史证券状态、精确涨跌停参考价、滑点、队列或公司行动。选股偏差、除权和样本区间都可能显著影响结果。请连同成交次数、费用、风险敞口和最大回撤一起解读。

## 可选的模型复核

默认安装不启用联网模型。已有可用的 Codex CLI 并登录后，可运行 `python -B review_arena.py`。使用独立数据目录时传入与 `main.py` 相同的 `--home`。使用 `--date YYYY-MM-DD` 可指定已有日终档案。首次自动复核可在数据目录创建空文件 `runs/cn/arena/enable-codex.local` 并重启服务。移除该开关可停止后续自动复核。

每份新档案最多执行一组常规复核，正常包含多方、空方、裁判三次模型调用，消耗当前 Codex 额度。两方独立收到匿名序号、模型分值、六个衍生指标与三张票，不包含股票名、代码、日期、原始文本或账户。裁判额外收到双方选择的证据和问题编号。程序验证输出结构并在本机附上数值。模型的语义判断可能出错，仅作旁注。失败时保留原规则与模拟结果，可用上面的命令重试。

数据目录内的 `runs/cn/arena/arena-v1/` 存放四个实验账本和按日分开的 `history.json`、`decision.json`、`review.json`。分别记录历史回放、前瞻目标和可选的模型复核。历史回放含日线输入摘要，原行情和工作台账户不会提交到仓库。

代码入口为[规则评议](../code/agent/committee.py)、[逐日回放](../code/agent/replay.py)、[前瞻模拟](../code/agent/arena.py)与[大模型复核](../code/agent/llm_review.py)。
