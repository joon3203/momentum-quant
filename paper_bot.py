"""SIP-data paper-only polling bot. Requires eligible SIP entitlement.

SAFETY: This module NEVER creates a live brokerage TradingClient.
Run on a DEDICATED empty Alpaca paper account; closing uses close_all_positions.
"""
import json
import logging
import math
from pathlib import Path
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import pandas as pd
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest, StockLatestQuoteRequest
from alpaca.data.timeframe import TimeFrame
from alpaca.data.enums import DataFeed
from alpaca.trading.client import TradingClient
from alpaca.trading.requests import MarketOrderRequest
from alpaca.trading.enums import OrderSide, TimeInForce, OrderClass
from alpaca.trading.requests import TakeProfitRequest, StopLossRequest

from alpaca_adapter import credentials, movers
from strategy import Config, with_indicators

NY = ZoneInfo('America/New_York')
LOG=logging.getLogger('paper_bot')
STATE=Path('paper_state.json')


def _load_state(today, equity):
    try: s=json.loads(STATE.read_text())
    except (FileNotFoundError,json.JSONDecodeError): s={}
    if s.get('date_et') != today:
        s={'date_et':today,'start_equity':equity,'submitted':[], 'last_signal':'', 'flattened':False}
    return s


def _save(s):
    STATE.write_text(json.dumps(s,indent=2))


def _flatten(client, state, reason):
    if state.get('flattened'):
        return
    LOG.warning('PAPER flatten all account positions + cancel orders: %s',reason)
    # Dedicated paper account ONLY. Broker market/halts can still prevent fill.
    client.close_all_positions(cancel_orders=True)
    state['flattened']=True
    _save(state)


def latest_signal(data, current_et, candidates, cfg):
    start_et=current_et.replace(hour=9,minute=30,second=0,microsecond=0)
    end_utc=datetime.now(timezone.utc)
    for item in candidates:
        sym=item.symbol
        req=StockBarsRequest(symbol_or_symbols=sym,start=start_et.astimezone(timezone.utc),
            end=end_utc,timeframe=TimeFrame.Minute,feed=DataFeed.SIP)
        result=data.get_stock_bars(req)
        bars=[]
        for b in result.data.get(sym,[]):
            # Timestamp marks bar BEGINNING. Do not use partial/not-yet-finalized candle.
            if b.timestamp+timedelta(minutes=1,seconds=5) > end_utc:
                continue
            bars.append({'symbol':sym,'timestamp':b.timestamp,'open':b.open,'high':b.high,
                        'low':b.low,'close':b.close,'volume':b.volume,'vwap':b.vwap})
        if len(bars)<30:
            continue
        prev_close=item.price/(1+item.percent_change/100)
        features=with_indicators(pd.DataFrame(bars),cfg,prev_close_overrides={sym:prev_close})
        if not features.empty and bool(features.iloc[-1]['signal']):
            last=features.iloc[-1]
            # Quote freshness and spread filter; using full SIP quote feed.
            q=data.get_stock_latest_quote(StockLatestQuoteRequest(symbol_or_symbols=sym,feed=DataFeed.SIP)).get(sym)
            if q is None or not q.bid_price or not q.ask_price or q.bid_price<=0:
                continue
            mid=(float(q.bid_price)+float(q.ask_price))/2
            spread=(float(q.ask_price)-float(q.bid_price))/mid
            if spread < 0 or spread > 0.003:
                continue
            if q.timestamp and (end_utc-q.timestamp).total_seconds()>30:
                continue
            return sym,last,spread
    return None


