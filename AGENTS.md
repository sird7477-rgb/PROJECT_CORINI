# Agent Instructions

이 저장소는 자동 코인매매 시스템을 만들기 위한 프로젝트다. 기본 목표는
거래 전략을 안전하게 개발, 백테스트, 모의거래, 관측한 뒤 명시 승인된
조건에서만 실거래로 승격할 수 있는 시스템을 구축하는 것이다.

## 최우선 안전 규칙

- 기본 실행 모드는 `backtest` 또는 `paper`다. `live` 주문 실행은 명시적인
  사용자 요청, 별도 설정값, 주문 한도, kill switch, 사전 검증 증거가 모두
  없으면 구현하거나 실행하지 않는다.
- 거래소 API 키, 시크릿, 계좌 식별자, 주문 원문, 잔고 원문, 개인 정보는
  git, 로그, `.omx/`, 리뷰 프롬프트, 스크린샷에 남기지 않는다.
- 주문, 출금, 레버리지, 마진, 실계좌 상태 변경, 배포, 실네트워크 장시간
  감시는 approval-gated 작업이다.
- 외부 API 실패, stale market data, clock drift, rate limit, 잔고 조회 실패,
  전략 신호 불일치, 리스크 한도 초과, 미검증 주문 파라미터는 fail-closed다.
- 수익률 주장보다 재현 가능한 증거를 우선한다. 백테스트 기간, 수수료,
  슬리피지, 데이터 출처, 랜덤 시드, 심볼, 타임프레임을 기록하지 않은 결과는
  완료 증거가 아니다.

## 작업 범위

Allowed:

- 프로젝트 구조, 문서, 검증 스크립트, 로컬 개발 환경 정리
- 시장 데이터 수집/정규화, 백테스트, 모의거래, 전략 평가, 리스크 관리
- 거래소 어댑터의 read-only 기능
- 주문 실행 인터페이스의 fail-closed 설계와 테스트 더블
- 관측성, 알림, incident log, 운영 runbook

Not allowed without explicit approval:

- 실거래 주문 전송 또는 실계좌 상태 변경
- 출금, 레버리지/마진 변경, 자동 재시도 주문, production 배포
- 새 외부 서비스 가입, 유료 API, 새 dependency 설치
- secrets 파일 생성/수정, credential rotation
- 데이터 삭제, DB migration, 대규모 리팩터

## 기술 기본값

현재 레포에는 애플리케이션 코드가 없다. 사용자가 별도 지시하기 전까지
초기 구현은 Python 기반 CLI/service를 기본 가정으로 한다. 새 스택을 도입할
때는 기존 파일과 검증 명령을 먼저 확인하고, 필요성이 명확할 때만 추가한다.

## 현재 Phase

Phase 1의 도착지는 실거래가 아니라 **재현 가능한 로컬 백테스트 기반**이다.

Target:

- Python 기반 자동 코인매매 시스템 foundation
- 개인 로컬 PC 실행
- deterministic dummy 1분봉 OHLCV 데이터
- 표준 1분봉 data contract와 validator
- 최소 하나의 단순 전략이 통과하는 backtest framework
- JSON/CSV/text 형태의 최소 backtest report
- 거래소 API, 실계좌, secret, 실주문 없음

Phase 1은 전략 수익성을 증명하는 단계가 아니다. 미래 전략을 반복적으로
검증할 수 있는 안전한 틀을 만드는 단계다.

## Reference Material Policy

`references/api/`는 업로드되거나 수집된 거래소 API 문서의 보관소다. API
문서는 이 위치에 보존하되, 구현이 의존하는 계약은 먼저 `docs/`, `config/`,
코드, 테스트로 승격한다. API 키, secret, 계좌 식별자, 토큰, 인증서, 실제
주문/잔고 원문은 저장하지 않는다.

## 완료팩 결정

- 적용: `SECURITY_COMPLETION.md` - 거래소 credential과 금융 데이터 보호
- 적용: `DATA_COMPLETION.md` - market data, trade journal, backtest result
- 적용: `OBSERVABILITY_COMPLETION.md` - 장시간 자동화와 incident diagnosis
- 적용: `DEPLOYMENT_COMPLETION.md` - 실운영 승격 전 artifact/start/rollback
- 적용: `PERFORMANCE_COMPLETION.md` - 백테스트/실시간 루프 지연과 처리량
- 보류: `UI_COMPLETION.md` - 운영 대시보드나 웹 UI가 생길 때 적용
- 거절: `.omx/domain-packs/browser-macro`, `.omx/domain-packs/odoo` - 현재
  코인매매 도메인과 직접 관련 없음

## Required Operating Input Contract

운영형 입력은 fail-closed다. market data, exchange API payload, timestamp
freshness, schema contract, symbol universe, blacklist/news/risk-defense 입력,
readiness signal이 missing, stale, incomplete, degraded, contract-invalid 중
하나라도 해당하면 downstream backtest promotion, paper run, field monitoring,
live readiness 판단을 실행하지 않는다.

