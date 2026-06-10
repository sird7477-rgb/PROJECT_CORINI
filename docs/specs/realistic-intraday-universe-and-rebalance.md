# Realistic Intraday Universe and Rebalance Notes

이 문서는 1분봉 event-driven 백테스트를 계속 검토하기 전에 합의한
유니버스 선정과 리밸런싱 기준을 기록한다.

## 현재 수집 유니버스

현재 250여 개 종목은 실시간 신규 매수 후보 전체가 아니라
**수집/추적 유니버스**다.

- 대상 거래소: Upbit KRW 마켓
- 선정 입력: 일봉 `candle_acc_trade_price`, 즉 일별 거래대금
- 기본 Top-N 설정:
  - `top_n = 50`
  - `lookback_days = 7`
  - `rebalance_days = 1`
- 365일 동안 날짜별 Top 50에 한 번이라도 진입한 종목을 모두 합쳐
  `tracking_universe`를 만든다.
- 현재 카탈로그 기준:
  - 수집 종목: 257
  - full-history 종목: 160
  - history-limited 종목: 97
  - missing 종목: 0

## Entry Universe vs Tracking Universe

Top-N은 신규 진입 가능 종목을 제한하는 기준이다.

- `entry_universe`: 특정 리밸런싱 날짜에 신규 매수가 가능한 Top 50 종목
- `tracking_universe`: 365일 동안 Top 50에 한 번이라도 들어온 모든 종목의
  합집합
- `entry_universe_eligible`: 1분봉 timestamp 기준 신규 매수 허용 플래그
- `held_position_active`: 전략별 현재 보유 포지션 플래그

운영 규칙:

- Top-N 탈락은 신규 매수 금지를 의미한다.
- 이미 보유 중인 종목이 Top-N에서 탈락해도 즉시 강제 청산하지 않는다.
- 보유 포지션은 손절, 익절, max-hold, 정상 청산 조건까지 계속 추적한다.
- 매 시점 신호 평가 대상은 `entry_universe_eligible == true` 종목과
  `held_position_active == true` 종목의 합집합이다.
- 신규 매수는 `entry_universe_eligible == true`일 때만 허용한다.
- 청산/리스크 평가는 `held_position_active == true`이면
  `entry_universe_eligible` 값과 무관하게 항상 수행한다.
- 강제 청산 정책을 쓰려면 별도 정책으로 명시하고 수수료/회전율 영향을
  리포트에 기록해야 한다.

## 리밸런싱 시점

현재 구현/계획 기준 리밸런싱은 **일 단위**다.

어떤 날짜 `D`의 신규 진입 유니버스는 다음 방식으로 결정한다.

```text
D-7 ~ D-1 거래대금 합산
-> D일 entry_universe Top 50 결정
-> D일 신규 매수는 이 50개 종목만 허용
```

중요한 점:

- `D` 당일 데이터는 `D`의 Top-N 선정에 쓰지 않는다.
- UTC 날짜 기준은 Upbit 일봉의 `candle_date_time_utc`에서 가져온다.
- 이 방식은 미래 거래대금을 사용하지 않기 위한 point-in-time 규칙이다.

## Realistic Intraday Lab에 필요한 보강

현재 새 `realistic-intraday-lab`은 1분봉 체결 기준을 새로 적용했지만,
날짜별 `entry_universe` 필터는 아직 강제하지 않는다.

다음 보강이 필요하다.

- `upbit-topn-daily-plan.json`의 `entry_universes`를 로드한다.
- 각 1분봉 timestamp가 속한 날짜의 Top 50만 신규 진입을 허용한다.
- Top 50 밖 종목의 신규 매수 신호는 무시한다.
- 이미 보유 중인 포지션은 Top 50 탈락 후에도 기존 청산 조건까지 추적한다.
- 리포트에는 `entry_universe` 필터 적용 여부, 차단된 신호 수,
  tracking-only 청산 수를 기록한다.

이 보강이 들어가야 유니버스 정책까지 포함한 실전형 백테스트로 볼 수 있다.

## Common Backtester Filters

