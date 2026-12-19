"""Intraday momentum strategy features. All signals use COMPLETED bars only."""
from dataclasses import dataclass, replace
import numpy as np
import pandas as pd
import exchange_calendars as xcals

NY = 'America/New_York'

@dataclass(frozen=True)
class Config:
    price_min: float = 2.0
    price_max: float = 30.0
    min_gain: float = 0.05
    min_5m_dollar_volume: float = 250_000.0
    min_volume_ratio: float = 2.0
    breakout_bars: int = 10
    volume_reference_bars: int = 20
    stop_pct: float = 0.015
    target_pct: float = 0.030
    risk_per_trade: float = 0.005
    max_position_fraction: float = 0.25
    max_daily_loss: float = 0.02
    max_daily_trades: int = 3
    max_hold_minutes: int = 120
    slippage_bps_per_side: float = 20.0
    per_share_fee_per_side: float = 0.005
    initial_cash: float = 1_000.0


def normalize_bars(raw: pd.DataFrame) -> pd.DataFrame:
    required = {'timestamp','symbol','open','high','low','close','volume'}
    missing = required - set(raw.columns)
    if missing:
        raise ValueError(f'missing columns: {sorted(missing)}')
    d = raw.copy()
    d['timestamp'] = pd.to_datetime(d['timestamp'], utc=True)
    d['symbol'] = d['symbol'].astype(str).str.upper().str.strip()
    for col in ('open','high','low','close','volume'):
        d[col] = pd.to_numeric(d[col], errors='coerce')
    d = d.dropna(subset=['timestamp', 'open','high','low','close','volume'])
    d = d[(d['open']>0)&(d['high']>0)&(d['low']>0)&(d['close']>0)&(d['volume']>=0)]
    d = d.drop_duplicates(subset=['symbol','timestamp'],keep='last')
    d = d.sort_values(['symbol','timestamp']).reset_index(drop=True)
    et = d['timestamp'].dt.tz_convert(NY)
    d['date_et'] = et.dt.strftime('%Y-%m-%d')
    d['clock_et'] = et.dt.strftime('%H:%M')
    d = d[(d['clock_et']>='09:30')&(d['clock_et']<'16:00')].copy()
    if d.empty:
        return d.reset_index(drop=True)
    # NYSE trading calendar avoids weekends/holidays and recognizes early closes.
    sched = xcals.get_calendar('XNYS').schedule.loc[d['date_et'].min():d['date_et'].max()]
    close_map = {str(day.date()): (r['close'].tz_convert(NY)-pd.Timedelta(minutes=15)).strftime('%H:%M')
                 for day,r in sched.iterrows()}
    d['eod_cutoff_et'] = d['date_et'].map(close_map)
    d = d[d['eod_cutoff_et'].notna()].copy()
    return d.reset_index(drop=True)


def with_indicators(raw: pd.DataFrame, cfg: Config, prev_close_overrides: dict | None = None) -> pd.DataFrame:
    d = normalize_bars(raw)
    if d.empty:
        return d
    daily = (d.groupby(['symbol','date_et'], sort=True)['close']
             .last().reset_index(name='last_close'))
    daily['prev_close'] = daily.groupby('symbol')['last_close'].shift(1)
    d = d.merge(daily[['symbol','date_et','prev_close']], on=['symbol','date_et'],how='left',validate='many_to_one')
    if prev_close_overrides:
        d['prev_close'] = d['symbol'].map(prev_close_overrides).fillna(d['prev_close'])
    grp = d.groupby(['symbol','date_et'], sort=False)
    d['previous_high'] = grp['high'].transform(lambda x: x.shift(1).rolling(cfg.breakout_bars,min_periods=cfg.breakout_bars).max())
    d['prior_avg_volume'] = grp['volume'].transform(lambda x: x.shift(1).rolling(cfg.volume_reference_bars,min_periods=cfg.volume_reference_bars).mean())
    d['volume_5m_avg'] = grp['volume'].transform(lambda x: x.rolling(5,min_periods=5).mean())
    if 'vwap' in d.columns:
        input_vwap = pd.to_numeric(d['vwap'],errors='coerce')
        bar_vwap = input_vwap.where(input_vwap>0,(d['high']+d['low']+d['close'])/3)
    else:
        bar_vwap = (d['high']+d['low']+d['close'])/3
    d['dollar_volume'] = bar_vwap*d['volume']
    d['dollar_volume_5m'] = d.groupby(['symbol','date_et'])['dollar_volume'].transform(lambda x:x.rolling(5,min_periods=5).sum())
    d['vwap_session'] = ((d['dollar_volume'].groupby([d['symbol'],d['date_et']]).cumsum()) /
                         d['volume'].groupby([d['symbol'],d['date_et']]).cumsum().replace(0,np.nan))
    d['volume_ratio'] = d['volume_5m_avg'] / d['prior_avg_volume'].replace(0,np.nan)
    d['gain'] = d['close']/d['prev_close'] - 1
    d['return_5m'] = grp['close'].transform(lambda x: x/x.shift(5)-1)
    d['signal'] = (
        (d['clock_et'] >= '09:50') & (d['clock_et'] < '11:30') &
        d['close'].between(cfg.price_min,cfg.price_max) &
        (d['gain'] >= cfg.min_gain) &
        (d['dollar_volume_5m'] >= cfg.min_5m_dollar_volume) &
        (d['volume_ratio'] >= cfg.min_volume_ratio) &
        (d['return_5m'] >= 0.003) &
        (d['close'] > d['previous_high']) &
        (d['close'] > d['vwap_session'])
    )
    return d