analysis-only 실행은 좁은 fixture나 낮은 threshold를 사용할 수 있지만,
산출물을 운영 readiness, dry-run 성공, field-start 승인 근거로 표시하면 안
된다.

## 개발 루프

1. 기존 파일과 계획 문서를 먼저 읽는다.
2. 기능을 추가하기 전에 삭제, 설정, 기존 도구, 문서화로 해결 가능한지
   확인한다.
3. 거래/보안/데이터/배포 경계가 있으면 짧은 계획과 검증 기준을 먼저 만든다.
4. 구현은 작게 나누고 테스트 더블, dry-run, paper mode를 우선한다.
5. 변경 후 diff를 확인하고 관련 spec, TODO, runbook과 정렬 여부를 기록한다.
6. `./scripts/verify.sh`를 실행한다.
7. 커밋 후보나 위험도 있는 변경은 `./scripts/review-gate.sh`까지 실행한다.

## Required References

- `docs/WORKFLOW.md`
- `docs/phase-1-development.md`
- `docs/phase-1-prd.md`
- `docs/phase-1-test-spec.md`
- `docs/phase-1-baseline.md`
- `docs/AUTOMATION_OPERATING_POLICY.md`
- `docs/INTERVIEW_PLAN_LAYER.md`
- `docs/INCIDENT_OPS.md`
- `docs/DATA_COMPLETION.md`
- `docs/DEPLOYMENT_COMPLETION.md`
- `docs/OBSERVABILITY_COMPLETION.md`
- `docs/PERFORMANCE_COMPLETION.md`
- `docs/SECURITY_COMPLETION.md`
- `scripts/verify.sh`
- `scripts/review-gate.sh`

## Local Hardware-Aware Parallelism

기본은 solo 또는 1-2개 병렬 lane이다. 로컬 WSL/PC에서 full verify,
review-gate, Docker, 광범위 scan, 여러 subagent를 동시에 쌓지 않는다.
터미널/WSL 불안정이 보이면 checkpoint 후 solo와 좁은 테스트로 줄인다.

## Plan Document Index Policy

multi-document plan은 하나의 index를 둔다. 현재 Phase 1 index는
`docs/phase-1-development.md`다. 상태, blocker, verification, review-gate,
next action, promotion/fallback gate, operating input이 바뀌면 이 문서를
갱신한다. 바뀌지 않았으면 완료 보고에 "index unchanged"와 이유를 적는다.

## 검증 기준

`./scripts/verify.sh`는 최소한 다음을 확인해야 한다.

- 자동화 템플릿 상태
- 문서 예산 및 중복 가드
- Python 파일 syntax
- 존재하는 테스트 실행
- secret-like 파일 또는 credential 노출 방지
- Docker compose/package 설정이 생기면 config/build 수준의 비파괴 검증

프로젝트별 코드가 추가되면 `verify.sh`를 먼저 확장한다. 검증 없이 완료를
주장하지 않는다.

## 리뷰 강도

기본 리뷰 강도는 `strict`다. 금융 자동화, 보안, 데이터, 주문, 배포, 관측성,
검증 스크립트 변경은 커밋 후보마다 `./scripts/verify.sh`와
`./scripts/review-gate.sh`를 실행한다. 문서만 바꾼 경우에도 실거래 안전
규칙을 약화시키는 변경이면 strict로 다룬다.

## 운영 및 Incident Ops

- dry-run/paper/live 감시는 `docs/INCIDENT_OPS.md`를 따른다.
- incident log에는 phase, symbol, timeframe, data source, decision,
  pre/post evidence, action class, next approval boundary를 남긴다.
- 장시간 실행 기본 보고 주기는 heartbeat 15분, quiet 60분, active incident
  즉시 보고다. 사용자가 별도 주기를 정하면 그 값을 따른다.
- 실네트워크 증거가 필요한데 sandbox에서 실패하면 provider 장애로 단정하지
  않고 승인된 real-network path로 1회 재시도한 증거를 요구한다.

## Delegation Recording Protocol

When the leader delegates a unit of code work onto a model-class lane
(`fast_scan`, `low_cost_impl`, `standard_impl`, `frontier_review`), record the
decision via `scripts/record-lane-decision.py` into
`.omx/model-routing/lane-decisions.tsv`. Recording is required whenever a
delegation happens, not a one-time log step. It is observability evidence only:
it never carries completion authority or a reviewer verdict and never replaces
the delegation guardrails or the leader's diff review, per the
`delegation_recording_policy` contract.

## 커밋과 푸시

커밋과 푸시는 사용자가 명시적으로 요청할 때만 한다. 커밋 메시지는 Lore
protocol을 따른다.

## 완료 보고

완료 보고는 쉬운 한국어를 먼저 사용하고 다음을 포함한다.

- 변경 파일
- 요약 diff
- 실행한 검증 명령
- 검증 결과
- review-gate 결과 또는 생략 사유
- 남은 위험, 경고, 다음 작업
