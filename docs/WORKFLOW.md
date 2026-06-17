# 자동 코인매매 시스템 개발 워크플로우

이 문서는 이 레포의 기본 작업 방식이다. 목표는 전략 개발 속도를 유지하면서
실계좌 손실, credential 노출, 검증되지 않은 자동 주문을 막는 것이다.

## 현재 상태

- 레포는 자동화 템플릿으로 초기화되었다.
- 애플리케이션 코드는 아직 없다.
- 기본 구현 스택은 Python으로 가정한다.
- 실거래는 기본 non-goal이며, 백테스트와 모의거래 검증 후 별도 승인으로만
  승격한다.
- Phase 1 기준 문서는 `docs/phase-1-development.md`,
  `docs/phase-1-prd.md`, `docs/phase-1-test-spec.md`,
  `docs/phase-1-baseline.md`다.

## 우선순위

1. 안전한 로컬 개발 기준
2. 시장 데이터와 백테스트 재현성
3. 모의거래와 리스크 제한
4. 관측성, incident handling, kill switch
5. 실거래 승격 절차

## Phase 1 목표

Phase 1의 도착지는 **재현 가능한 로컬 백테스트**다.

기준:

- 실행 위치: 개인 로컬 PC
- 언어/테스트: Python + pytest
- 데이터: deterministic dummy 1분봉 OHLCV 데이터
- 핵심 산출물: 1분봉 data contract, validator, dummy data generator, 단순
  전략, backtest 실행 흐름, 최소 report
- 제외: 거래소 API 실호출, 실계좌, paper/live trading, production 배포,
  수익성 증명

거래소 API 문서는 `references/api/`에 보관한다. 구현이 의존하는 계약은
문서/설정/코드/테스트로 승격한 뒤 사용한다. credential 값은 저장하지 않는다.

## 실행 모드

- `backtest`: 과거 데이터로 전략을 검증한다. 기본 모드다.
- `paper`: 실시간 또는 준실시간 데이터로 주문 전송 없이 모의 체결한다.
- `live-readonly`: 실계좌/거래소에서 read-only 조회만 한다.
- `live-trading`: 실제 주문을 전송한다. 기본적으로 금지되어 있으며 별도
  승인과 설정, 검증 증거가 필요하다.

모든 구현은 `live-trading`이 명시적으로 켜지지 않으면 주문을 보낼 수 없는
구조여야 한다.

## 기능 개발 절차

1. 요구사항을 한 문장으로 고정한다.
2. 대상 모드를 정한다: `backtest`, `paper`, `live-readonly`, `live-trading`.
3. 데이터 출처, 심볼, 타임프레임, 수수료, 슬리피지, 시간대, 랜덤 시드를
   기록한다.
4. 리스크 한도를 정한다: 주문 금액, 포지션 크기, 일 손실, 최대 주문 수,
   cooldown, kill switch.
5. 테스트 또는 smoke check를 먼저 정한다.
6. 작은 구현을 한다.
7. `./scripts/verify.sh`를 실행한다. 같은 검증/실패가 2회 이상 반복되면 맹목
   재시도 대신, 활성 계획 문서(`docs/`의 plan 또는 `plans/*.md`의
   `## Tried & Failed`, 없으면 신설)에 3줄(시도 / 실패 원인 / 다음 가설·회피규칙)을
   적고 다음 시도 전에 읽는다. 동일 실패의 미세변형 반복(thrashing)을 막는
   intra-session 리플렉션이다.
8. 주문/보안/데이터/배포/관측성 변경이면 `./scripts/review-gate.sh`를
   실행한다.
   - 리뷰에서 finding이 나오면 전체 게이트를 새로 돌리지 말고, 승인된 finding
     scope에 한정한 targeted revision task로만 수정한다(`REVIEW_TARGETED_RECHECK`
     기본 1). 변경 파일이 그 scope를 벗어나면(`REVIEW_TARGETED_RECHECK_SCOPE_OK=0`)
     전체 게이트 또는 수동 검토로 fail-closed한다.
   - 이미 개별 승인된 task diff를 2개 이상 합쳐 한 커밋으로 올릴 때는
     `REVIEW_INTEGRATION_ONLY=1`로 cross-task 상호작용만 보는 light 패스를 돌린다
     (리뷰어 패널·trust 로직 불변, provenance exact-match skip 억제).
   - 반복 루프 리뷰는 `REVIEW_CONTEXT_DETAIL=light`로 가볍게 돌리되, PR/병합 직전
     결정 게이트에서는 `REVIEW_DECISION_GATE=1`로 전체 만장일치 패널을 강제한다
     (provenance skip·targeted recheck·integration-only이 모두 꺼지고 context=full).

## 데이터 기준

