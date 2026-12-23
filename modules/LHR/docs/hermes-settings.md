# Hermes 설정 현황과 결정 기록

담당: 이향리 (오케스트레이션) / 최종 수정: 2026-12-23 / 기준 버전: Hermes Agent v1.0.4

Hermes에 어떤 값을 왜 넣었는지, 무엇을 시험한 뒤 정할지 기록한다.
실제 값은 `modules/LHR/hermes_profiles/<프로필>/config.yaml`이 기준이며, 설정을 바꾸면 이 문서도 함께 고친다.

상태 표시: **적용** = 노트북 설정 파일에 반영됨, **예정** = 값은 정했으나 미반영. Mac에는 아직 아무것도 반영하지 않았다.

## 1. 현재 설정값

### 1.1 공통 (프로필 4개)

| 설정 | 값 | 기본값 | 이유 | 상태 |
|---|---|---|---|---|
| `security.allow_lazy_installs` | `false` | `true` | 플러그인·패키지가 자동으로 설치되지 않게 함 | 적용 |
| `agent.disabled_toolsets` | 1.2 참고 | 없음 | 역할에 필요한 도구만 남김 | 적용 |
| `providers.office-gateway` | 1.4 참고 | 없음 | 모든 모델 호출을 LLM 게이트웨이로 보냄 | 적용 |

### 1.2 프로필별 도구

| 프로필 | 남긴 도구 | 상태 |
|---|---|---|
| pm | `kanban`, `todo` (터미널, API 실행 모두) | 적용 |
| coder | `file` | 적용 |
| tester | `file`, `terminal` | 적용 |
| analyst | `file`, `terminal` | 적용 |

- `terminal`의 실행 위치(Docker)는 아직 정하지 않았다. 정하기 전에는 tester·analyst의 명령이 Mac에서 직접 실행될 수 있다.
- 워커(coder, tester, analyst)는 카드를 받아 실행될 때 Kanban 도구를 자동으로 받는다.
- pm의 기본 플러그인 4개(google, hermes-mobile-app-connector, qqbot, weixin)는 쓰지 않아 껐다. (적용)

### 1.3 Kanban 운영 (pm 프로필)

| 설정 | 값 | 기본값 | 이유 | 상태 |
|---|---|---|---|---|
| `kanban.dispatch_interval_seconds` | `5` | `60` | 카드 생성 후 10초 안에 워커 시작 (K1) | 적용 |
| `kanban.max_in_progress` | `3` | 없음 (Mac에서는 무제한) | 동시에 실행하는 카드 수. 시작값이며 시험 후 조정 | 적용 |
| `kanban.auto_decompose` | `false` | `true` | 작업 분해는 pm이 하고 사람이 설계를 확인함 | 적용 |
| 카드별 `max_runtime_seconds` | `1800` (30분) | 없음 | 전체 설정이 아니라 카드를 만들 때 지정. pm 지시문에서 다룸 | 예정 |
| 워커 `agent.max_turns` | coder 60, tester 40, analyst 30 | 없음 (무제한) | 한 작업에서 모델을 부르는 횟수 한도. 각 워커 프로필에 넣음 | 적용 |

### 1.4 모델 연결

| 프로필 | 주소 | `transport` | 모델 | 상태 |
|---|---|---|---|---|
| pm | `http://127.0.0.1:8765/anthropic` | `anthropic_messages` | `claude-opus-5-5` | 적용 |
| coder | `http://127.0.0.1:8765/anthropic` | `anthropic_messages` | `claude-sonnet-5-5` | 적용 |
| tester | `http://127.0.0.1:8765/qwen/v1` | `chat_completions` | `qwen4:35b-a3b` | 적용 |
| analyst | `http://127.0.0.1:8765/openai/v1` | `codex_responses` | `gpt-6.2-sol` | 적용 |

- 키는 `key_env: GATEWAY_API_KEY`로 **이름만** 적는다. 값은 Mac에만 두고 Git에 올리지 않는다.
- `provider: custom`을 쓰면 analyst의 `codex_responses`가 무시되고 `chat_completions`로 호출된다. 그래서 4개 모두 이름 있는 접속(`office-gateway`)으로 등록한다. (2026-12-15 노트북에서 확인)

## 2. Hermes 자동 동작과 방침

| 자동 동작 | 설정 | 내용 | 방침 |
|---|---|---|---|
| 작업 실행 | `kanban.dispatch_in_gateway: true` | `ready` 카드의 담당 워커를 실행 | 사용 |
| 자동 분해 | `kanban.auto_decompose` | `triage` 카드를 AI가 나눠 담당자까지 배정 | 끔 |
| 실패 시 중단 | `kanban.failure_limit: 2` | 2번 연속 실패하면 `blocked`로 멈춤 | 기본값 유지 |
| 멈춘 작업 회수 | `kanban.dispatch_stale_timeout_seconds: 14400` | 4시간 동안 신호가 없으면 `ready`로 되돌림 | 기본값 유지 |
| 자동 검토 | `kanban.review_dispatch: true` | `review` 칸의 카드를 담당 프로필이 검토하도록 실행 | **시험 후 결정 (T1)** |
| 완료 알림 | `kanban.auto_subscribe_on_create: true` | 카드가 끝나거나 막히면 카드를 만든 에이전트를 다시 깨움 | **시험 후 결정 (T2)** |

## 3. 시험 후 결정할 항목

Mac에서 pm → 카드 1건 → 워커 완료를 시험할 때(WBS 2.2) 함께 확인하고, 결과와 결정을 적는다.

| # | 확인할 것 | 판단 기준 | 결과 | 결정 | 날짜 |
|---|---|---|---|---|---|
| T1 | 워커가 카드를 `review`로 보내는가, 그때 자동 검토가 실행되는가 | 검증은 tester가 하므로 겹치면 `review_dispatch: false` | | | |
| T2 | pm을 API(`/v1/runs`)로 실행해도 완료 알림으로 다시 깨어나는가 | 오피스 서버의 PM 재실행과 겹쳐 두 번 실행되면 `auto_subscribe_on_create: false` | | | |
| T3 | 카드 생성부터 워커 시작까지 걸린 시간 (K1) | 10초 이내. 넘으면 확인 간격을 줄임 | | | |
| T4 | tester 여러 개가 동시에 돌 때 Qwen 응답 속도 | 느려지면 `max_in_progress` 또는 `max_in_progress_per_profile` 조정 (뒤의 값은 모든 프로필에 똑같이 적용됨) | | | |
| T5 | 워커가 `kanban_create`로 카드를 만들 수 있는가 | 소스로는 가능. 지시문에서 금지하고 office-guard 플러그인(WBS 3.3)에서 거부 | | | |

## 4. 변경 이력

| 날짜 | 내용 |
|---|---|
| 2026-12-15 | 문서 작성. pm 도구 설정과 플러그인 끄기 반영 |
| 2026-12-23 | Kanban 운영 설정, 워커 도구·턴 수, 4개 프로필의 게이트웨이·모델 연결 반영 |
