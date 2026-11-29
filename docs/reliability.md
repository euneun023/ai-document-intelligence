# Reliability

## AI 작업
| 실패 | 동작 | 근거 |
|---|---|---|
| 호출 중 프로세스 종료 | 재시작 시 HOLD(중복 호출 없음) | `test_crash_after_intent_holds_instead_of_retrying` |
| 백엔드 예외(타임아웃 등) | HOLD + `usage_uncertain` | `test_resume_skips_completed_stages` |
| 운영자가 결과를 확신 못함 | `recover` 거부 | `test_uncertain_recovery_is_refused` |
| 예산 초과 | 다음 유료 단계 전에 HOLD | `test_budget_cap_holds_before_next_paid_stage` |
| 체크포인트 파일 변조 | 재개 시 HOLD | `test_tampered_checkpoint_holds` |
| 입력(프롬프트/코퍼스) 변경 | 기존 실행 디렉터리 재사용 거부 | `test_changed_inputs_refuse_old_run_dir` |
| 레지스트리 동시 쓰기/이력 변조 | `expected_head` 불일치 거부, 체인 검증 실패 | `RegistryTest` |

모든 상태 파일은 temp 파일 → fsync → rename으로 원자적으로 기록합니다.

## 웹 배포 (실제 프로젝트, 코드 기준)
- Cloud Run 배포 스크립트는 전환 전 **운영 리비전을 상태 파일에 기록**하고, 롤백 시 상태 파일이 없거나 `switching` 상태/손상이면 HOLD.
- QA 프리뷰 리비전을 0% 트래픽으로 배포 → 검증 → 승격(promote)하는 흐름. gcloud/curl/git을 Mock으로 대체한 셸 테스트 포함.
- 백업: 운영 리비전 소스와 Git 번들을 별도 private 저장소에 보관하고 복구 절차를 문서화. **DB 백업·복구 리허설 기록은 확인하지 못함.**
