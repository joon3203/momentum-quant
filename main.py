"""Run: python main.py --help"""
import argparse
import json
from pathlib import Path
import pandas as pd
from strategy import Config
from backtest import replay


def main():
    p=argparse.ArgumentParser(description='Intraday momentum quant: research / paper only')
    sub=p.add_subparsers(dest='cmd',required=True)
    d=sub.add_parser('download',help='fetch historical bars; end date is EXCLUSIVE')
    d.add_argument('--symbols',required=True,help='comma-separated symbols; research shortlist, NOT survivor-free')
    d.add_argument('--start',required=True,help='YYYY-MM-DD')
    d.add_argument('--end',required=True,help='YYYY-MM-DD, exclusive')
    d.add_argument('--feed',choices=['sip','iex'],default='sip')
    d.add_argument('--out',default='bars.csv')
    b=sub.add_parser('backtest')
    b.add_argument('--csv',required=True)
    b.add_argument('--out',default='results')
    b.add_argument('--capital',type=float,default=1000.)
    b.add_argument('--slippage-bps',type=float,default=20.)
    w=sub.add_parser('walkforward')
    w.add_argument('--csv',required=True)
    w.add_argument('--out',default='walkforward.csv')
    w.add_argument('--capital',type=float,default=1000.)
    w.add_argument('--train-days',type=int,default=40)
    w.add_argument('--test-days',type=int,default=10)
    sub.add_parser('scan',help='show current top movers from Alpaca screener')
    bot=sub.add_parser('paper',help='SIP real-time paper bot; never live brokerage')
    bot.add_argument('--orders',action='store_true',help='explicitly enable Alpaca PAPER order submission')
    bot.add_argument('--i-have-sip',action='store_true',help='acknowledge active SIP real-time entitlement')
    bot.add_argument('--dedicated-paper-account',action='store_true',help='acknowledge account may be fully flattened')
    args=p.parse_args()
    if args.cmd=='download':
        from alpaca_adapter import fetch_bars
        df=fetch_bars(args.symbols.split(','),args.start,args.end,args.feed)
        df.to_csv(args.out,index=False)
        print('Saved',len(df),'1-minute bars to',args.out)
    elif args.cmd=='scan':
        from alpaca_adapter import print_scanner
        print_scanner()
    elif args.cmd=='backtest':
        if args.capital<=0 or args.slippage_bps<0: p.error('capital positive; slippage nonnegative')
        cfg=Config(initial_cash=args.capital,slippage_bps_per_side=args.slippage_bps)
        trades,curve,metrics=replay(pd.read_csv(args.csv),cfg)
        out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
        trades.to_csv(out/'trades.csv',index=False)
        curve.to_csv(out/'equity.csv',index=False)
        (out/'metrics.json').write_text(json.dumps(metrics,indent=2),encoding='utf-8')
        print(json.dumps(metrics,indent=2))
        print('Saved results in',out)
    elif args.cmd=='walkforward':
        from walkforward import walk_forward
        cfg=Config(initial_cash=args.capital)
        results=walk_forward(pd.read_csv(args.csv),cfg,args.train_days,args.test_days)
        results.to_csv(args.out,index=False)
        print(results.to_string(index=False) if len(results) else 'Not enough sessions.')
        print('Reminder: each test fold restarts at initial_cash; do not interpret sum as compound CAGR.')
    elif args.cmd=='paper':
        if not args.i_have_sip: p.error('paper requires --i-have-sip; free IEX is not equivalent to full-market SIP')
        if args.orders and not args.dedicated_paper_account:
            p.error('paper --orders requires --dedicated-paper-account (EOD flatten affects all positions)')
        import logging
        logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
        from paper_bot import run
        run(orders=args.orders)


if __name__=='__main__':
    main()
