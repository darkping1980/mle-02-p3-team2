"""실제 상담 흐름(최초 질문 → 되묻기에 답하기 → 설명 요청 → 설명서 확인 또는 확인 불가 → 최종 검토)으로 simple_project_graph 를 평가합니다. 골든셋 v7 부터 씁니다.

실행 위치: 프로젝트 루트. 답변·가상 사용자·안전 검사는 혜미 GPU 서버 LLM(요청 1건씩), 임베딩만 OpenAI 를 씁니다.
  uv run python -m trade_compliance_assistant.evaluation.runners.dialogue_eval --version v7 --ids A01,D06 --execute --note "..."

- 상담 단계의 가상 사용자는 문항의 consult_facts 만 알아요. 설명서(facts)는 마지막 단계에서만 줘요. 정답 파일은 열지 못해요.
- graph_bundle 호출을 받아 적어 실제 관계 탐색 기록(이름, 고시 연번)을 남겨요. 서비스 동작은 바꾸지 않아요.
- 원본은 logs/trade_compliance_assistant/dialogue_eval/ 에 문항마다 이어 써요. 모델 오류나 문항 오류가 나면 그 문항을 남기고 멈춰요.
"""

import argparse                                                        # 실행 인자
import asyncio                                                         # RAGAS 채점 실행
import json                                                            # 원본 기록
import os                                                              # 로그 폴더 환경값
import sys                                                             # 출력 인코딩
import time                                                            # 걸린 시간
from datetime import datetime                                          # 회차 이름
from importlib import import_module                                    # 평가 대상 패키지

from common.query_log_config import load_project_environment

from . import openai_guard, tree_eval
from .tree_eval_local import EMBEDDING_PRICE

PACKAGE = "simple_project_graph"
RAW = tree_eval.RAW.parent / "dialogue_eval"
TURNS = 4                                                              # 되묻기에 답하는 최대 횟수
OPENING = "지금 후보들은 서로 뭐가 달라요? 제일 먼저 뭘 확인해야 해요?"
EXPLAIN = {"A": ["모르는 건 어떤 자료에서 뭘 확인하면 돼요?"],                         # 되묻기 뒤 사용자가 하는 설명 요청
           "B": ["후보 번호들은 서로 어떻게 달라요?", "그걸 알려면 어떤 자료를 확인해야 해요?"]}
NO_DOCUMENT = "제품 자료를 구하지 못해서 재질·성분·구조는 더 확인할 수 없어요."
GRAPH: list[dict] = []                                                 # 이번 문항의 관계 탐색 기록
QUERIES: dict[str, int] = {}                                           # 이번 문항의 그래프 질의 횟수


def module(name: str):
    return import_module(f"trade_compliance_assistant.{PACKAGE}.{name}")


# ==============================================================
# 관계 탐색 기록: 탐색 이름별 경로 수와 고시 연번. 결과는 그대로 돌려줌
# ==============================================================
def watch_graph() -> None:
    repository = module("repository.trade_repository").TradeRepository
    original = repository.graph_bundle

    def numbers(value) -> set[int]:
        if isinstance(value, dict):
            return {int(v) for k, v in value.items() if "entry" in k and isinstance(v, int)} | set().union(*map(numbers, value.values()), set())
        if isinstance(value, list):
            return set().union(*map(numbers, value), set())
        return set()

    def watched(self, parameters: dict):
        traces, decisions = original(self, parameters)
        GRAPH.append({"asked": list(parameters.get("traversals") or []),
                      "start": sorted({*(parameters.get("entries") or []), *(parameters.get("rule_entries") or [])}), "codes": list(parameters.get("codes") or []),
                      "traces": [{"name": row["name"], "paths": len(row["paths"]), "entries": sorted(numbers(row["paths"]))} for row in traces],
                      "decisions": sorted(numbers(decisions))})
        return traces, decisions

    repository.graph_bundle = watched
    select = repository.select

    def counted(self, name: str, parameters: dict | None = None):
        rows = select(self, name, parameters)
        QUERIES[name] = QUERIES.get(name, 0) + 1                       # 실제로 실행한 그래프 질의 이름과 횟수
        return rows

    repository.select = counted


