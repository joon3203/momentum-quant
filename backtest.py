"""Event-driven, long-only, single-position minute-bar replay. No same-bar lookahead."""
from dataclasses import asdict
import math
import numpy as np
import pandas as pd
from strategy import Config, with_indicators


def replay(raw: pd.DataFrame, cfg: Config, dates: set[str] | None = None):
    d = with_indicators(raw, cfg)
    if dates is not None:
        d = d[d['date_et'].isin(dates)].copy()
    d = d.sort_values(['timestamp','symbol'],kind='stable')
    if d.empty:
        return pd.DataFrame(), pd.DataFrame(), report(pd.DataFrame(), pd.DataFrame(),cfg,0)
    cash, position, pending = float(cfg.initial_cash), None, None
    trades, curve, last_exit = [], [], {}
    current_date, start_day_equity, daily_realized, daily_trades = None, cash, 0., 0
    last_bars = {}
    unresolved = 0

    def equity():
        v = cash
        if position is not None:
            v += position['qty']*last_bars.get(position['symbol'],position['entry_price'])
        return v

    def sell(ts, price, reason, bar_gap_minutes):
        nonlocal cash, position, daily_realized
        if position is None:
            return
        price = max(0.01,float(price)) * (1 - cfg.slippage_bps_per_side/10_000)
        fee = position['qty']*cfg.per_share_fee_per_side
        proceeds = position['qty']*price - fee
        cash += proceeds
        pnl = proceeds - position['spent']
        daily_realized += pnl
        trades.append({
          'symbol':position['symbol'], 'entry_time':position['entry_time'],
          'exit_time':ts, 'entry_price':position['entry_price'],
          'exit_price':price,'quantity':position['qty'],
          'pnl':pnl,'return_pct':pnl/position['spent']*100,
          'reason':reason,'gap_minutes':bar_gap_minutes,
          'entry_date_et':position['entry_date_et']
        })
        last_exit[position['symbol']] = ts
        position = None

    for ts, batch in d.groupby('timestamp', sort=True):
        batch = batch.set_index('symbol',drop=False)
        date_et = str(batch.iloc[0]['date_et'])
        if date_et != current_date:
            current_date = date_et
            start_day_equity = equity()
            daily_realized, daily_trades = 0.,0
            pending = None  # no overnight pending orders
        for sym, r in batch.iterrows():
            last_bars[sym] = float(r['close'])
        # Execute pending signal at the very next observed minute's OPEN.
        if pending is not None:
            sym = pending['symbol']
            valid_next = (ts == pending['time']+pd.Timedelta(minutes=1)) and (sym in batch.index)
            if ts > pending['time']:
                if valid_next and position is None and daily_trades < cfg.max_daily_trades:
                    r = batch.loc[sym]
                    raw_price = float(r['open'])
                    price = raw_price*(1+cfg.slippage_bps_per_side/10_000)
                    budget = min(cash, equity()*cfg.max_position_fraction)
                    risk_dollars = equity()*cfg.risk_per_trade
                    qty = max(0,min(math.floor((budget-0.01)/(price+cfg.per_share_fee_per_side)),
                                    math.floor(risk_dollars / (price*cfg.stop_pct))))
                    if qty >= 1:
                        spent = qty*(price+cfg.per_share_fee_per_side)
                        cash -= spent
                        position = {'symbol':sym,'qty':qty, 'entry_price':price,
                          'stop': price*(1-cfg.stop_pct),'target':price*(1+cfg.target_pct),
                          'entry_time':ts,'entry_date_et':date_et,'spent':spent,'prev_bar_ts':ts}
                        daily_trades += 1
                pending = None
        # For an open position, stops/targets are evaluated on this minute bar.
        if position is not None and position['symbol'] in batch.index:
            sym=position['symbol']
            r=batch.loc[sym]
            gap = (ts-position['prev_bar_ts']).total_seconds()/60
            position['prev_bar_ts']=ts
            # Scheduled time exit: executable at this minute's OPEN.
            if (r['clock_et'] >= r['eod_cutoff_et'] or
                (ts-position['entry_time']).total_seconds()/60 >= cfg.max_hold_minutes or
                date_et != position['entry_date_et']):
                sell(ts, float(r['open']), 'OVERNIGHT_GAP' if date_et != position['entry_date_et'] else ('EOD' if r['clock_et']>=r['eod_cutoff_et'] else 'TIME'),gap)
            else:
                # Gap-through stop: worst of stop and open; same-candle dual-touch -> STOP.
                stop, target=position['stop'],position['target']
                if float(r['low']) <= stop:
                    sell(ts,min(float(r['open']),stop),'STOP',gap)
                elif float(r['high']) >= target:
                    sell(ts,target,'TARGET',gap)
        # Signals based on the completed candle t; fill next candle t+1.
        if (position is None and pending is None and daily_trades < cfg.max_daily_trades and
              daily_realized > -cfg.max_daily_loss*start_day_equity):
            eligible = batch[batch['signal'].astype(bool)].sort_values('dollar_volume_5m',ascending=False)
            for sym,r in eligible.iterrows():
                if (sym not in last_exit or (ts-last_exit[sym]).total_seconds()>=300):
                    pending={'symbol':sym,'time':ts}
                    break
        curve.append({'timestamp':ts,'date_et':date_et,'equity':equity(),'cash':cash,
                      'open_symbol':position['symbol'] if position else ''})
    if position is not None:
        # No invented exit fill when market data ends/halts: report unresolved exposure.
        unresolved = 1
    tf = pd.DataFrame(trades)
    ef = pd.DataFrame(curve)
    return tf, ef, report(tf,ef,cfg,unresolved)


def report(trades,curve,cfg,unresolved):
    eq = (curve['equity'] if len(curve) else pd.Series([cfg.initial_cash],dtype=float))
    # Starts at initial cash even if first signal is later.
    running = pd.concat([pd.Series([cfg.initial_cash],dtype=float),eq],ignore_index=True)
    dd = running / running.cummax() - 1
    wins = trades.loc[trades['pnl']>0,'pnl'] if len(trades) else pd.Series(dtype=float)
    losses = trades.loc[trades['pnl']<0,'pnl'] if len(trades) else pd.Series(dtype=float)
    count = len(trades)
    return {'initial_cash_usd':cfg.initial_cash,
            'last_marked_equity_usd':round(float(running.iloc[-1]),2),
            'marked_return_pct':round(100*(float(running.iloc[-1])/cfg.initial_cash-1),2),
            'closed_trades':count,'win_rate_pct':round(100*len(wins)/count,2) if count else None,
            'avg_pnl_usd':round(float(trades['pnl'].mean()),2) if count else None,
            'profit_factor':round(float(wins.sum()/-losses.sum()),3) if len(losses) else None,
            'max_marked_drawdown_pct':round(100*float(dd.min()),2),
            'unresolved_positions_at_data_end':unresolved,
            'warning':'Unresolved exposure is marked-to-market, not assumed sold; fills are modeled, not guaranteed.'}
