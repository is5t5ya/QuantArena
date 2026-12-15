"""固定样本池与基准分开。名称、行业分组、SEC CIK 和标题识别词均存放在此处。"""

ISSUERS = {
    "AAPL": ("苹果", "信息技术", 320193, ("Apple",)),
    "MSFT": ("微软", "信息技术", 789019, ("Microsoft",)),
    "NVDA": ("英伟达", "信息技术", 1045810, ("Nvidia",)),
    "TSLA": ("特斯拉", "可选消费", 1318605, ("Tesla",)),
    "JPM": ("摩根大通", "金融", 19617, ("JPMorgan", "JP Morgan")),
    "JNJ": ("强生", "医疗健康", 200406, ("Johnson & Johnson", "J&J")),
    "XOM": ("埃克森美孚", "能源", 34088, ("Exxon", "ExxonMobil")),
    "KO": ("可口可乐", "必需消费", 21344, ("Coca-Cola", "Coca Cola")),
    "CAT": ("卡特彼勒", "工业", 18230, ("Caterpillar",)),
    "WMT": ("沃尔玛", "必需消费", 104169, ("Walmart",)),
    "DIS": ("迪士尼", "通信服务", 1744489, ("Disney",)),
    "NEE": ("新纪元能源", "公用事业", 753308, ("NextEra",)),
}
POOL = tuple(ISSUERS)
ETF = {"SPY": "标普 500 ETF", "QQQ": "纳斯达克 100 ETF"}
SYMBOLS = {k: v[0] for k, v in ISSUERS.items()} | ETF