# ==============================================================
# 시나리오 하나: 최초 질문 → 되묻기에 답 → 설명 요청 → (A: 설명서 / B: 확인 못 함) → 고른 번호 최종 검토
#   A·B 는 같은 물품이라도 처음부터 따로 시작해 사실이 섞이지 않음
# ==============================================================
def run_case(case: dict, scenario: str) -> dict:
    controller = module("controller.trade_graph_controller")
    tree_service = module("service.trade_candidate_tree_service")
    score = module("service.ragas_score_service").score
    question: str = case["first_question"]
    record: dict = {"id": case["id"], "scenario": scenario, "group": case["group"], "type": case["type"], "difficulty": case["difficulty"],
                    "question": question, "turns": {}, "consult": [], "explain": [], "told": [], "reviews": [], "graph": [], "error": ""}
    GRAPH.clear()
    QUERIES.clear()

    def turn(name: str, before: dict | None = None, said: str = "", selected: dict | None = None) -> dict:
        started: float = time.perf_counter()
        choices: dict | None = tree_eval.next_choices(before, said, selected) if before is not None else None
        result: dict = dict(controller.answer_trade_graph_question(question, choices=choices, reuse=(before or {}).get("search_reuse")))
        result.setdefault("choices", choices or {})
        case_state: dict = result.get("classification") or {}
        record["turns"][name] = tree_eval.summary(result, time.perf_counter() - started) | {
            "said": said, "cited_ids": result.get("cited_ids") or [],
            "documents": [{key: doc.get(key) for key in ("id", "title", "locator")} for doc in result.get("documents") or []],
            "answered_facts": ((case_state.get("carry") or {}).get("path") or {}).get("answered_facts") or []}
        return result

    def ask(said: str, state: dict, key: str, rows: list[dict]) -> dict:
        started: float = time.perf_counter()
        reply: dict = controller.answer_tree_question(said, state, {}, key, question, rows)
        rows.append({"question": said} | reply | {"seconds": round(time.perf_counter() - started, 1)})
        return reply

    def options(result: dict, picks: list[str]) -> list[tuple]:
        state: dict = result.get("classification") or {}
        return tree_eval.selections(state["tree"], state["items"], picks) if state.get("tree") else []

    try:
        first: dict = turn("first")
        latest: dict = first

        if record["turns"]["first"]["has_tree"]:
            state: dict = first["classification"]
            key: str = f"item:{state['items'][0]['item_id']}"
            rows: list[dict] = []
            said: str = OPENING
            # A 는 바로 답할 수 있는 사실, B 는 첫 질문에 적은 것만 앎
            known: str = f"처음에 한 말: {question}" + (f"\n{'; '.join(case['consult_facts'])}" if scenario == "A" and case["consult_facts"] else "")

            for _ in range(TURNS):
                reply: dict = ask(said, state, key, rows)
                if reply["outside"] or not reply["next"] or len(rows) >= TURNS:
                    break
                said = tree_eval.user_reply(known, reply["next"])
            record["told"] = tree_service.told_facts(rows)

            for text in EXPLAIN[scenario]:
                ask(text, state, key, rows)
                context: str = tree_service.branch_context(state, state["tree"], {}, key)
                try:
                    ragas = asyncio.run(score(text, rows[-1]["answer"], [context], "local"))
                except Exception as error:                             # 채점 실패는 점수와 따로 셈
                    ragas = {"error": f"{type(error).__name__}: {str(error)[:120]}"}
                record["explain"].append({"question": text, "ragas": ragas})
            record["consult"] = rows

            if record["told"]:
                latest = turn("consult", first, "\n".join(record["told"]))
        last: str = f"제품 설명서를 확인했어요. {case['document']}" if scenario == "A" else NO_DOCUMENT
        if scenario == "A" and case["facts"].startswith("제품 설명서"):
            last = case["facts"]
        final: dict = turn("facts", latest, "\n".join([*record["told"], last]))
        chosen: list[tuple] = [(final, "", *row) for row in options(final, case["picks"])]
        missing: list[str] = [pick for pick in case["picks"] if pick not in {row[2] for row in chosen}]
        chosen += [(first, last, *row) for row in options(first, missing) if row[0]]

        for before, said, pick, selected in chosen:
            turn("review", before, said, selected)
            done: dict = record["turns"].pop("review")
            record["reviews"].append({"pick": pick, "selected": selected, "tree": "final" if before is final else "first", "said": said,
                                      "review": done["review"], "seconds": done["seconds"], "status": done["status"], "answer": done["answer"],
                                      "documents": done["documents"]})
    except Exception as error:
        record["error"] = f"{type(error).__name__}: {str(error)[:200]}"
    record["graph"], record["queries"] = list(GRAPH), dict(QUERIES)
    return record