def run(orders=False, interval_seconds=60):
    """Poll SIP signals. orders=False -> alerts only, True -> paper bracket orders."""
    key,secret=credentials()
    client=TradingClient(key,secret,paper=True)  # hard-coded; NEVER live mode
    data=StockHistoricalDataClient(key,secret)
    cfg=Config()
    LOG.warning('Requires SIP real-time market data entitlement; IEX/free is not interchangeable.')
    LOG.warning('Account must be dedicated paper-only; do not keep unrelated paper positions.')
    while True:
        try:
            now=datetime.now(NY)
            today=now.date().isoformat()
            clock=client.get_clock()
            if not clock.is_open:
                LOG.info('Market closed; bot exiting. Check any unresolved positions manually.')
                break
            account=client.get_account()
            eq=float(account.equity)
            state=_load_state(today,eq)
            _save(state)
            # On early-close days cutoff moves with official market schedule.
            scheduled_cutoff=min(now.replace(hour=15,minute=45,second=0,microsecond=0),
                                 clock.next_close.astimezone(NY)-timedelta(minutes=15))
            if now >= scheduled_cutoff:
                if orders: _flatten(client,state,'15 minutes before session close')
                break
            if orders:
                for rec in state['submitted']:
                    age=(now-datetime.fromisoformat(rec['submitted_at'])).total_seconds()/60
                    if age>=cfg.max_hold_minutes:
                        _flatten(client,state,'max holding time exceeded')
                        break
                if state['flattened']: break
            if not ('09:50' <= now.strftime('%H:%M') < '11:30'):
                time.sleep(interval_seconds)
                continue
            if eq <= state['start_equity']*(1-cfg.max_daily_loss):
                LOG.warning('Daily drawdown reached; no new entries.')
                time.sleep(interval_seconds)
                continue
            if len(state['submitted']) >= cfg.max_daily_trades:
                time.sleep(interval_seconds)
                continue
            if client.get_all_positions() or client.get_orders():
                # Protect against re-entry when an order or position already exists.
                time.sleep(interval_seconds)
                continue
            gainers,_=movers(top=50)
            candidates=[x for x in gainers if cfg.price_min<=x.price<=cfg.price_max
                        and x.percent_change >= cfg.min_gain*100][:12]
            outcome=latest_signal(data,now,candidates,cfg)
            if outcome:
                sym,last,spread=outcome
                key_signal=f'{sym}:{last["timestamp"].isoformat()}'
                if state['last_signal'] != key_signal:
                    LOG.info('Signal %s close %.3f, ratio %.2f spread %.3f%%',
                             key_signal,last['close'],last['volume_ratio'],spread*100)
                    state['last_signal']=key_signal
                    _save(state)
                    if orders:
                        ref_price=float(last['close'])
                        cash=max(0.,float(account.cash))
                        max_cost=min(cash,eq*cfg.max_position_fraction)
                        qty=max(0,min(math.floor(max_cost / (ref_price*1.01)),
                                      math.floor(eq*cfg.risk_per_trade/(ref_price*cfg.stop_pct))))
                        if qty>=1:
                            # Bracket prices are estimates relative to last CLOSE;
                            # market entry may fill elsewhere. Reconcile actual fills in production.
                            order=MarketOrderRequest(symbol=sym, qty=qty, side=OrderSide.BUY,
                                time_in_force=TimeInForce.DAY,order_class=OrderClass.BRACKET,
                                take_profit=TakeProfitRequest(limit_price=round(ref_price*(1+cfg.target_pct),2)),
                                stop_loss=StopLossRequest(stop_price=round(ref_price*(1-cfg.stop_pct),2)))
                            placed=client.submit_order(order_data=order)
                            state['submitted'].append({'symbol':sym,'order_id':str(placed.id),
                                'submitted_at':now.isoformat()})
                            _save(state)
                            LOG.warning('PAPER ORDER submitted %s qty=%s id=%s',sym,qty,placed.id)
                        else:
                            LOG.info('Insufficient sizing for one whole share; skipped.')
            time.sleep(interval_seconds)
        except KeyboardInterrupt:
            LOG.warning('Stopped by user; bracket orders/positions may still exist on server.')
            break
        except Exception:
            LOG.exception('Bot exception: NOT placing new orders this iteration; inspect positions')
            time.sleep(interval_seconds)
