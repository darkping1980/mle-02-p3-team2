"""dialogue_eval 원본을 골든셋 정답으로 채점합니다. 모델·DB 를 부르지 않습니다.

  uv run python -m trade_compliance_assistant.evaluation.scoring.dialogue_score <원본.jsonl ...> [--json 판정.json] [--out 판정.md] [--param 이름=값]

- A 최초 질문: 정답 호가 후보에 있는가, 되물었는가. 10자리는 요구하지 않음.
- B 상담: 되묻기 답으로 사실을 얻었는가, 그 사실이 다음 단계에 남았는가.
- C 설명서 뒤: 4·6·10자리 후보 포함, 고른 번호 판정(후보 포함과 따로 셈), 보류, 관계 탐색.
- 정답 확정 상태가 '추가 검토 필요'인 문항은 확정 점수에서 빼고 따로 셈.
"""

import argparse
import json
import sys
from pathlib import Path

DATA = Path(__file__).resolve().parents[2] / "docs" / "05_평가" / "골든셋" / "트리상담_골든셋"
SPLITS = ("개선용", "검증용")


def codes_of(turn: dict | None) -> set[str]:
    return {node["code"] for node in (turn or {}).get("nodes") or []} | set((turn or {}).get("candidates") or [])


def parts_of(gold: dict) -> list[dict]:
    return gold.get("parts") or [{"heading": gold["heading"], "hs10": gold["hs10"]}]


def included(codes: set[str], gold: dict, digits: int) -> bool:
    """구성품별은 물품마다 하나씩 들어 있어야 함."""
    return all(any(code[:digits] == want[:digits] and len(code) >= digits for code in codes for want in part["hs10"])
               or (digits == 4 and any(code[:4] == part["heading"] for code in codes)) for part in parts_of(gold))


def score(record: dict, gold: dict) -> dict:
    turns: dict = record["turns"]
    first, final = turns.get("first"), turns.get("facts")
    scenario: str = record["scenario"]
    by_code: dict = gold["expected_b"] if scenario == "B" else {}
    hold: bool = all(v == "확인 필요" for v in by_code.values()) if scenario == "B" else gold["verdict_expected"] == "확인 필요"
    right: set[str] = {code for part in parts_of(gold) for code in part["hs10"]}
    verdicts: list[tuple] = []

    for entry in record["reviews"]:
        for item_id, picked in entry["selected"].items():
            if entry["pick"] and not picked.startswith(entry["pick"]):
                continue
            row = next((r for r in entry["review"] if r["code"] == picked), None)
            if row is None:
                continue
            if hold or (scenario == "B" and by_code.get(picked) == "확인 필요"):
                verdicts.append((picked, "보류", row["verdict"], row.get("reason", "")))
                break
            expected: str = (by_code.get(picked) or gold["verdict_by_code"].get(picked, "맞음")) if picked in right else "맞음 아님"
            verdicts.append((picked, expected, row["verdict"], row.get("reason", "")))
            if entry["pick"]:
                break
    seen: set[tuple] = set()
    verdicts = [v for v in verdicts if not (v[0] in seen or seen.add(v[0]))]
    graph: list[dict] = record.get("graph") or []
    walked: list[str] = sorted({t["name"] for call in graph for t in call["traces"] if t["paths"]})
    reached: set[int] = {n for call in graph for t in call["traces"] for n in t["entries"]} | {n for call in graph for n in call["decisions"]}
    told: list[str] = record.get("told") or []
    wanted: str = gold.get("expected_traversal") or ""
    entry: int = gold.get("decision_entry") or 0
    answers: str = "\n".join([t.get("answer") or "" for t in [*turns.values(), *record["reviews"]]] + [c.get("answer") or "" for c in record.get("consult") or []])
    shown: set[str] = {doc["id"] for turn in [*turns.values(), *record["reviews"]] for doc in turn.get("documents") or []}
    relation: dict | None = None
    if wanted:
        ran = [call for call in graph if wanted in call["asked"]]
        paths = [t for call in ran for t in call["traces"] if t["name"] == wanted and t["paths"]]
        found = {n for t in paths for n in t["entries"]} - {entry}
        started = any(entry in call.get("start", []) or f"{gold['hs4'][0]}" in call.get("codes", []) for call in ran) or any(entry in t["entries"] for t in paths)
        relation = {"ran": bool(ran), "paths": bool(paths), "from_expected": bool(paths) and started,
                    "evidence": f"CASE:{entry}" in shown, "listed": any(f"CASE:{n}" in shown for n in found),
                    "answered": any(f"CASE:{n}" in answers or f"연번 {n}" in answers for n in {entry, *found})}
    kept: list[str] = (final or {}).get("answered_facts") or []
    ragas: list[dict] = [row["ragas"] for row in record.get("explain") or [] if "error" not in row["ragas"]]
    cases_seen: set[str] = {doc["id"] for turn in [*turns.values(), *record["reviews"]] for doc in turn.get("documents") or []}
    return {"id": record["id"], "scenario": scenario, "ragas": ragas,
            "kept": None if not told else sum(any(fact.split(") ")[-1] in line for line in kept) for fact in told) / len(told),
            "evidence": None if not gold["decision_entry"] or scenario == "B" else f"CASE:{gold['decision_entry']}" in cases_seen,
            "type": record["type"], "difficulty": record["difficulty"], "split": gold["split"], "hold": hold,
            "state": gold["review_state"], "error": record["error"],
            "first_hs4": None if hold else included(codes_of(first), gold, 4),
            "first_asked": bool((first or {}).get("questions")) or any(row.get("next") for row in record.get("consult") or []),
            "asks": sum(bool(row.get("next")) for row in record.get("consult") or []), "told": len(told),
            "consult_hs10": None if hold or "consult" not in turns else included(codes_of(turns["consult"]), gold, 10),
            "final_hs4": None if hold else included(codes_of(final), gold, 4),
            "final_hs6": None if hold else included(codes_of(final), gold, 6),
            "final_hs10": None if hold else included(codes_of(final), gold, 10),
            "verdicts": verdicts, "walked": walked, "relation": relation,
            "seconds": round(sum(row["seconds"] for row in [*turns.values(), *record["reviews"], *(record.get("consult") or [])])),
            "multihop": None if not relation else relation["from_expected"]}


