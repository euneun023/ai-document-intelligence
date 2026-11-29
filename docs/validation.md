# Validation

| 검증 | 결과 | 비고 |
|---|---|---|
| 데모 단위 테스트 `python3 -m unittest discover -s tests -t .` | 17 passed | 외부 호출 없음 |
| 데모 end-to-end | `REVIEW_REQUIRED` → 검수 후 2건 게시 | 결정적 백엔드 |
| `sql/test_rls.sql` (PostgreSQL 16.15) | 6/6 PASS | editor 게시 차단, anon 초안 비노출, reviewer 스탬프, 활동 기록 |
| RLS-only 대조 | editor가 `published` 설정 가능 | 트리거가 필요한 이유를 보여 주는 대조군 |
| 원본 실행기 안전장치 테스트(비공개 저장소) | 10 passed | 실제 모델 호출 없음 |
| 실제 AI 검색 품질(재현율) | **비공개·다수 대상 미측정** | 단일 대상 파일럿만 존재 |
