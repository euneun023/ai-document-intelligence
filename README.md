# AI Document Intelligence Platform — Showcase

> 문서(구절) 단위 데이터를 대상으로 **독립된 두 번의 LLM 검색(A·B) → 병합·검증(C) → 사람 검수 → 게시**로 이어지는
> 문서 간 연관성 분석 파이프라인과, 그 결과를 제공하는 **Next.js + Supabase 웹서비스**를 엔지니어링 관점에서 정리한 공개용 저장소입니다.

**실제 프로젝트**: 한국어 성경 읽기 웹서비스(운영 중)와, 구절 간 관련성("연결된 말씀")을 AI로 찾고 검증하는 오프라인 파이프라인(파일럿).
이 저장소에는 **성경 본문, 번역본, 난외주, 사용자 데이터, 원본 프롬프트, 실행 세션 기록이 포함되지 않습니다.**
대신 직접 작성한 일반 운영 문서 16건(`sample_data/corpus.jsonl`)과, 실행 오케스트레이션 설계를 **새로 구현한 독립 데모 코드**로 동작을 보여 줍니다.
실제 A/B/C 프롬프트, 검색·병합 판단 로직, 관련 구절 선정 기준, 파일럿 결과와 연구 수치, 실제 파이프라인 실행 절차는 **공개하지 않습니다.**

- **기간**: 웹서비스 2026.07 ~ 현재(운영 중) · AI 파이프라인 파일럿 2026.10 ~ 2026.11
- **담당**: 웹서비스 개발·배포·운영, AI 검색·검증 파이프라인 설계와 파일럿 실행, 이 공개용 데모 작성
- **개발 방식**: AI 코딩 도구(Claude Code, Codex)를 활용해 구현했고, 파이프라인 규칙 설계·검증 기준·운영 판단은 직접 수행

## 핵심 역량과 검증된 결과

| 핵심 역량 | 이 저장소의 근거 |
|---|---|
| AI 작업 오케스트레이션 — 체크포인트, 중단 후 재개, 중복 호출 방지(at-most-once) | [`pipeline/runner.py`](pipeline/runner.py), 테스트 7건 |
| AI 비용 통제 — 단계별 토큰·비용 상한, 초과 시 다음 유료 호출 전에 HOLD | `Budget`, `test_budget_cap_holds_before_next_paid_stage` |
| 결과 무결성 — 입력 해시 고정, 결과 해시 검증, append-only 해시 체인 레지스트리 | [`pipeline/registry.py`](pipeline/registry.py), [`pipeline/corpus.py`](pipeline/corpus.py) |
| Human-in-the-loop — AI는 제안만, 승인·게시는 reviewer만 | [`pipeline/review.py`](pipeline/review.py), [`sql/schema.sql`](sql/schema.sql) |
| DB 접근 제어 — RLS + 상태 전이 트리거 | [`sql/test_rls.sql`](sql/test_rls.sql) (PostgreSQL 16에서 6개 검증 통과) |

## 대표 설계 사례 — 유료 LLM 호출이 중간에 끊겼을 때 중복 실행 막기

장시간 LLM 작업은 연결이 끊기면 "호출이 실제로 됐는지"를 알 수 없습니다. 자동으로 재시도하면 같은 작업에 두 번 과금되고 결과도 중복됩니다. 그래서 호출 **직전**에 시도 기록을 디스크에 확정하고, 다시 시작했을 때 기록만 있고 결과가 없으면 재시도하지 않고 **HOLD**로 멈추게 했습니다. 재시도는 운영자가 "부작용 없이 실패했다"를 확인한 경우에만 기록을 남기고 허용합니다. 7개 실패 시나리오를 테스트로 재현했습니다.

