# 평가 화면 자료

상담 화면 왼쪽 메뉴의 **실험 및 평가 결과**가 읽는 집계 파일이에요. 화면은 이 파일만 읽고 MLflow, DB, 모델은 부르지 않아요. 그래서 평가 서버가 꺼져 있어도 볼 수 있고, 배포한 곳에 MLflow 키를 둘 필요가 없어요.

| 파일 | 담는 것 | 만드는 곳 |
|---|---|---|
| `eval_snapshot.json` | MLflow 평가 Run 75개의 집계값과 측정 조건 | MLflow 서버 쪽 내보내기 도구. 받은 그대로 두고 손으로 고치지 않아요 |
| `eval_records.json` | Agent별 시간, 문항이 같은 회차, 계층 조회 전후, 자동 시험, 평가 뒤에 바뀐 코드 | `evaluation/runners/export_dashboard_records.py` |

질문, 정답, 답변, 서버 주소, 키, 파일 경로는 담지 않아요. 시험이 두 파일에 그런 모양이 있는지 확인해요.

## 종합 평가 현황과 추가 항목 (`dialogue_v7`, `tree_rounds`)

**종합 평가 현황**은 최신 v7 전체 평가를 대표로 보이고, `평가 회차`에서 1–27차 트리 평가를 고를 수 있어요. 예전 종합 화면(v4 90문항)은 **이전 평가 (v4 90문항)** 메뉴에 그대로 있어요.

| 항목 | 담는 것 | 원본 |
|---|---|---|
| `dialogue_v7` | v7 A형·B형 지표, 검증용의 유형·난이도별 값 | v7 결과 폴더의 `상담판정.json` |
| `tree_rounds` | 1–27차의 조건과 지표(합계 열), 판정 표 | `evaluation/results/*_트리_N차_*` 의 `요약.md`, `판정.md` |

두 항목은 기존 `groups`·`runs` 와 따로 두며 기존 값은 바꾸지 않아요. v5 확인 후 재판정 결과는 형식이 달라 화면에 넣지 않았어요.

```bash
uv run python -m trade_compliance_assistant.evaluation.runners.add_dialogue_snapshot
```

`eval_snapshot.json` 을 새로 내보내 덮어쓰면 두 항목이 사라지므로 위 명령을 다시 실행해요.

## 갱신 (손으로 할 때만)

예약 작업은 없어요. 새 평가를 MLflow에 등록한 뒤 두 가지를 해요.

1. 새로 내보낸 `eval_snapshot.json` 을 이 폴더에 덮어써요.
2. 저장소 루트에서 보조 집계를 다시 만들어요. MLflow는 읽기만 하고, 서버가 꺼져 있으면 자동 시험은 앞 값을 그대로 둬요.

```bash
uv run python -m trade_compliance_assistant.evaluation.runners.export_dashboard_records
uv run pytest tests/trade_oracle/test_trade_evaluation_view.py -q
```

Agent별 시간은 평가한 PC의 성능 로그에서 읽어요. 로그가 없는 PC에서 돌리면 앞 값을 둬요.

## 화면에서 지키는 것

- 재지 않은 값은 0이 아니라 "측정 안 함"으로 보여요.
- 측정 조건이 다른 두 값은 개선율을 계산하지 않아요.
- 1–10회차는 골든셋 이름이 v1–v3로 다르지만, 문항별 기록에서 번호·질문·정답이 모두 같은 회차만 한 줄로 이어요.
- 정답후보 포함률과 최종 분류 정확도를 나눠 보여요. 지금 방식의 최종 분류 정확도는 아직 재지 않았어요.
- 정확도는 평가한 날의 코드 기준이에요. 그 뒤에 바뀐 코드를 함께 보여 줘요.