def main() -> None:
    parser = argparse.ArgumentParser(description="실제 상담 흐름 평가 (기본은 미리보기)")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--version", default="v7")
    parser.add_argument("--ids", help="문항 ID (쉼표로 여러 개)")
    parser.add_argument("--note", default="")
    parser.add_argument("--scenarios", default="AB", choices=("A", "B", "AB"), help="A: 설명서를 확인하는 상담, B: 끝까지 확인 못 함")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    cases: list[dict] = tree_eval.load_cases(args.version, None, args.ids)

    if not args.execute:
        print(f"{len(cases)}문항 × {args.scenarios}. 실제로 돌리려면 --execute 를 붙이세요.")
        return
    load_project_environment()
    os.environ["LANGFUSE_TRACING_ENABLED"] = "false"
    run: str = f"{datetime.now():%Y%m%d_%H%M%S}_{os.getpid()}"
    os.environ["TRADE_LOG_SUBDIR"] = f"dialogue_eval/{run}"
    os.environ["TRADE_DETAIL_LOG"] = "1"
    os.environ["TRADE_DETAIL_LOG_DIR"] = str(RAW / "detail" / run)
    openai_guard.install()
    provider = module("llm_provider")
    provider.answer_llm.set("local")
    provider.guard_llm.set("local")
    watch_graph()
    tree_eval.block_gold_files()
    RAW.mkdir(parents=True, exist_ok=True)
    raw = RAW / f"{run}.jsonl"
    started: float = time.perf_counter()
    stopped: str = ""

    with raw.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps({"settings": {"version": args.version, "ids": args.ids or "전체", "package": PACKAGE, "scenarios": args.scenarios, "note": args.note}}, ensure_ascii=False) + "\n")

        for case, scenario in ((case, scenario) for case in cases for scenario in args.scenarios):
            record: dict = run_case(case, scenario)
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
            handle.flush()
            print(json.dumps({"id": case["id"], "scenario": scenario, "error": record["error"], "asks": len(record["consult"]), "told": len(record["told"]),
                              "seconds": round(sum(row["seconds"] for row in record["turns"].values()))}, ensure_ascii=False), flush=True)
            problems: list = openai_guard.STATS["errors"] + openai_guard.STATS["blocked"] + ([record["error"]] if record["error"] else [])

            if problems:
                stopped = f"{case['id']} {problems[:3]}"
                break
    stats: dict = openai_guard.STATS | {"wall_seconds": round(time.perf_counter() - started, 1), "stopped": [stopped] if stopped else []}
    tokens: int = sum(row["input_tokens"] for name, row in stats["models"].items() if name.startswith("openai|"))
    stats["openai_cost_usd"] = round(tokens * EMBEDDING_PRICE / 1_000_000, 6)
    raw.with_suffix(".usage.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print("원본:", raw.name, "| 사용량:", json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()