아래 항목은 전략별 선택사항이 아니라 모든 전략 후보에 공통 적용해야 하는
백테스터 실행 엔진의 필수 필터/조건이다. 이 목록이 구현되기 전 257종목 전체
전략 재산출 결과는 실전형 후보 근거로 인정하지 않는다.

1. `entry_universe_eligible`
   - 매일 09:00 KST 리밸런싱 기준 Top-N 신규 진입 가능 여부
   - `true`일 때만 신규 매수를 허용한다.

2. `held_position_active` / `held_position_tracking`
   - `held_position_active`는 전략별 현재 보유 포지션 여부를 뜻하는
     런타임 플래그다.
   - 이미 보유 중인 종목은 Top-N 탈락과 무관하게 계속 추적한다.
   - 손절, 익절, max-hold, 전략 청산 신호는 항상 평가한다.
   - 포지션이 완전히 닫히면 `held_position_active`는 false가 되며,
     이후 재진입은 다시 `entry_universe_eligible == true`일 때만 가능하다.

3. `tradable_bar`
   - OHLCV, timestamp, source 상태가 정상이어야 한다.
   - stale, incomplete, degraded, contract-invalid 캔들에서는 신규 진입을
     차단한다.

4. `gap_filled_entry_block`
   - gap-filled 캔들에서는 신규 진입을 차단한다.
   - 보유 포지션 청산/리스크 관리는 계속 허용한다.

5. `liquidity_ok`
   - 최근 N분 거래대금이 최소 기준 이상이어야 한다.
   - 저유동 구간의 신규 진입을 차단한다.

6. `spread_proxy_ok`
   - 실제 호가 스프레드가 없으므로 1분봉 proxy를 사용한다.
   - 예: `high-low` 대비 거래대금이 너무 낮은 구간의 신규 진입을 차단한다.

7. `volatility_halt_proxy`
   - 1분 또는 단기 변동폭이 비정상적으로 큰 구간의 신규 진입을 차단한다.
   - 급등/급락 시장가 진입을 방어한다.

8. `cooldown_after_spike`
   - 급등락/이상 변동 직후 일정 시간 신규 진입을 차단한다.
   - 보유 포지션 청산은 차단하지 않는다.

9. `btc_trend_filter`
   - BTC-KRW 추세가 위험 상태면 알트 신규 진입을 제한한다.
   - 단기/중기 수익률 또는 이동평균 기반으로 판단한다.

10. `btc_volatility_filter`
    - BTC-KRW 변동성이 과도하면 알트 신규 진입을 제한한다.

11. `market_breadth_filter`
    - entry universe 또는 KRW 주요 유니버스 중 상승 종목 비율을 본다.
    - breadth가 너무 약하면 신규 진입을 제한한다.

12. `market_volatility_filter`
    - 시장 전체 평균 변동성이 과도한 구간의 신규 진입을 제한한다.

13. `market_regime_filter`
    - 상승, 하락, 횡보, 고변동, 저유동 regime을 분류한다.
    - 전략별 허용 regime과 공통 금지 regime을 적용한다.

14. `session_window_filter`
    - KST 시간대 기반 필터를 적용한다.
    - 예: 리밸런싱 직후, 야간, 새벽 구간 제한 또는 별도 기록.

15. `next_1m_execution`
    - 신호 발생 봉에서 즉시 체결하지 않는다.
    - 다음 1분봉 open 기준으로 체결한다.

16. `fee_slippage_model`
    - 모든 체결에 수수료와 슬리피지를 적용한다.
    - 기본값은 보수적으로 10 bps fee + 10 bps slippage다.

17. `position_risk_limits`
    - 최대 포지션 금액, 전략별/전체 동시 보유 수, 단일 종목 중복 진입 제한,
      최소 현금 잔고 조건을 적용한다.

18. `exit_risk_controls`
    - stop-loss, take-profit, max-hold, trailing stop 또는 전략별 청산 조건을
      적용한다.
    - 보유 종목은 entry flag와 무관하게 항상 평가한다.

