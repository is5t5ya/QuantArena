"""纯合成美元行情，专供单元测试和浏览器演示。"""
from datetime import datetime
from math import sin

from markets import us_calendar as cal
from markets.us_symbols import POOL, SYMBOLS
from agent import us_forward, us_research

DAY = "2026-12-14"
NEXT = "2026-12-15"
BEFORE = datetime.fromisoformat(NEXT+"T12:00:00+00:00")
OPEN = datetime.fromisoformat(NEXT+"T14:36:00+00:00")


def prices(day=DAY, length=480):
    days=[day]
    while len(days)<length:
        days.append(cal.shift(days[-1], -1))
    series = {}
    for j,k in enumerate(SYMBOLS):
        rows = []
        for i,d in enumerate(reversed(days)):
            op = round(45+j*7+i*.12+3*sin(i/14+j)+.5*sin(i*.9+j),2)
            close = round(op+.9*sin(i/5+j),2)
            rows.append(dict(date=d, open=op, close=close, high=max(op,close)+.45,
                             low=min(op,close)-.5, volume=int(50000+abs(35000*sin(i*.107+j))+18000*sin(i*9.1)+
                                                            26000*(i%11==0)), source="合成"))
        series[k]=rows
    return series


def quotes(series, day=NEXT):
    return {k:dict(date=day, asof=day+" 09:35:00", open=row[-1]["close"]+1,
                   close=row[-1]["close"]+2, volume=1000, source="测试")
            for k, row in series.items()}


def evidence(day=DAY, at=BEFORE):
    stamp=at.isoformat()
    def asset(k):
        f=dict(source="合成数据", url="https://example.org/test", prior_url="https://example.org/test",
               observed=stamp, period="2026-09-30", prior=100e6, value=110e6, vote=1, change_pct=10)
        n=dict(observed=stamp, vote=-1, url="https://example.org/news",
               items=[dict(title=k+" <观察>", published=stamp, url="https://example.org/story", vote=-1)])
        return dict(finance=f,news=n)
    return dict(day=day,at=stamp,assets={k:asset(k) for k in POOL},
                macro=dict(vote=0,day=day,observed=stamp,url="https://example.org/rates",
                           short=3.5,long=4.1,delta_bp=3))


def stage(desk):
    series=prices()
    desk.state=us_forward.empty()
    us_forward.close(desk.state,series)
    us_forward.freeze(desk.state,series,evidence(),BEFORE)
    desk.history=us_research.replay(series)
    desk.message=""
    return series
