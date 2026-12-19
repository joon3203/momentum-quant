# Momentum Breakout Quant v1.0 (research / paper only)

**대상:** 미국 정규장, 롱 포지션, 1분봉, 약 1~120분 보유, 분봉 종가에서 신호를 만들고 다음 분봉 시가에 가정 체결합니다. **수익성이 입증된 전략이 아닙니다.** 자동 실거래 주문 기능은 제공하지 않습니다.

## 설치 (Mac, Python 3.11+)

```bash
cd momentum_quant_v1
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# .env에 Alpaca PAPER API 키 입력
```

## API 없이 먼저 구동 확인 (가상 시세)

```bash
python main.py backtest --csv example_SYNTHETIC_not_real_market.csv --out results
pytest -q
```

가상 CSV는 과거 증권시장 데이터가 아닙니다. 보이는 수익률을 실제 전략 성과로 해석하면 안 됩니다.

## 1. 과거 1분봉 데이터 내려받기

```bash
python main.py download --symbols 'AAPL,TSLA,NVDA' --start 2026-08-01 --end 2026-10-01 --feed sip --out bars.csv
```

- 날짜는 미국 동부시간 날짜이며 **종료 날짜는 미포함**입니다. 임의의 티커는 *전략 기능을 시험하기 위한 예시*이며 추천 종목이 아닙니다.
- Alpaca 무료 계정은 **실시간 IEX**가 제공되지만 모든 거래소를 포함하는 SIP와 다릅니다. 무료로도 **15분 이전 SIP 과거 데이터**는 문서에 따라 접근 가능합니다. 권한/요금제는 바뀔 수 있습니다.
- 심볼별 5일씩 나누어 요청합니다. 데이터가 적거나 심볼이 거래되지 않았거나 최근 15분을 포함하면 행 수가 기대와 다를 수 있습니다.
- 다운로드 결과는 현재 시점에 골라 넣은 종목 목록으로서 **생존편향, 상장폐지, 과거 전체 유니버스 검색 누락 문제를 해결하지 않습니다**. 특정 수익률은 실제 과거 시장 전체에서의 발견 능력을 나타내지 않습니다.

## 2. 백테스트

```bash
python main.py backtest --csv bars.csv --capital 1000 --slippage-bps 20 --out results
cat results/metrics.json
```

출력: `trades.csv`, `equity.csv`, `metrics.json`. 거래가 하나도 발생하지 않으면 의도된 보수적 설정일 수 있습니다. 수익률이 0%여도 전략의 품질이 좋은 것이 아닙니다.

스크리닝: 주가 $2~$30, 전일 종가 대비 5% 상승, 최근 5분 거래대금 $250,000 이상, 최근 5분 거래량 평균 / 직전 20봉 평균 2배 이상, 최근 5분 가격상승률 +0.3% 이상, VWAP 위, 직전 10봉 최고가 상향 돌파, 09:50~11:30 ET 신호. 시간 비교/정규장은 `America/New_York` 기준 (서머타임 자동).

매매: 다음 1분봉 시가+모형 슬리피지 매수. 1.5% 손절/3% 익절, 120분 또는 정규장 마감 15분 전부터 **다음 관측 바 시가** 청산 (조기 마감일 반영). 포지션 하나, 거래당 계획 위험 자기자본 0.5%, 거래당 최대 자금 배정 25%, 하루 최대 3거래, 일간 실현 손익 -2% 도달 시 신규 거래 중지. 

**주의:** 실제 호가 기반 백테스트가 아닙니다. 분봉 OHLC만으로 체결가/호가 스프레드/시장충격/큐 순서/거래정지/실제 거래 가능 여부를 알 수 없습니다. 20bps 편도 슬리피지는 *실측이 아닌 가정*이며 급등 소형주에서는 훨씬 클 수 있습니다. 한 봉에서 손절과 익절이 모두 닿으면 손절을 먼저 적용합니다. 손절가를 갭으로 통과하면 불리한 시가로 체결된다고 가정하지만, **거래정지·미체결·체결 실패를 완벽히 모델링하지 못합니다**. 장 종료 이전 데이터가 끊기면 미청산 상태로 보고합니다.

## 3. 시계열 워크포워드 (훈련/시험 분리)

```bash
python main.py walkforward --csv bars.csv --capital 1000 --train-days 40 --test-days 10 --out walkforward.csv
```

