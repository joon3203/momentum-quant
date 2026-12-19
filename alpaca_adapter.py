"""Alpaca downloader and real-time mover discovery. Requires user API keys."""
import os
import time
from datetime import datetime, date, timedelta, timezone
from zoneinfo import ZoneInfo
import pandas as pd
from dotenv import load_dotenv

load_dotenv()
NY = ZoneInfo('America/New_York')


def credentials():
    key = os.environ.get('APCA_API_KEY_ID')
    secret = os.environ.get('APCA_API_SECRET_KEY')
    if not key or not secret:
        raise RuntimeError('Set APCA_API_KEY_ID and APCA_API_SECRET_KEY in .env (paper keys)')
    return key, secret


def fetch_bars(symbols, start_date, end_date, feed='sip') -> pd.DataFrame:
    """Download 1-minute bars for [start_date, end_date). Free SIP historical data ends ~15 min ago.
    Data is chunked by 5 calendar days to reduce truncation/pagination problems.
    """
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame
    from alpaca.data.enums import DataFeed
    key, secret = credentials()
    client = StockHistoricalDataClient(key,secret)
    feed_value = DataFeed.SIP if feed.lower()=='sip' else DataFeed.IEX
    start = datetime.combine(date.fromisoformat(start_date),datetime.min.time(),tzinfo=NY)
    end = datetime.combine(date.fromisoformat(end_date),datetime.min.time(),tzinfo=NY)
    if end <= start:
        raise ValueError('--end must be AFTER --start (end exclusive)')
    rows=[]
    for sym in sorted(set(s.strip().upper() for s in symbols if s.strip())):
        cursor=start
        while cursor<end:
            stop=min(cursor+timedelta(days=5),end)
            request=StockBarsRequest(symbol_or_symbols=sym,start=cursor.astimezone(timezone.utc),
                end=stop.astimezone(timezone.utc),timeframe=TimeFrame.Minute,feed=feed_value)
            result=client.get_stock_bars(request)
            for b in result.data.get(sym,[]):
                rows.append({'symbol':sym,'timestamp':b.timestamp,'open':b.open,'high':b.high,
                             'low':b.low,'close':b.close,'volume':b.volume,'vwap':b.vwap})
            print(f'{sym}: {cursor.date()} to {stop.date()}: {len(result.data.get(sym,[]))} bars')
            cursor=stop
            time.sleep(0.4)
    cols=['symbol','timestamp','open','high','low','close','volume','vwap']
    return pd.DataFrame(rows,columns=cols).drop_duplicates(['symbol','timestamp']).sort_values(['symbol','timestamp'])


def movers(top=50):
    from alpaca.data.historical.screener import ScreenerClient
    from alpaca.data.requests import MarketMoversRequest
    key,secret = credentials()
    result=ScreenerClient(key,secret).get_market_movers(MarketMoversRequest(top=top))
    return list(result.gainers), result.last_updated


def print_scanner():
    gainers, stamp=movers()
    print('US top gainers -- timestamp:',stamp)
    print('Before 09:30 ET, screener may show the previous session.')
    print('symbol\tchange%\tlast')
    for x in gainers:
        if 2<=x.price<=30 and x.percent_change>=5:
            print(f'{x.symbol}\t{x.percent_change:.2f}\t${x.price:.2f}')