- raw market data, normalized data, backtest result, trade journal은 구분한다.
- 데이터 출처와 수집 시각을 기록한다.
- 누락 candle, 중복 candle, out-of-order timestamp, timezone mismatch,
  stale data는 실패 경로로 테스트한다.
- 코인 시장은 24시간 거래를 기본 가정하되, 거래소별 maintenance window,
  symbol status, funding/settlement 같은 중단 요인을 명시한다.
- 실계좌 잔고와 주문 응답 원문은 secret-sensitive로 취급한다.
- destructive data 작업은 명시 승인 전에는 실행하지 않는다.

## 필수 운영 입력 원칙

운영형 명령은 best-effort로 계속 진행하지 않는다. 필수 입력이 누락, stale,
incomplete, degraded, contract-invalid이면 downstream 실행을 막고 blocker
status를 남긴다.

대상 입력:

- market data freshness
- OHLCV schema contract
- exchange API payload contract
- symbol universe and status
- fee/slippage/funding assumptions
- blacklist/news/risk-defense input
- readiness signal

analysis-only 실행은 예외적으로 낮은 threshold나 fixture를 쓸 수 있다. 단,
그 결과는 operational readiness나 field-start 승인 근거가 아니다.

## 보안 기준

- `.env`, API key, secret, account id는 커밋하지 않는다.
- 로그에는 credential, signature, Authorization header, 주문 원문 전체,
  계좌 원문 응답을 남기지 않는다.
- 설정 예시는 `.env.example`처럼 값이 비어 있거나 fake 값만 허용한다.
- credential이 없으면 read-only/paper 기능도 fail-closed 또는 mock path로
  돌아가야 한다.

## 주문 안전 기준

실주문 기능은 다음 조건을 모두 만족해야 한다.

- `live-trading` 명시 설정
- 거래소, 계정, 심볼 allowlist
- max order notional, max daily loss, max open position, max orders per period
- dry-run 결과와 주문 파라미터 검증
- idempotency 또는 duplicate-order 방지
- cancel/kill switch
- 오류 시 자동 재시도 제한
- 주문 전송 전 최종 로그가 credential 없이 사람이 검토 가능

이 조건 중 하나라도 빠지면 주문 실행 경로는 fail-closed다.

## 관측성과 Incident Ops

- 서비스형 구성은 health/readiness check를 제공한다.
- 주요 이벤트는 structured log로 남긴다: mode, symbol, timeframe, strategy,
  decision, risk decision, order intent id, result.
- secret과 계좌 원문은 redaction한다.
- dry-run/paper/live 감시 중 이상이 있으면 `docs/INCIDENT_OPS.md`의 action
  class를 사용한다.
- 기본 보고 주기: heartbeat 15분, quiet 60분, active incident 즉시.

## 배포 기준

초기에는 local-only다. Docker, systemd, cloud, CI/CD, production 배포는
사용자가 요청할 때만 추가한다. 배포 작업이 생기면 다음을 문서화한다.

- artifact
- start/stop command
- health check
- required environment variables
- rollback path
- production impact

## 검증 명령

기본 명령은 다음 하나다.

```bash
./scripts/verify.sh
```

검증 스크립트는 현재 파일 구조에 맞춰 자동으로 가능한 검사만 수행한다.
프로젝트 코드가 추가되면 테스트, lint, typecheck, build, smoke check를
`verify.sh`에 먼저 연결한다.

커밋 후보나 위험 변경은 다음을 추가로 실행한다.

```bash
./scripts/review-gate.sh
```

현재 온보딩 단계의 `verify.sh`는 다음을 확인한다.

- automation baseline 상태
- phase-1 지침 문서 존재와 핵심 anchor
- secret-like 파일 guard
- Python syntax
- tests 디렉터리가 있을 때 pytest
- package/docker 설정이 있을 때 비파괴 검증

## Plan/TODO 정렬

장기 작업은 `docs/` 아래 계획 문서나 TODO source of truth를 둔다. 완료
보고 전에 구현 diff가 승인된 scope, non-goal, success criteria,
verification plan과 맞는지 확인한다. 관련 문서가 없으면 "관련 spec 없음"을
명시한다.

## 질문 기준

작고 되돌릴 수 있는 로컬 작업은 바로 진행한다. 다음은 먼저 확인한다.

- 실거래 또는 실계좌 접근
- credential, 결제, 유료 API
- production 배포
- 데이터 삭제나 migration
- 새 dependency 설치
- 전략의 재무적 의사결정 기준 변경

## 현재 non-goal

- 실거래 자동 주문
- 출금 자동화
- 레버리지/마진 자동 변경
- production 배포
- 웹 UI/대시보드
- 브라우저 매크로, Odoo 연동
