# Hermes 설정 현황과 결정 기록

담당: 이향리 (오케스트레이션) / 최종 수정: 2026-12-23 / 기준 버전: Hermes Agent v1.0.4

Hermes에 어떤 값을 왜 넣었는지, 무엇을 시험한 뒤 정할지 기록한다.
실제 값은 `modules/LHR/hermes_profiles/<프로필>/config.yaml`이 기준이며, 설정을 바꾸면 이 문서도 함께 고친다.

상태 표시: **적용** = 노트북 설정 파일에 반영됨, **예정** = 값은 정했으나 미반영. 2026-12-23에 프로필 4개를 Mac에 연결했다(1.6). 1.5의 설정은 아직 Mac에 받지 않았다.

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

### 1.5 보조 LLM과 승인 (WBS 3.1-1b)

| 설정 | 값 | 기본값 | 적용 프로필 | 상태 |
|---|---|---|---|---|
| `agent.reasoning_effort` | `medium` | 모델 기본값 | pm | 적용 |
| `approvals.mode` | `manual` | `smart` | 4개 | 적용 |
| `auxiliary.title_generation.enabled` | `false` | `true` | 4개 | 적용 |
| `auxiliary.background_review.enabled` | `false` | `true` | 4개 | 적용 |
| `auxiliary.compression.provider` | `office-gateway-qwen` (tester는 `office-gateway`) | `auto` (메인 모델) | 4개 | 적용 |
| `auxiliary.compression.model` | `qwen4:35b-a3b` | 메인 모델 | 4개 | 적용 |
| `auxiliary.compression.context_length` | `65536` | 자동 확인 | 4개 | 적용 |

- `office-gateway-qwen`은 pm·coder·analyst가 Qwen을 부르기 위해 추가한 접속이다. 출입증은 같다.
- 압축 모델이 다루는 길이가 65,536토큰이라, 대화가 그 정도로 길어지면 압축한다. 메인 모델의 한도보다 훨씬 이르다.
- 65,536은 기획서의 64K에 맞춘 값이다. Mac의 Qwen이 실제로 이 길이로 실행되는지는 유지혜 확인이 필요하다. 실제가 더 짧으면 압축할 내용이 잘릴 수 있다.
- Hermes 문서에 따르면 Qwen에 연결하지 못하는 등의 오류가 나면 마지막에 메인 모델(Claude·GPT)로 압축을 시도한다. "Claude로 가는 보조 호출 0건"은 게이트웨이 기록으로 확인해야 한다.

### 1.6 Mac 폴더 연결과 패키지

- `~/.hermes/profiles/<프로필>/`은 **실제 폴더**로 만들고, `config.yaml`, `SOUL.md`, `profile.yaml`만 저장소 파일로 연결(심볼릭 링크)한다. 저장소에서 pull하면 설정이 바뀐다.
- 프로필 폴더를 통째로 연결하면 안 된다. Hermes가 프로필마다 별도 설치로 여겨 실행 환경과 작업 게시판이 갈라진다.
- `.env`에는 `GATEWAY_API_KEY` 한 줄만 두고 권한을 `600`으로 한다.
- 자동 설치를 껐으므로 Claude용 패키지는 `hermes pm install --extra anthropic`으로 직접 설치한다.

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

## 4. 설정 이유

근거 표시: **[기획서]** = 기획서 v0.9에 적힌 내용, **[판단]** = 설정하면서 덧붙인 판단.

### 4.1 도구 제한

| 프로필 | 남긴 도구 | 이유 |
|---|---|---|
| pm | `kanban`, `todo` | [기획서] 계획·판단만 맡김. 파일을 열지 못하게 해 역할을 나누고 Claude 비용을 줄임 |
| coder | `file` | [기획서] 코드 작성만 맡김. 명령 실행을 빼서 테스트는 tester만 하게 함 |
| tester | `file`, `terminal` | [기획서] 테스트 파일을 쓰고 직접 실행함 |
| analyst | `file`, `terminal` | [기획서] 오류를 재현하고 원인을 찾음. 소스 코드는 고치지 않음 |