이전 40거래일에서 `(돌파 기준 봉수=8,10,15) × (거래량비율=1.5,2,3)` 9개 조합을 선택 후 **그 다음 10거래일**에서 고정 평가합니다. 훈련 거래 8개 미만 또는 미청산 포지션 존재 시 해당 파라미터를 제외합니다. 종목별 개별 최적화를 하지 않습니다. 테스트 결과가 낮으면 그 자체가 결과입니다. 잦은 반복 튜닝은 시험 구간도 오염시킵니다. 각 테스트 폴드는 시작자금을 새로 적용하므로 수익률을 무턱대고 복리 누적하면 안 됩니다.

## 4. 실시간 스캐너 (주문 없음)

```bash
python main.py scan
```

Alpaca 모멘텀 상위 50종목 중 가격 $2~$30이고 상승률 5% 이상인 종목만 출력합니다. 09:30 ET 이전에는 이전 거래일 상위종목이 보일 수 있습니다. 스캐너는 **과거 모든 시점의 후보 목록을 제공하지 않습니다**.

## 5. PAPER 실시간 자동매매 (선택, SIP 유료 권한 필요)

실제 주문 없이 SIP 실시간 시그널 확인:

```bash
python main.py paper --i-have-sip
```

**Alpaca 가상계좌에만** 브래킷 주문을 낼 경우:

```bash
python main.py paper --i-have-sip --orders --dedicated-paper-account
```

- `TradingClient(..., paper=True)`로 **하드코딩**되었습니다. 실제 계좌 주문 기능은 없습니다.
- 유료 실시간 SIP 구독/권한이 없으면 작동하지 않습니다. 무료 IEX 거래량과 전체시장 SIP 거래량은 대체할 수 없으므로 무료 데이터로 이 전략을 자동 집행하도록 만들지 않았습니다.
- 모의계좌는 **별도의 전용 가상계좌**로 준비하세요. 120분 경과/정규장 마감 15분 전 종료 시 해당 계좌의 모든 주문을 취소하고 모든 포지션을 청산하도록 호출합니다. 주문 거절·미체결·서버/네트워크 장애를 별도로 감시해야 합니다.
- 브래킷 손절·익절가는 **제출 시점 종가 기준**이고 실제 매수 체결가와 다를 수 있습니다. 거래 체결 재조회/재호가/잔고/일간손실 복구/부분체결/거래정지/장 장애/서킷브레이커를 모두 안전하게 처리하는 **상용 실거래 봇은 아닙니다**. `paper_state.json`은 모의매매 진행 상태이며 프로그램을 재시작할 때 관리하세요.
- 코드로 계속 동작시키려면 사용자 **자신의 컴퓨터에서 직접 실행**해야 합니다. ChatGPT가 백그라운드에서 거래하지 않습니다.

## 6. 테스트

```bash
pytest -q
```

## 실전 이전 체크리스트

- 과거 당시의 실제 급등주 전체 후보 집합 복원 (생존편향 제거)
- 최소 6~12개월 이상의 상이한 장세와 상장폐지 종목 포함
- 날짜 기반 워크포워드 + 보지 않은 최종 홀드아웃
- 매수/매도 **실제 호가 자료로** 스프레드·수수료·슬리피지·거래정지·갭 위험 모델링
- 일간 손실 제한, 주문/체결 상태 대조, 네트워크 실패 시 신규주문 차단, 장종료 강제청산 감시
- 미국 계좌의 PDT/새 일중증거금 규정 및 현금계좌 T+1 결제 제한을 **사용 증권사에 확인**
- 한국 거주자의 실거래 계좌 지원/해외주식 API 가능 여부는 **계좌/국가에 따라 다름**

## 공식 참고자료

- Alpaca market data feed: https://docs.alpaca.markets/us/v1.1/docs/about-market-data-api
- Alpaca screener: https://alpaca.markets/sdks/python/api_reference/data/stock/screener.html
- Alpaca API/orders: https://docs.alpaca.markets/us/docs/working-with-orders
- FINRA margin transition: https://www.investor.gov/introduction-investing/investing-basics/glossary/pattern-day-trader
- T+1 settlement: https://www.investor.gov/introduction-investing/investing-basics/glossary/settling-securities-transactions-t1
