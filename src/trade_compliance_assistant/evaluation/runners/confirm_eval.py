"""'확인 필요' 뒤에 설명서를 보고 답하면 판정이 어떻게 바뀌는지 잽니다. 서비스 코드는 바꾸지 않습니다.

흐름: 짧은 첫 질문 → 번호 선택 → 판정(1차) → '맞음'이 아니면 가상 사용자가 설명서(facts)에서 확인해 답함 → 판정(2차)
답변·안전 검사·가상 사용자는 로컬 LLM, 임베딩만 OpenAI (그 밖의 OpenAI 호출은 막음).

실행 위치: 프로젝트 루트
  uv run python -m trade_compliance_assistant.evaluation.runners.confirm_eval --execute
  uv run python -m trade_compliance_assistant.evaluation.runners.confirm_eval --score <원본 기록.jsonl>   # 모델 호출 없음
"""

import argparse                                                        # 실행 인자
import json                                                            # 문항·원본 기록
import os                                                              # 평가 로그 분리
import time                                                            # 차례별 시간
from datetime import datetime                                          # 원본 기록 이름
from pathlib import Path                                               # 파일 경로

from pydantic import BaseModel                                         # 가상 사용자 응답 형식

from common.query_log_config import load_project_environment

from . import openai_guard, tree_eval

PROMPT = """당신은 물품을 가진 사람이고 [설명서]를 갖고 있습니다. 상담원이 [확인할 것]을 말했습니다.
- answer: 확인할 것에 해당하는 내용을 [설명서]에서 찾아 쉬운 말로 적습니다. 설명서에 있는 사실만 적고 짐작하지 않습니다. 품목번호는 적지 않습니다.
- 설명서에 없는 항목은 제목도 적지 않습니다. 해당 내용이 전혀 없으면 빈 글로 둡니다."""


class Reply(BaseModel):
    answer: str


def manual_reply(facts: str, row: dict) -> str:
    from trade_compliance_assistant.simple_project_graph.service.question_analysis_service import ask_structured

    check: str = "\n".join(filter(None, [row.get("reason") or "", *(row.get("asks") or [])]))
    found: Reply | None = ask_structured(None, Reply, PROMPT, f"[설명서]\n{facts}\n\n[확인할 것]\n{check}")
    return " ".join(found.answer.split()) if found else ""


def run_case(case: dict, answer) -> dict:
    question: str = case["first_question"]
    record: dict = {"id": case["id"], "group": case["group"], "picks": [], "error": ""}
    started: float = time.perf_counter()

    try:
        first: dict = dict(answer(question))
        state: dict = first.get("classification") or {}
        chosen: list = tree_eval.selections(state["tree"], state["items"], case["picks"]) if state.get("tree") else []

        for pick, selected in chosen:
            code: str = next((value for value in selected.values() if pick and value.startswith(pick)), next(iter(selected.values())))
            row: dict = {"pick": pick, "selected": selected, "code": code, "steps": []}
            before: dict = first
            said: str = ""

            for _ in range(2):
                result: dict = dict(answer(question, choices=tree_eval.next_choices(before, said, selected)))
                rows: list[dict] = ((result.get("classification") or {}).get("tree") or {}).get("review") or []
                review: dict = next((found for found in rows if found["code"] == code), {})
                row["steps"].append({"said": said, "verdict": review.get("verdict", "검토 없음"), "reason": review.get("reason", ""),
                                     "asks": review.get("asks") or []})

                if review.get("verdict") in ("맞음", None) or not (said := manual_reply(case["facts"], review)):
                    break
                before = result
            record["picks"].append(row)
    except Exception as error:
        record["error"] = f"{type(error).__name__}: {str(error)[:200]}"
    return record | {"seconds": round(time.perf_counter() - started, 1)}


def score(path: Path, version: str) -> list[tuple[str, str]]:
    gold: dict = {row["id"]: row for row in json.loads((tree_eval.DATA / f"트리상담_{version}_정답.json").read_text(encoding="utf-8"))["items"]}
    records: list[dict] = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()[1:]]
    right: list[list[str]] = []
    wrong: list[list[str]] = []

    for record in records:
        for row in record["picks"]:
            verdicts: list[str] = [step["verdict"] for step in row["steps"]]
            (right if row["code"] in gold[record["id"]]["hs10"] else wrong).append(verdicts)
    rate = lambda part, total: f"{part}/{total} ({part / total:.0%})" if total else "-"
    asked: list[list[str]] = [row for row in right if row[0] != "맞음"]
    return [("문항 수", str(len(records))), ("실행 오류", str(sum(bool(row["error"]) for row in records))),
            ("첫 트리에서 정답을 고를 수 있었던 문항", rate(sum(any(row["code"] in gold[r["id"]]["hs10"] for row in r["picks"]) for r in records), len(records))),
            ("정답: 첫 판정이 '맞음'", rate(sum(row[0] == "맞음" for row in right), len(right))),
            ("정답: 확인하고 답한 뒤 '맞음'", rate(sum(row[-1] == "맞음" for row in right), len(right))),
            ("정답: '맞음'이 아니었다가 바뀐 비율", rate(sum(row[-1] == "맞음" for row in asked), len(asked))),
            ("틀린 번호: 첫 판정이 '맞음' (낮을수록 좋음)", rate(sum(row[0] == "맞음" for row in wrong), len(wrong))),
            ("틀린 번호: 답한 뒤 '맞음' (낮을수록 좋음)", rate(sum(row[-1] == "맞음" for row in wrong), len(wrong)))]


def main() -> None:
    parser = argparse.ArgumentParser(description="확인 필요 뒤 재판정 평가")
    parser.add_argument("--execute", action="store_true", help="실제 모델·DB 를 불러 실행")
    parser.add_argument("--version", default="v5")
    parser.add_argument("--ids", help="문항 ID (쉼표)")
    parser.add_argument("--score", type=Path, help="원본 기록 채점만")
    args = parser.parse_args()

    if args.score:
        print("\n".join(f"{name}: {value}" for name, value in score(args.score, args.version)))
        return
    cases: list[dict] = tree_eval.load_cases(args.version, None, args.ids)

    if not args.execute:
        print(f"{len(cases)}문항 미리보기. 실행하려면 --execute")
        return
    load_project_environment()
    run: str = f"{datetime.now():%Y%m%d_%H%M%S}_{os.getpid()}"
    os.environ["TRADE_LOG_SUBDIR"] = f"confirm_eval/{run}"
    openai_guard.install()
    from trade_compliance_assistant.simple_project_graph import llm_provider
    from trade_compliance_assistant.simple_project_graph.controller.trade_graph_controller import answer_trade_graph_question

    llm_provider.answer_llm.set("local")
    llm_provider.guard_llm.set("local")
    tree_eval.block_gold_files()
    raw: Path = tree_eval.RAW.parent / "confirm_eval" / f"{run}.jsonl"
    raw.parent.mkdir(parents=True, exist_ok=True)
    errors: int = 0

    with raw.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps({"settings": {"version": args.version, "llm": "local", "guard": "local"}}, ensure_ascii=False) + "\n")
        for case in cases:
            record: dict = run_case(case, answer_trade_graph_question)
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            handle.flush()
            print(case["id"], record["seconds"], [[step["verdict"] for step in row["steps"]] for row in record["picks"]], record["error"], flush=True)
            errors = errors + 1 if record["error"] else 0
            if errors >= 3:
                print("오류가 3번 이어져 멈춰요.")
                break
    print(f"원본 기록: {raw}")


if __name__ == "__main__":
    main()