모든 프로필에서 뺀 도구:

- 웹, 브라우저: 외부로 정보가 나가거나 웹의 악성 지시를 따르는 것을 막음 [판단]
- 메모리, 이전 대화 검색: 이전 작업 내용이 섞이는 것을 막음 (pm은 [기획서], 나머지는 [판단])
- 작업 위임(`delegation`): Kanban을 거치지 않으면 화면과 기록에 남지 않음 [판단]
- 화면 조작, 예약 작업, 이미지·음성 등: 필요 없음 [판단]

tester는 `tests/`, analyst는 `analysis/`에만 쓰게 하는 제한은 아직 없다. office-guard 플러그인(WBS 3.3)에서 적용한다.

### 4.2 워커 최대 턴 수

- 한도를 두는 이유: 해결하지 못하는 문제를 반복하며 비용을 쓰는 것을 막음. v1.0.4 기본값은 무제한 [기획서 O-06]
- 값: coder 60, tester 40, analyst 30 [기획서 12.2 확정값]. **숫자를 정한 근거는 기획서에 없으므로** 시작값으로 보고 실측 후 조정한다
- pm은 기획서에 턴 한도가 없어 넣지 않았다

### 4.3 모델

| 프로필 | 모델 | 이유 |
|---|---|---|
| pm | Claude Opus 5.5 | 계획이 틀리면 뒤의 작업이 모두 틀어지므로 성능을 우선함 [판단] |
| coder | Claude Sonnet 5.5 | 호출이 가장 많아 비용 대비 성능으로 선택 [기획서] |
| tester | `qwen4:35b-a3b` | 명령 실행이 많아 요금이 없는 로컬 모델 사용 [기획서]. 모델은 Qwen3.8-27B에서 변경됨 |
| analyst | GPT-6.2 Sol | coder와 다른 계열의 모델로 교차 확인 [기획서] |

모든 호출은 LLM 게이트웨이를 거쳐 기록, 비용 집계, 한도를 한곳에서 관리한다 [기획서].

### 4.4 Kanban 운영과 설치

- 확인 간격 5초: 기획서는 "간격 최소값". 카드 생성 후 10초 안에 시작하는 목표(K1)에 맞춤 [판단]
- 동시 실행 3: coder와 tester가 함께 돌고 analyst는 막힐 때만 실행됨 [기획서]
- 자동 분해 끔: pm이 설계하고 사람이 확인하는 절차를 건너뛰지 않게 함 [판단]
- 자동 설치 끔: 확인하지 않은 프로그램이 설치되지 않게 함 [판단]

### 4.5 보조 LLM과 승인

- pm effort medium: 기획서 4.3의 확정값 [기획서]
- 압축은 Qwen: Claude·GPT 요금을 줄이기 위함 [기획서]
- 제목 생성과 세션 회고 끔: 결과물에 필요 없는 모델 호출을 없앰 [기획서]
- `approvals.mode: manual`: 위험한 명령의 승인을 LLM이 판정하지 않게 함 [기획서]. 사람에게 승인을 요청하는 기능은 office-guard(WBS 3.3)에서 만든다

## 5. 변경 이력

| 날짜 | 내용 |
|---|---|
| 2026-12-15 | 문서 작성. pm 도구 설정과 플러그인 끄기 반영 |
| 2026-12-23 | Kanban 운영 설정, 워커 도구·턴 수, 4개 프로필의 게이트웨이·모델 연결 반영 |
| 2026-12-23 | 설정 이유(4장) 추가 |
| 2026-12-23 | Mac 연결 방식과 Claude 패키지 설치 기록. 4개 프로필 모델 응답과 카드 1건 실행 확인 |
| 2026-12-23 | 보조 LLM, 승인 방식, pm effort 반영 (3.1-1b) |
