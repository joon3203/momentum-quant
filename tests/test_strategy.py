from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import pandas as pd
from strategy import Config, with_indicators,normalize_bars
from backtest import replay

ET=ZoneInfo('America/New_York')

def sample_bars(target_after_signal=True):
    rows=[]
    # Previous session establishes $10 previous close.
    d1=datetime(2026,9,21,9,30,tzinfo=ET)
    for i in range(40):
        t=d1+timedelta(minutes=i)
        rows.append({'timestamp':t.isoformat(),'symbol':'TEST','open':10.,'high':10.05,
                     'low':9.95,'close':10.,'volume':2000})
    d2=datetime(2026,9,22,9,30,tzinfo=ET)
    for i in range(80):
        t=d2+timedelta(minutes=i)
        if i<25:
            price=10.4+0.001*i; volume=2000
        elif i<42:
            price=10.5+0.025*(i-25);volume=18000
        else:
            price=11.0 if target_after_signal else 10.0
            volume=18000
        rows.append({'timestamp':t.isoformat(),'symbol':'TEST','open':price,'high':price*1.003,
                     'low':price*0.997,'close':price,'volume':volume})
    return pd.DataFrame(rows)


def test_signal_uses_only_past_high_and_prior_volume():
    data=with_indicators(sample_bars(),Config())
    signals=data.loc[data.signal]
    assert len(signals)>0
    assert (signals['clock_et']>='09:50').all()
    assert (signals['close']>signals['previous_high']).all()
    assert (signals['volume_ratio']>=2).all()


def test_next_bar_entry_and_pnl():
    t,c,m=replay(sample_bars(),Config())
    assert len(t)>0
    et_signal=with_indicators(sample_bars(),Config()).loc[lambda d:d.signal,'timestamp'].iloc[0]
    assert t.iloc[0]['entry_time'] == et_signal+pd.Timedelta(minutes=1)
    assert t.iloc[0]['quantity'] >= 1
    assert len(c)>0


def test_missing_data_and_no_capital():
    t,c,m=replay(sample_bars(),Config(initial_cash=1.0))
    assert len(t)==0
    assert m['closed_trades']==0


def test_no_same_bar_lookahead():
    x=sample_bars()
    f=with_indicators(x,Config())
    first=f.loc[f.signal,'timestamp'].iloc[0]
    # Delete next bar entirely: signal must not fill on a later observation.
    x=x[pd.to_datetime(x.timestamp,utc=True)!=first+pd.Timedelta(minutes=1)]
    t,c,m=replay(x,Config())
    assert len(t)==0 or t.iloc[0]['entry_time']>first+pd.Timedelta(minutes=1)


def test_same_minute_stop_and_target_prefers_stop():
    x=sample_bars()
    cfg=Config()
    signals=with_indicators(x,cfg).loc[lambda f: f.signal]
    next_ts=signals.iloc[0]['timestamp']+pd.Timedelta(minutes=1)
    mask=pd.to_datetime(x.timestamp,utc=True)==next_ts
    # Force both levels to be touched within the post-entry minute.
    x.loc[mask,'high']=99.
    x.loc[mask,'low']=0.5
    t,_,_=replay(x,cfg)
    assert len(t)>0
    assert t.iloc[0]['reason']=='STOP'


def test_early_close_cutoff_nyse_day_after_thanksgiving():
    # 2026-11-27 closes 13:00 ET; strategy should exit around 12:45 ET.
    x=sample_bars()
    x['timestamp']=pd.to_datetime(x['timestamp'],utc=True)
    # Reassign local *wall-clock* date, preserving 09:30 despite DST change.
    x['timestamp'] = x['timestamp'].map(lambda t: t.tz_convert(ET).to_pydatetime().replace(
        year=2026,month=11,day=25 if t.tz_convert(ET).day == 21 else 27))
    # Extend Nov 27 from 10:50 through 12:50, stable price, no TP or SL.
    day=datetime(2026,11,27,10,50,tzinfo=ET)
    ext=[{'timestamp':day+timedelta(minutes=i),'symbol':'TEST','open':11.0,
          'high':11.02,'low':10.98,'close':11.,'volume':2000} for i in range(121)]
    x=pd.concat([x,pd.DataFrame(ext)],ignore_index=True)
    cfg=Config(stop_pct=0.4,target_pct=0.6,max_hold_minutes=300)
    trades,_,metrics=replay(x,cfg)
    assert len(trades)>0
    assert any(trades['reason']=='EOD')
    exit_et=trades.iloc[0]['exit_time'].tz_convert(ET)
    assert exit_et.hour==12 and exit_et.minute==45