[이 설계 자세히 보기 →](docs/engineering-decisions.md#2-at-most-once-호출과-hold)

[전체 실패 처리 시나리오 보기 →](docs/reliability.md#ai-작업) — 예산 초과, 체크포인트 변조, 입력 변경, 레지스트리 동시 쓰기 등

## 1. 아키텍처

```mermaid
flowchart LR
  subgraph Web[웹서비스 · 운영 중]
    U[사용자] --> N[Next.js 16 App Router<br/>Cloud Run]
    A[관리자 editor/reviewer] --> N
    N -->|anon key + 사용자 JWT, RLS| S[(Supabase PostgreSQL)]
    N -->|Google OAuth| SA[Supabase Auth]
  end
  subgraph AI[AI 파이프라인 · 오프라인 파일럿]
    T[대상 문서 단위] --> RA[Search A<br/>독립 LLM 검색]
    T --> RB[Search B<br/>독립 LLM 검색]
    RA --> C[Merge C<br/>병합·근거 대조]
    RB --> C
    C --> H{사람 검수<br/>단계에서 정지}
  end
  H -.->|현재: 관리자 화면에서 수동 등록| S
  G[(Gold: 과거 사람 검수 결과)] -.->|로컬에서만 재현율 평가| C
```

- **현재 구현의 경계**: 웹서비스는 `verse_relations`(관련 구절) 테이블을 읽어 보여주지만, AI 파이프라인 결과를 자동으로 적재하는 연결은 **없습니다**. 운영 화면 코드에도 "AI 파이프라인이 아직 미완성이라 결과가 비어 있을 수 있다"고 명시되어 있습니다. 승인된 관계는 관리자 화면에서 등록합니다.
- **실행 환경 분리**: 웹은 GCP Cloud Run + Supabase, AI 실행은 별도 클라우드 작업 공간(ChatGPT Plus의 Codex Cloud)에서 단계마다 **새 작업**으로 실행해 A와 B가 서로의 결과를 볼 수 없게 했습니다.

## 2. 작업 상태 전이

```mermaid
stateDiagram-v2
  [*] --> RUNNING
  RUNNING --> RUNNING: 단계 완료(A→B→C), 체크포인트 저장
  RUNNING --> HOLD: 결과 불확실한 이전 시도 / 예외 / 예산 초과 / 체크포인트 변조
  RUNNING --> ERROR: 백엔드가 확정 실패 보고
  RUNNING --> REVIEW_REQUIRED: A·B·C 모두 PASS
  HOLD --> RUNNING: recover() — 운영자 식별 + "부작용 없이 실패" 확인 시에만
  REVIEW_REQUIRED --> [*]: 항목별 사람 검수
```

검수 항목 상태: `proposed → approved | rejected → published` (reviewer만 전이, 모든 결정에 행위자 ID 기록)

## 3. 왜 이렇게 만들었나 (요약)

| 문제 | 결정 | 트레이드오프 |
|---|---|---|
| LLM 호출이 중간에 끊기면 "호출이 됐는지" 알 수 없음 → 자동 재시도는 이중 과금·중복 결과 위험 | 호출 **직전**에 시도 기록을 fsync. 재시작 시 기록만 있고 결과가 없으면 HOLD | 사람이 개입해야 해서 처리량이 낮음. 대신 비용과 결과 출처가 명확 |
| 한 번의 LLM 검색은 누락이 생김 | 서로의 결과를 보지 않는 **독립 검색 2회 + 출처를 보존한 병합** | 호출 비용 2배 이상, 병합 결과의 최종 판단은 사람 검수 |
| 긴 프롬프트(수천 줄)가 잘리거나 요약된 채 실행될 위험 | 원본 SHA256 고정, 청크 단위 전달, 누락·잘림 감지 시 HOLD | 준비 절차가 무겁다 |
| API 종량 과금 비용 | 파일럿은 정액 구독(ChatGPT Plus Codex Cloud)의 포함 사용량으로 실행하고 사용량을 기록 | 처리량·자동화 한계, 재현성(모델·환경 차이) 보장 없음 |
| AI가 사실과 다른 관계를 만들 수 있음 | AI는 `proposed`만 생성, 게시는 reviewer만 | 사람 검수가 병목 |

상세: [docs/engineering-decisions.md](docs/engineering-decisions.md)

## 4. 기능 상태

| 구분 | 항목 | 상태 |
|---|---|---|
| 웹 | 본문 읽기, 장절/단어/문구 검색(66권 약어 파싱, 서버 페이지네이션) | 운영 중 |
| 웹 | Google OAuth 로그인, 사용자 메모·북마크·형광펜(RLS로 본인 행만) | 운영 중 |
| 웹 | 관리자 난외주 검수 워크플로(다단계 상태, editor/reviewer, 작업 기록) | 운영 중 |
| 웹 | 브라우저 내 OCR(Tesseract.js, 외부 유료 API 없음)로 종이 성경 형광펜 구절 인식 | 구현·자체 샘플 3종 검증 |
| 웹 | Cloud Run 배포 스크립트(운영 리비전 기록, 롤백 대상 검증, 상태 파일 손상 시 HOLD) + Mock 테스트 | 구현·Mock 테스트 |
| AI | Search A·B 독립 실행, Merge C 병합 | **단일 대상 파일럿** 완주(A·B 결과가 해시 검증을 거쳐 C 입력으로 보존됨, 결과 수치 비공개) |
| AI | 체크포인트 러너, 예산 상한, 무결성 도구 | 구현·오프라인 테스트(일부는 비공개 입력 필요) |
| AI | 웹서비스 자동 연동, 다수 대상 일괄 처리 | **미구현** |
| 미사용 | RAG, Vector DB, 임베딩 검색 | **사용하지 않음** (원문 리터럴 검색 + LLM 판단) |

## 5. 데모 실행 (외부 호출 없음, 의존성 없음)

```bash
python3 -m unittest discover -s tests -t .      # 17 tests
python3 -m pipeline.demo --run-dir /tmp/adi-demo
# {"status": "REVIEW_REQUIRED", "calls": 3, ...}
# {"registry_head": "...", "published": ["REL-1:1", "SEC-1:3"]}

# DB 권한 모델 (빈 PostgreSQL 16 데이터베이스에서)
psql -v ON_ERROR_STOP=1 -d <throwaway_db> -f sql/schema.sql -f sql/test_rls.sql
```

데모의 A/B/C는 LLM 대신 실제 판단 로직과 무관한 결정적 함수(키워드 검색, 출처 병합)입니다. 오케스트레이션·무결성·검수 로직을 검증하기 위한 것이며 **검색 품질이나 실제 파이프라인을 재현하지 않습니다.**

## 6. 실제 프로젝트와 이 데모의 차이

[docs/demo-vs-production.md](docs/demo-vs-production.md)

## 7. 한계와 다음 단계

- AI 결과 → 웹 DB 적재 경로(검수 완료 항목만, 출처·승인자 포함) 구현
- 다수 대상 처리와 결과 재현성(같은 입력 반복 시 결과 변동) 측정 — 미측정
- 웹 단일 리전 구성의 백업·복구 리허설 정례화

## 상세 문서

| 문서 | 볼 수 있는 내용 |
|---|---|
| [아키텍처](docs/architecture.md) | 웹서비스·AI 파이프라인 구성, 단계 격리 |
| [기술 선택 이유 및 대안 비교](docs/engineering-decisions.md) | 이중 검색, at-most-once, 해시 고정, 정액 구독 실행, DB 검수 규칙 |
| [실패 처리와 안정성](docs/reliability.md) | 실패 유형별 동작과 근거 테스트, 웹 배포 롤백 |
| [보안](docs/security.md) · [비용](docs/cost-optimization.md) | 접근 제어, AI 실행 격리, 비용 통제 |
| [검증 결과](docs/validation.md) · [데모와 실제 프로젝트의 차이](docs/demo-vs-production.md) | 실행한 테스트, 미실행 항목, 공개 범위 |

## 공개 범위

- **포함**: AI 워크플로 설계(체크포인트, 실행 재개, 중복 호출 방지, 비용 상한, 사람 검수), 대안 비교와 트레이드오프, 검증 방법, 일반 문서를 쓰는 독립 데모
- **제외**: 실제 A/B/C 프롬프트, 검색·병합 판단 로직, 관련 구절 선정 기준, 파일럿 결과·재현율 등 연구 수치, 실제 파이프라인 코드와 실행 절차, 성경 본문·번역본·난외주·사용자 데이터, 공동 작업자가 작성한 코드·실험 자료, 운영 서비스의 보안 구조

## 저작권 및 이용 안내

© 2026 euneun023. 이 저장소의 문서와 데모 코드는 취업용 포트폴리오로 본인이 작성했습니다(AI 코딩 도구 활용).
오픈소스 프로젝트가 아니며 별도 라이선스를 부여하지 않습니다. 채용 검토를 위한 열람과 GitHub 이용약관이 허용하는 범위 외의 복제·수정·배포·상업적 이용은 허락하지 않습니다.