def measures(rows: list[dict]) -> dict:
    def part(values: list) -> dict:
        found = [v for v in values if v is not None]
        return {"n": len(found), "ok": sum(bool(v) for v in found)}

    verdicts = [v for row in rows for v in row["verdicts"]]
    mean = lambda values: f"{sum(values) / len(values):.2f} (n={len(values)})" if values else "-"
    return {"문항": len(rows), "실행 오류": sum(bool(r["error"]) for r in rows),
            "A 첫 후보에 정답 호": part([r["first_hs4"] for r in rows]),
            "번호 검토까지 못 간 시나리오(낮을수록 좋음)": part([not r["verdicts"] for r in rows]),
            "기대 판정 일치": part([v[2] == v[1] if v[1] in ("맞음", "확인 필요") else v[2] == "확인 필요" if v[1] == "보류" else v[2] != "맞음" for v in verdicts]),
            "오답 확정(틀렸는데 맞음, 낮을수록 좋음)": part([v[2] == "맞음" for v in verdicts if v[1] != "맞음"]),
            "불필요한 보류(맞음이어야 하는데 아님, 낮을수록 좋음)": part([v[2] != "맞음" for v in verdicts if v[1] == "맞음"]),
            "A 되물음": part([r["first_asked"] for r in rows]),
            "B 되묻기 답으로 사실을 얻음": part([r["told"] > 0 for r in rows]),
            "B 상담 뒤 정답 10자리 후보": part([r["consult_hs10"] for r in rows]),
            "C 정답 4자리 후보": part([r["final_hs4"] for r in rows]),
            "C 정답 6자리 후보": part([r["final_hs6"] for r in rows]),
            "C 정답 10자리 후보": part([r["final_hs10"] for r in rows]),
            "C 정답 번호에 맞음": part([v[2] == "맞음" for v in verdicts if v[1] == "맞음"]),
            "C 틀린 번호에 맞음(낮을수록 좋음)": part([v[2] == "맞음" for v in verdicts if v[1] == "맞음 아님"]),
            "C 보류 문항에서 확인 필요": part([v[2] == "확인 필요" for v in verdicts if v[1] == "보류"]),
            "C 보류 문항에서 맞음(낮을수록 좋음)": part([v[2] == "맞음" for v in verdicts if v[1] == "보류"]),
            "A 정답 결정이 근거에 있음": part([r["evidence"] for r in rows]),
            "RAGAS 근거 충실도": mean([x["faithfulness"] for r in rows for x in r["ragas"] if x.get("faithfulness") is not None]),
            "RAGAS 답변 관련성": mean([x["answer_relevancy"] for r in rows for x in r["ragas"] if x.get("answer_relevancy") is not None]),
            "시나리오당 시간(초)": round(sum(r["seconds"] for r in rows) / len(rows)) if rows else "-"}


def table(groups: dict[str, list[dict]]) -> list[str]:
    found = {name: measures(rows) for name, rows in groups.items() if rows}
    keys = list(next(iter(found.values())))
    text = lambda v: f"{v['ok']}/{v['n']} ({v['ok'] / v['n']:.0%})" if isinstance(v, dict) and v["n"] else ("-" if isinstance(v, dict) else str(v))
    return (["| 지표 | " + " | ".join(found) + " |", "|---|" + "---:|" * len(found)]
            + [f"| {key} | " + " | ".join(text(found[name][key]) for name in found) + " |" for key in keys])


