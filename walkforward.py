"""Rolling train/test: parameter selection uses only earlier sessions."""
from dataclasses import replace
from itertools import product
import pandas as pd
from strategy import Config, normalize_bars
from backtest import replay


def walk_forward(raw, cfg: Config, train_days=40, test_days=10, min_train_trades=8):
    d=normalize_bars(raw)
    dates=sorted(d['date_et'].unique().tolist())
    outcomes=[]
    for offset in range(train_days, len(dates)-test_days+1, test_days):
        train=set(dates[offset-train_days:offset])
        test=set(dates[offset:offset+test_days])
        choice=None
        for breakout, vol_ratio in product((8,10,15),(1.5,2.0,3.0)):
            p=replace(cfg,breakout_bars=breakout,min_volume_ratio=vol_ratio)
            _,_,m=replay(d,p,dates=train)
            if m['closed_trades']<min_train_trades or m['unresolved_positions_at_data_end']:
                continue
            # Return minus drawdown penalty (both percentages).
            score=m['marked_return_pct'] - 2*abs(m['max_marked_drawdown_pct'])
            if choice is None or score>choice[0]:
                choice=(score,p,m)
        if choice is None:
            outcomes.append({'train_end':max(train),'test_start':min(test),'test_end':max(test),
                             'selected':'SKIP: too few training trades','test_return_pct':0.,'test_trades':0})
            continue
        _,p,train_metrics=choice
        _,_,m=replay(d,p,dates=test)
        outcomes.append({'train_end':max(train),'test_start':min(test),'test_end':max(test),
                         'breakout_bars':p.breakout_bars,'min_volume_ratio':p.min_volume_ratio,
                         'train_trades':train_metrics['closed_trades'],
                         'train_return_pct':train_metrics['marked_return_pct'],
                         'test_return_pct':m['marked_return_pct'],
                         'test_trades':m['closed_trades'],
                         'test_max_drawdown_pct':m['max_marked_drawdown_pct'],
                         'unresolved_in_test':m['unresolved_positions_at_data_end']})
    return pd.DataFrame(outcomes)