19. `blocked_signal_logging`
    - 차단된 모든 매수 신호의 사유를 기록한다.
    - 예: `not_in_entry_universe`, `liquidity_blocked`,
      `btc_risk_blocked`.

20. `readiness_fail_closed`
    - 필수 필터 입력이 missing, stale, incomplete, degraded,
      contract-invalid면 후보 승격을 금지한다.
    - 분석용 실행과 paper 후보 판단을 구분한다.

## Strategy-Specific Filter Layer

전략별 필터는 공통 필터를 통과한 뒤에만 적용되는 2차 조건이다.

- 공통 필터는 모든 전략에 적용되는 안전/현실 조건이다.
- 전략별 필터는 특정 전략의 작동 환경을 더 좁히는 조건이다.
- 전략별 필터는 공통 필터를 완화하거나 override할 수 없다.
- 전략별 필터는 항상 추가 제한만 가능하다.
- 전략별 필터가 없는 후보는 `strategy_filter_applied=false`로 기록하고
  paper 후보 승격 근거로 쓰지 않는다.
- paper 후보로 승격하려면 전략별 필터 정의, threshold, 허용 regime,
  차단 regime이 리포트에 명시되어야 한다.

계산 원칙:

- 공통 필터는 1회 전처리 계산/저장 후 모든 전략 백테스트에서 재사용한다.
- 전략별 필터 판정은 테스트 실행 중 전략 후보 파라미터에 따라 수행한다.
- 다만 전략별 필터에 필요한 공통 피처는 전처리 artifact에 캐시한다.

예시 스키마:

```text
strategy_filter:
- strategy_id
- allowed_market_regimes
- blocked_market_regimes
- min_liquidity_percentile
- max_btc_volatility
- required_btc_trend
- min_market_breadth
- session_allowlist
- session_blocklist
- symbol_specific_constraints
```

최종 실행 구조:

```text
1회 전처리 artifact
= 공통 필터 + 유니버스 플래그 + 공통 피처 캐시

백테스트 반복 실행
= artifact 로드
= 공통 필터 적용
= 전략별 필터/신호를 파라미터별로 판정
```

## Persistence and Review Logs

모든 데이터와 로그는 이후 리뷰, 재현, 재가설에 활용할 수 있도록 저장한다.
단, 거래소 credential, 계좌 정보, 실제 주문/잔고 원문, 개인정보는 저장하지
않는다.

Detailed v1 artifact, threshold, logging, and candidate-promotion rules are
fixed in `docs/specs/realistic-intraday-preprocessing-and-gates-spec.md`. If this
document and the v1 spec conflict, the v1 spec controls implementation details.

저장해야 할 항목:

- 전처리 artifact
  - 공통 필터
  - 유니버스 플래그
  - 공통 피처 캐시
  - 데이터 품질, 결측, gap-filled 정보
- 백테스트 실행 로그
  - 실행 설정
  - 전략 후보 파라미터
  - 사용 데이터 범위
  - 수수료/슬리피지
  - random seed
  - 가능하면 git/worktree 상태
- 신호 로그
  - 발생한 매수/매도 신호
  - 차단된 신호
  - 차단 사유
  - 공통 필터 통과/실패
  - 전략별 필터 통과/실패
- 거래/포지션 로그
  - 체결 시뮬레이션
  - 진입/청산 사유
  - 보유 시간
  - 손익
  - 수수료/슬리피지
  - max adverse/favorable excursion
- 결과 로그
  - equity curve
  - drawdown curve
  - 기간별 성과
  - walk-forward 결과
  - 후보 matrix
  - paper 후보/탈락 후보
  - strategy review queue
- 리뷰용 요약
  - 후보 탈락 사유
  - 필터별 손실 차단/수익 차단 효과
  - 전략 계열별 regime 강점/약점
  - 다음 재가설 포인트

저장 금지 항목:

- API key
- secret
- 계좌 식별자
- 실제 잔고 원문
- 실제 주문 원문
- 개인정보
- 외부 서비스 인증 토큰

원칙:

```text
검증/리뷰/재현에 필요한 것은 저장한다.
실계좌/인증/개인정보는 저장하지 않는다.
```