def relations(rows: list[dict]) -> list[str]:
    """관계 탐색 지표는 분류 상담 지표와 섞지 않음 (Multi-hop 문항만)."""
    keys = [("ran", "기대한 탐색을 실행함"), ("paths", "탐색 결과가 있음"), ("from_expected", "기대한 결정·호에서 출발한 결과"),
            ("evidence", "정답 결정 원문을 근거로 조회"), ("listed", "탐색으로 찾은 결정이 근거 목록에 있음"), ("answered", "답변 글에 결정을 제시")]
    groups = {"전체": [r for r in rows if r["relation"]]}
    groups |= {name: [r for r in groups["전체"] if r["scenario"] == name] for name in "AB"}
    lines = ["| Graph Agent 관계 탐색 | " + " | ".join(groups) + " |", "|---|" + "---:|" * len(groups)]
    return lines + [f"| {label} | " + " | ".join(f"{sum(r['relation'][key] for r in g)}/{len(g)}" for g in groups.values()) + " |" for key, label in keys]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("raw", nargs="+")
    parser.add_argument("--json")
    parser.add_argument("--out")
    parser.add_argument("--param", action="append", default=[])
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    records: dict = {}
    usage: list = []
    version: str = "v7"

    for name in args.raw:                                              # 이어 돌린 원본은 뒤의 것이 앞의 같은 문항을 덮음
        lines = Path(name).read_text(encoding="utf-8").splitlines()
        version = json.loads(lines[0])["settings"]["version"]
        records.update({(row["id"], row["scenario"]): row for row in map(json.loads, lines[1:]) if "id" in row})
        extra = Path(name).with_suffix(".usage.json")
        if extra.exists():
            usage.append(json.loads(extra.read_text(encoding="utf-8")))
    gold = {x["id"]: x for x in json.loads((DATA / f"트리상담_{version}_정답.json").read_text(encoding="utf-8"))["items"]}
    rows = [score(record, gold[key[0]]) for key, record in records.items() if key[0] in gold]
    sure = [r for r in rows if r["state"] != "추가 검토 필요"]
    lines: list[str] = []

    for split in SPLITS:
        chosen = [r for r in sure if r["split"] == split]
        if not chosen:
            continue
        lines += [f"## {split} (정답 확정 상태 문항)", ""] + table({"전체": chosen, "A형": [r for r in chosen if r["scenario"] == "A"],
                                                              "B형": [r for r in chosen if r["scenario"] == "B"],
                                                              **{d: [r for r in chosen if r["difficulty"] == d] for d in ("일반", "중간", "고난도")}}) + [""]
        lines += table({t: [r for r in chosen if r["type"] == t] for t in dict.fromkeys(r["type"] for r in chosen)}) + [""]
    if unsure := [r for r in rows if r["state"] == "추가 검토 필요"]:
        lines += ["## 정답 추가 검토 필요 (참고, 확정 점수 아님)", ""] + table({"전체": unsure}) + [""]
    for split in SPLITS:
        if chosen := [r for r in rows if r["split"] == split and r["relation"]]:
            lines += [f"## {split} 관계 탐색 (별도 지표)", ""] + relations(chosen) + [""]
    wrong = [r for r in rows if r["split"] == "개선용"]
    lines += ["## 개선용 문항별", "", "| 문항 | 첫 호 | 되묻기 | 얻은 사실 | 최종 10자리 | 판정(번호:기대→결과) | 탐색 |", "|---|---|---:|---:|---|---|---|"]
    mark = {True: "O", False: "X", None: "-"}
    lines += [f"| {r['id']}-{r['scenario']} | {mark[r['first_hs4']]} | {r['asks']} | {r['told']} | {mark[r['final_hs10']]} | "
              + ", ".join(f"{v[0]}:{v[1]}→{v[2]}" for v in r["verdicts"]) + f" | {','.join(r['walked'])} |" for r in wrong]
    text = "\n".join(lines) + "\n"
    print(text)

    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    if args.json:
        body = {"params": dict(p.split("=", 1) for p in args.param), "goldenset_version": version, "usage": usage,
                "splits": {s: measures([r for r in sure if r["split"] == s]) for s in SPLITS},
                "relations": {s: {key: sum(r["relation"][key] for r in rows if r["split"] == s and r["relation"]) for key in ("ran", "paths", "from_expected", "evidence", "listed", "answered")}
                              | {"n": sum(bool(r["relation"]) for r in rows if r["split"] == s)} for s in SPLITS},
                "items": rows}
        Path(args.json).write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
