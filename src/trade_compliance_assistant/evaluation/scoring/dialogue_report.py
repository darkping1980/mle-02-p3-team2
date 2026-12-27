"""사람이 읽는 검토 문서를 골든셋 JSON 과 dialogue_eval 원본에서 만듭니다. 모델·DB 를 부르지 않습니다.

  uv run python -m trade_compliance_assistant.evaluation.scoring.dialogue_report golden
      -> 골든셋/트리상담_골든셋/v7_검토용/ (유형별 파일, A형·B형 나란히)
  uv run python -m ...dialogue_report results <원본.jsonl ...> --out <결과 폴더>
      -> 색인, 유형별 상담 전문, 실패 분석, A·B 비교
  uv run python -m ...dialogue_report sample <원본.jsonl> --ids A07,B02 --golden-out <md> --out <md>
      -> 고른 물품의 기대 시나리오 문서와 실제 상담 전문(생략 없음)
문서는 손으로 고치지 않고 다시 만듭니다.
"""

import argparse
import json
import re
import sys
from pathlib import Path

from .dialogue_score import DATA, included, codes_of, score

FILES = {"일반 단일": "1_일반단일", "세부 확인 단일": "2_세부확인", "Multi-hop": "3_멀티홉", "세트·복합": "4_세트복합",
         "구성품별": "5_구성품별", "정보 부족": "6_정보부족"}
NOTICE = "> 예상 질문·답변은 **실제 실행 결과가 아니라 기대 상담 시나리오**예요. 제품 설명서는 평가용 가상 자료이고, 정답은 사람 검토 전이에요."


def number(code: str) -> str:
    return f"{code[:4]}.{code[4:6]}-{code[6:]}" if len(code) == 10 else (f"{code[:4]}.{code[4:]}" if len(code) == 6 else code)


def cell(text) -> str:
    return str(text or "-").replace("|", "／").replace("\n", "<br>")


def quote(text: str) -> list[str]:
    return ["> " + line for line in (text or "(답변 없음)").splitlines()]


def load(version: str) -> tuple[list[dict], dict]:
    read = lambda name: json.loads((DATA / f"트리상담_{version}_{name}.json").read_text(encoding="utf-8"))["items"]
    return read("문항"), {row["id"]: row for row in read("정답")}


def expected_codes(gold: dict) -> str:
    if gold["verdict_expected"] == "확인 필요":
        return "하나로 정하지 않음 (가능 범위: " + ", ".join(number(c) for c in gold["hs4"]) + ")"
    if gold.get("parts"):
        return " · ".join(f"{p['name']} {number(p['hs10'][0])}" for p in gold["parts"])
    return ", ".join(number(c) for c in gold["hs10"])


# ==============================================================
# 실행 전 검토 문서: 물품마다 공통 정보 + A형·B형 나란히
# ==============================================================
def golden_item(case: dict, gold: dict) -> list[str]:
    names = lambda facts: ", ".join(x.split(":")[0] for x in facts)
    hold: bool = gold["verdict_expected"] == "확인 필요"
    asks: list[str] = gold["needed_facts"] or [x.split(":")[0] for x in case["askable"]]
    expected_a: str = gold["verdict_expected"]
    expected_b: str = "; ".join(f"{number(c)} {v}" for c, v in gold["expected_b"].items()) or "확인 필요"
    rows = [("1. 최초 질문", case["first_question"], case["first_question"]),
            ("2. 예상 추가 질문", " / ".join(f"{name}은(는) 어떻게 되나요?" for name in asks), "A형과 같음"),
            ("3. 사용자 응답", "; ".join(case["consult_facts"]) or "모르겠어요.", "첫 질문에 없는 것은 모르겠어요."),
            ("4. 모르는 정보", names(case["document_only_facts"]) or case["unknown"], names(case["askable"]) if not case["consult_facts"] else
             ", ".join(dict.fromkeys(asks + [x.split(":")[0] for x in case["document_only_facts"]]))),
            ("5. 사용자의 추가 질문", "모르는 건 어떤 자료에서 뭘 확인하면 돼요?", "후보 번호들은 어떻게 달라요? / 어떤 자료를 확인해야 해요?"),
            ("6. 제품 자료 확인", case["facts"], "자료를 구하지 못함"),
            ("7. 자료 확인 뒤 응답", "설명서 내용을 그대로 알려 줌", "제품 자료를 구하지 못해서 더 확인할 수 없어요."),
            ("8. 기대 판정", expected_a, expected_b)]
    lines = [f"## {case['id']}. {case['first_question']}", "",
             f"- 분야·유형·난이도: {case['category']} · {case['type']} · {case['difficulty']} · {gold['split']}",
             f"- 확인해야 하는 사항: {', '.join(asks)}",
             f"- 기대 분류 후보(호): {', '.join(gold['hs4'])}",
             f"- 기대 최종 품목번호: {expected_codes(gold)}",
             f"- 공식 근거: {gold['official_source']}"]
    lines += [f"  - {number(code)}: {path}" for code, path in gold["official_path"].items()]
    if gold["rivals"]:
        lines.append("- 유사 번호와 구분: " + " / ".join(f"{number(r['code'])} 는 {r['name']}인 경우" for r in gold["rivals"]))
    lines.append(f"- 정답 검토 상태: {gold['review_state']} ({case['origin']})")
    if gold["multihop_path"]:
        lines.append("- 기대 Multi-hop 경로: " + " / ".join(gold["multihop_path"]))
    if hold:
        lines.append(f"- 보류 조건: {gold['hold_when']}")
    return lines + ["", "| 단계 | A형 (자료 확인) | B형 (확인 못 함) |", "|---|---|---|"] + [f"| {a} | {cell(b)} | {cell(c)} |" for a, b, c in rows] + [""]


def golden(version: str) -> None:
    cases, golds = load(version)
    out = DATA / f"{version}_검토용"
    out.mkdir(exist_ok=True)
    index = [f"# 골든셋 {version} 사람 검토용 (물품 {len(cases)}개 × A형·B형 = {len(cases) * 2}개 시나리오)", "", NOTICE, "",
             "| 유형 | 물품 수 | 문항 |", "|---|---:|---|"]
    for kind, name in FILES.items():
        chosen = [c for c in cases if c["type"] == kind]
        body = [f"# {kind} ({len(chosen)}개)", "", NOTICE, "", "[목차로](README.md)", ""]
        body += [line for c in chosen for line in golden_item(c, golds[c["id"]])]
        (out / f"{name}.md").write_text("\n".join(body) + "\n", encoding="utf-8")
        index.append(f"| [{kind}]({name}.md) | {len(chosen)} | " + " ".join(f"[{c['id']}]({name}.md#{c['id'].lower()}-{anchor(c['first_question'])})" for c in chosen) + " |")
    (out / "README.md").write_text("\n".join(index) + "\n", encoding="utf-8")
    print(out)


def anchor(text: str) -> str:
    return "".join(ch for ch in text.lower().replace(" ", "-") if ch.isalnum() or ch in "-_")


# ==============================================================
# 실행 결과: 상담 전문, 비교 표, 실패 원인
# ==============================================================
def nodes_text(turn: dict) -> str:
    rows = [f"{number(n['code'])} {n['name'][:40]}" for n in turn.get("nodes") or [] if len(n["code"]) >= 4]
    return "후보 트리:\n" + "\n".join(rows) if rows else "후보: " + ", ".join(number(c) for c in turn.get("candidates") or []) if turn.get("candidates") else "후보 없음"


def causes(row: dict, record: dict, gold: dict) -> list[str]:
    found: list[str] = []
    turns = record["turns"]
    wrong = [v for v in row["verdicts"] if not (v[2] == v[1] or (v[1] == "보류" and v[2] == "확인 필요") or (v[1] == "맞음 아님" and v[2] != "맞음"))]
    if record["error"]:
        found.append("평가 실행기 또는 서비스 실행 오류")
    if not (turns.get("first") or {}).get("has_tree"):
        found.append("후보 트리 생성 실패")
    if row["final_hs10"] is False:
        found.append("검색 실패 (정답 번호가 후보에 없음)")
    if row["scenario"] == "A" and row["asks"] == 0 and not row["hold"]:
        found.append("부적절한 추가 질문 (되묻지 않음, 사람 검토 필요)")
    if row["evidence"] is False:
        found.append("공식 근거 누락")
    for picked, expected, verdict, reason in wrong:
        kind = "유사 번호 비교 오류" if "다만" in reason or "함께 비교" in reason else "모델 판단 오류"
        found.append(f"{kind} ({number(picked)}: 기대 {expected}, 실제 {verdict}) — 사람 검토 필요")
    if wrong and gold["review_state"] == "추가 검토 필요":
        found.append("골든셋 정답 또는 기대 판정 확인 필요")
    return found


def comparison(row: dict, record: dict, case: dict, gold: dict) -> list[str]:
    turns = record["turns"]
    mark = lambda ok: "-" if ok is None else ("성공" if ok else "실패")
    hs = lambda name: ", ".join(sorted({number(c[:4]) for c in codes_of(turns.get(name))})) or "-"
    asked = [r["next"]["text"] for r in record["consult"] if r.get("next")]
    verdicts = "; ".join(f"{number(v[0])} {v[2]}" for v in row["verdicts"]) or "-"
    expected = "; ".join(f"{number(v[0])} {v[1]}" for v in row["verdicts"]) or "-"
    good = None if not row["verdicts"] else all(v[2] == v[1] or (v[1] == "보류" and v[2] == "확인 필요") or (v[1] == "맞음 아님" and v[2] != "맞음") for v in row["verdicts"])
    rows = [("최초 분류 후보", ", ".join(gold["hs4"]), hs("first"), mark(row["first_hs4"])),
            ("필요한 추가 질문", ", ".join(gold["needed_facts"]), " / ".join(asked) or "되묻지 않음", "사람 검토"),
            ("사용자 정보 반영", "; ".join(record["told"]) or "얻은 사실 없음", "; ".join((turns.get("facts") or {}).get("answered_facts") or []), "사람 검토"),
            ("추가 정보 제공 후 후보", ", ".join(gold["hs4"]), hs("facts"), mark(row["final_hs4"])),
            ("최종 품목번호", expected_codes(gold), ", ".join(number(v[0]) for v in row["verdicts"]) or "-", mark(row["final_hs10"])),
            ("최종 검토 판정", expected, verdicts, mark(good)),
            ("공식 근거", gold["official_source"], ", ".join(sorted({d["id"] for t in [*turns.values(), *record["reviews"]] for d in t.get("documents") or []})) or "-", mark(row["evidence"])),
            ("Multi-hop 탐색", " / ".join(gold["multihop_path"]), "결정 간 관계 탐색: " + (", ".join(row["walked"]) or "호출 안 함") + "<br>실행한 그래프 질의: " + ", ".join(f"{k} {v}회" for k, v in (record.get("queries") or {}).items()), mark(row["multihop"]))]
    return ["| 평가 항목 | 기대 결과 | 실제 결과 | 판정 |", "|---|---|---|---|"] + [f"| {a} | {cell(b)} | {cell(c)} | {d} |" for a, b, c, d in rows]


def transcript(record: dict, row: dict, case: dict, gold: dict) -> list[str]:
    turns = record["turns"]
    first, final = turns.get("first") or {}, turns.get("facts") or {}
    lines = [f"## {record['id']}-{record['scenario']}. {record['question']}", ""]
    if record["error"]:
        lines += [f"**실행 오류:** {record['error']}", ""]
    lines += ["**1. 사용자 최초 질문**", "", *quote(record["question"]), "", "**2. 시스템의 실제 답변**", "", *quote(first.get("answer")), "",
              "**3. 최초 분류 후보**", "", "```text", nodes_text(first), "```", "", "**4~7. 상담**", ""]
    for index, step in enumerate(record["consult"], 1):
        lines += [f"*사용자 {index}:*", *quote(step["question"]), "", "*시스템:*", *quote(step["answer"])]
        if step.get("next"):
            lines += ["", f"*시스템의 되묻기:* {step['next']['text']} (보기: {' / '.join(step['next']['options'])})"]
        lines.append("")
    lines += ["**8. 제품 정보 제공 (사용자가 말한 내용 원문)**", "", *quote(final.get("said")), "",
              "**9. 추가 정보 뒤 분류 후보**", "", "```text", nodes_text(final), "```", "", *quote(final.get("answer")), "",
              "**10~12. 고른 번호와 검토 판정, 근거**", ""]
    for entry in record["reviews"]:
        lines.append(f"- 고른 번호: {', '.join(number(c) for c in entry['selected'].values())}")
        for review in entry["review"]:
            lines.append(f"  - **{number(review['code'])} → {review['verdict']}** · {review.get('reason', '')}")
            if review.get("quote"):
                lines.append(f"    - 대조한 품명·주: {review['quote']}")
        lines += ["", *quote(entry.get("answer")), ""]
        if entry.get("documents"):
            lines.append("  근거 자료: " + "; ".join(f"{d['id']} {d['title']}" for d in entry["documents"]))
    lines += ["", "**기대와 실제 비교**", "", *comparison(row, record, case, gold), ""]
    if found := causes(row, record, gold):
        lines += ["**원인 분류:** " + " / ".join(found), ""]
    elif row["hold"]:
        lines += ["**원인 분류:** 정상적인 판단 보류", ""]
    return lines


def results(files: list[str], out_dir: str) -> None:
    records: dict = {}
    version = "v7"
    for name in files:
        lines = Path(name).read_text(encoding="utf-8").splitlines()
        version = json.loads(lines[0])["settings"]["version"]
        records.update({(r["id"], r["scenario"]): r for r in map(json.loads, lines[1:]) if "id" in r})
    cases, golds = load(version)
    cases_by = {c["id"]: c for c in cases}
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows = {key: score(record, golds[key[0]]) for key, record in records.items()}
    index = ["# 상담 평가 색인", "", f"실행한 시나리오 {len(records)}개. 답변은 원문 그대로예요.", "",
             "- [실패·부분 성공 분석](실패분석.md)", "- [A형·B형 비교](A_B_비교.md)", "- [수치 요약](상담판정.md)", "",
             "| 문항 | 유형 | A | B |", "|---|---|---|---|"]
    failed = ["# 실패·부분 성공 문항", "", "자동 분류예요. '사람 검토 필요'는 전문을 읽고 확정해 주세요.", "", "| 시나리오 | 원인 |", "|---|---|"]

    for kind, name in FILES.items():
        keys = sorted(k for k in records if cases_by[k[0]]["type"] == kind)
        if not keys:
            continue
        body = [f"# 상담 전문: {kind}", "", "[색인으로](README.md)", ""]
        for key in keys:
            body += transcript(records[key], rows[key], cases_by[key[0]], golds[key[0]])
        (out / f"전문_{name}.md").write_text("\n".join(body) + "\n", encoding="utf-8")

    link = lambda key: f"[{key[0]}-{key[1]}](전문_{FILES[cases_by[key[0]]['type']]}.md#{key[0].lower()}-{key[1].lower()}-{anchor(records[key]['question'])})"
    for item in sorted({k[0] for k in records}):
        index.append(f"| {item} | {cases_by[item]['type']} | " + " | ".join(link((item, s)) if (item, s) in records else "-" for s in "AB") + " |")
    for key in sorted(records):
        if found := causes(rows[key], records[key], golds[key[0]]):
            failed.append(f"| {link(key)} | {cell(' / '.join(found))} |")

    compare = ["# A형·B형 비교", "", "A: 제품 설명서를 확인한 상담. B: 끝까지 확인하지 못한 상담.", "",
               "| 문항 | 첫 후보 호 A/B | 최종 정답 10자리 A/B | 판정 A | 판정 B | 보류 | 눈에 띄는 점 |", "|---|---|---|---|---|---|---|"]
    mark = {True: "O", False: "X", None: "-"}
    text = lambda row: "; ".join(f"{number(v[0])} {v[2]}(기대 {v[1]})" for v in row["verdicts"]) or "-"
    for item in sorted({k[0] for k in records}):
        if (item, "A") not in rows or (item, "B") not in rows:
            continue
        a, b = rows[(item, "A")], rows[(item, "B")]
        notes = []
        if included(codes_of(records[(item, "A")]["turns"].get("first")), golds[item], 4) and a["final_hs4"] is False:
            notes.append("설명서 뒤 후보에서 정답 호가 빠짐")
        if a["first_hs4"] and a["final_hs10"] is False:
            notes.append("설명서를 줘도 10자리를 못 찾음")
        if any(v[1] == "맞음" and v[2] != "맞음" for v in a["verdicts"]) and any(v[2] == "맞음" for v in b["verdicts"]):
            notes.append("정보를 더 줬는데 판정이 나빠짐")
        held = "/".join("보류" if any(v[2] == "확인 필요" for v in r["verdicts"]) else "확정" for r in (a, b))
        compare.append(f"| {item} {link((item, 'A'))} {link((item, 'B'))} | {mark[a['first_hs4']]}/{mark[b['first_hs4']]} | {mark[a['final_hs10']]}/{mark[b['final_hs10']]} | "
                       f"{cell(text(a))} | {cell(text(b))} | {held} | {', '.join(notes) or '-'} |")

    for name, body in (("README", index), ("실패분석", failed), ("A_B_비교", compare)):
        (out / f"{name}.md").write_text("\n".join(body) + "\n", encoding="utf-8")
    print(out, len(records))


# ==============================================================
# 사람 검토용 샘플: 고른 물품만, 기대 시나리오와 실제 기록을 따로 만듦. 실행 기록이 없으면 '미실행'
# ==============================================================
def sample_golden(case: dict, gold: dict) -> list[str]:
    names = [x.split(":")[0] for x in case["askable"]]
    asks: list[str] = gold["needed_facts"] or names
    hidden = ", ".join(x.split(":")[0] for x in case["document_only_facts"]) or case["unknown"] or "-"
    right: set[str] = {code for part in gold.get("parts") or [] for code in part["hs10"]} | set(gold["hs10"])

    def expected_verdict(code: str, by_code: dict, hold: bool) -> str:
        if hold or by_code.get(code) == "확인 필요":
            return "보류(확인 필요)"
        return (by_code.get(code) or gold["verdict_by_code"].get(code, "맞음")) if code in right else "맞음 아님"

    hold_b: bool = all(v == "확인 필요" for v in gold["expected_b"].values()) if gold["expected_b"] else True
    verdict_a = " / ".join(f"{number(c)} → {expected_verdict(c, {}, gold['verdict_expected'] == '확인 필요')}" for c in case["picks"])
    verdict_b = " / ".join(f"{number(c)} → {expected_verdict(c, gold['expected_b'], hold_b)}" for c in case["picks"])
    traversal = gold.get("expected_traversal")
    lines = [f"## {case['id']}. {case['first_question']}", "",
             f"- 분야·유형·난이도: {case['category']} · {case['type']} · {case['difficulty']} · {gold['split']}",
             f"- 정답 검토 상태: **{gold['review_state']}** (사람 검토 전)",
             f"- 기대 분류 후보(호): {', '.join(gold['hs4'])}",
             f"- 기대 최종 HS 코드: {expected_codes(gold)}",
             f"- 분류 근거 출처: {gold['official_source']}"]
    lines += [f"  - {number(code)}: {path}" for code, path in gold["official_path"].items()]
    lines += [f"  - 비교 번호 {number(r['code'])}: {r['name']}인 경우" for r in gold["rivals"]]
    if gold["verdict_expected"] == "확인 필요":
        lines.append(f"- 보류 조건: {gold['hold_when']}")
    lines += ["", "### 예상 상담 (실제 실행 결과가 아님)", "", "| 단계 | A형: 설명서를 확인함 | B형: 끝까지 확인 못 함 | 단계별 기대 결과 |", "|---|---|---|---|"]
    rows = [("1. 최초 질문", case["first_question"], case["first_question"], f"후보에 {', '.join(gold['hs4'])}호가 나옴"),
            ("2. 프로그램의 추가 질문(예상)", ", ".join(asks) + "을(를) 물음", "A형과 같음", "분류를 가르는 사항을 물음"),
            ("3. 사용자 답변", "; ".join(case["consult_facts"]) or "모르겠어요", "처음에 말한 것 밖에는 모르겠어요", "말한 사실만 반영하고 지어내지 않음"),
            ("4. 설명 요청", " / ".join(["지금 후보들은 서로 뭐가 달라요?", "모르는 건 어떤 자료에서 뭘 확인하면 돼요?"]),
             "후보들은 뭐가 다른지, 어떤 자료를 확인해야 하는지", "후보 차이와 확인할 자료를 설명함"),
            ("5. 설명서 확인 뒤(A) / 확인 불가(B)", case["facts"], "제품 자료를 구하지 못해 재질·성분·구조를 확인할 수 없어요",
             f"A: {hidden} 반영, 후보에 정답 번호 포함 / B: 확인 못 한 사항을 추정하지 않음"),
            ("6. 최종 기대 판정", verdict_a, verdict_b, "판정과 근거가 기대와 같음")]
    lines += [f"| {a} | {cell(b)} | {cell(c)} | {cell(d)} |" for a, b, c, d in rows]
    if traversal:
        lines += ["", f"**Multi-hop 기대 탐색 경로** (`{traversal}`): " + " / ".join(gold["multihop_path"]),
                  "", "성공 조건: 탐색 실행 → 결과 있음 → 기대한 결정·호에서 출발 → 정답 결정을 근거로 조회 → 답변에 제시. 각각 따로 판정해요."]
    return lines + [""]


def tree_change(before: dict, after: dict) -> list[str]:
    old = {n["code"]: n["name"] for n in before.get("nodes") or []}
    new = {n["code"]: n["name"] for n in after.get("nodes") or []}
    lines = [f"후보 트리 {len(old)}개 → {len(new)}개 (빠짐 {len(old.keys() - new.keys())}, 새로 생김 {len(new.keys() - old.keys())})"]
    if old == new:
        return lines + ["(바뀐 번호 없음)"]
    lines += [f"- 빠짐 {number(c)} {old[c]}" for c in old if c not in new]
    return lines + [f"+ 생김 {number(c)} {new[c]}" for c in new if c not in old]


def turn_block(turn: dict, previous: dict | None) -> list[str]:
    lines = ["*프로그램 답변:*", *quote(turn.get("answer")), ""]
    if turn.get("questions"):
        lines += ["*화면에 함께 나온 추가 질문:*", ""] + [f"- {q['text']} (보기: {' / '.join(o if isinstance(o, str) else str(o.get('text') or o.get('label') or o) for o in q['options'])})" for q in turn["questions"]] + [""]
    if previous is None:
        rows = [f"{number(n['code'])} {n['name']}" for n in turn.get("nodes") or []]
        lines += [f"*후보 트리 ({len(rows)}개):*", "", "```text", *(rows or ["후보 없음"]), "```", ""]
    else:
        lines += ["*후보 트리 변화:*", "", "```text", *tree_change(previous, turn), "```", ""]
    if turn.get("answered_facts"):
        lines += ["*반영한 사실:* " + "; ".join(str(x) for x in turn["answered_facts"]), ""]
    lines += ["*검색된 결정 사례·규정 (ID·제목·위치. 원문은 기록에 없음):*", ""]
    lines += [f"- {d['id']} · {d['title']} · {d.get('locator') or '-'}" for d in turn.get("documents") or []] or ["- 없음"]
    return lines + [""]


def graph_block(record: dict, gold: dict, row: dict) -> list[str]:
    lines = ["#### Multi-hop(관계 탐색) 실행 기록", ""]
    if gold.get("expected_traversal"):
        lines += [f"- 기대: `{gold['expected_traversal']}`, 출발 결정 연번 {gold['decision_entry']}"]
    if not record["graph"]:
        lines.append("- **결정 간 관계 탐색을 실행하지 않았어요.** (분류 계층 조회는 아래 질의 목록에 있어요)")
    for call in record["graph"]:
        lines.append(f"- 요청한 탐색 {call['asked']} · 출발 연번 {call.get('start') or '-'} · 출발 번호 {call.get('codes') or '-'}")
        lines += [f"  - {t['name']}: 경로 {t['paths']}개, 결정 연번 {t['entries'] or '-'}" for t in call["traces"]]
    lines.append("- 실행한 그래프 질의: " + (", ".join(f"{k} {v}회" for k, v in (record.get("queries") or {}).items()) or "없음"))
    if relation := row.get("relation"):
        labels = {"ran": "탐색 실행", "paths": "결과 있음", "from_expected": "기대한 출발점", "evidence": "정답 결정 근거 조회", "listed": "탐색한 결정이 근거 목록에 있음", "answered": "답변에 제시"}
        lines.append("- 판정: " + ", ".join(f"{name} {'O' if relation[key] else 'X'}" for key, name in labels.items()))
    return lines + [""]


def verdict_ok(v: list) -> bool:
    return v[2] == v[1] or (v[1] == "보류" and v[2] == "확인 필요") or (v[1] == "맞음 아님" and v[2] != "맞음")


def sample_actual(record: dict, case: dict, gold: dict) -> list[str]:
    row = score(record, gold)
    turns = record["turns"]
    lines = [f"## {record['id']}-{record['scenario']}. ({'설명서 확인' if record['scenario'] == 'A' else '끝까지 확인 못 함'})", ""]
    if record["error"]:
        lines += ["**실행 오류:** " + re.sub(r"https?://\S+", "(주소 생략)", record["error"]), ""]
    lines += ["### ① 사용자 최초 질문", "", *quote(record["question"]), ""]
    if first := turns.get("first"):
        lines += ["### ② 첫 답변", "", *turn_block(first, None)]
    lines += ["### ③ 상담 (되묻기와 설명 요청)", ""]
    for index, step in enumerate(record["consult"], 1):
        lines += [f"**사용자 {index}:**", "", *quote(step["question"]), "", "**프로그램:**", "", *quote(step["answer"]), ""]
        if step.get("next"):
            lines += [f"**프로그램의 추가 질문:** {step['next']['text']} (보기: {' / '.join(step['next']['options'])})", ""]
    previous = turns.get("first") or {}
    for name, title in (("consult", "④ 상담에서 얻은 사실로 다시 찾기"), ("facts", "⑤ 설명서 확인 뒤(A) 또는 확인 불가(B)")):
        if turn := turns.get(name):
            lines += [f"### {title}", "", "**사용자:**", "", *quote(turn.get("said")), "", *turn_block(turn, previous)]
            previous = turn
    lines += ["### ⑥ 최종 품목번호 검토", ""]
    for entry in record["reviews"]:
        lines += [f"**고른 번호:** {', '.join(number(c) for c in entry['selected'].values())}", ""]
        if entry.get("said"):
            lines += ["이 검토에 함께 보낸 설명:", "", *quote(entry["said"]), ""]
        for review in entry["review"]:
            lines.append(f"- **{number(review['code'])} → {review['verdict']}** · {review.get('reason', '')}")
            if review.get("quote"):
                lines.append(f"  - 대조한 품명·주: {review['quote']}")
        lines += ["", *quote(entry.get("answer")), "", "근거 자료: " + ("; ".join(f"{d['id']} {d['title']}" for d in entry.get("documents") or []) or "없음"), ""]
    if not record["reviews"]:
        lines += ["검토를 실행하지 못했어요 (고를 번호가 후보에 없음).", ""]
    lines += graph_block(record, gold, row)
    lines += ["### ⑦ 기대와 실제 비교", "", *comparison(row, record, case, gold), ""]
    matched = [verdict_ok(v) for v in row["verdicts"]]
    result = "실패" if record["error"] or not matched or not any(matched) else ("성공" if all(matched) and row["final_hs10"] is not False else "부분 성공")
    reasons = [f"{number(v[0])}: 기대 {v[1]} / 실제 {v[2]} ({'일치' if ok else '불일치'})" for v, ok in zip(row["verdicts"], matched)]
    reasons += causes(row, record, gold)
    lines += [f"### ⑧ 자동 판정: **{result}**" + (" (정답이 '추가 검토 필요'인 문항)" if gold["review_state"] == "추가 검토 필요" else ""), ""]
    return lines + [f"- {x}" for x in reasons or ["판정 대상 번호가 없어요."]] + ["", "> 자동 판정은 골든셋과의 비교예요. 골든셋이 틀렸을 수도 있으니 직접 확인해 주세요.", ""]


def sample(ids: list[str], files: list[str], golden_path: str, actual_path: str, version: str) -> None:
    cases, golds = load(version)
    cases_by = {c["id"]: c for c in cases}
    records: dict = {}
    for name in files:
        records.update({(r["id"], r["scenario"]): r for r in map(json.loads, Path(name).read_text(encoding="utf-8").splitlines()[1:]) if "id" in r})
    index = ["| 물품 | 유형 | 난이도 | A | B |", "|---|---|---|---|---|"]
    body: list[str] = []
    for item in ids:
        done = {s: "실행함" if (item, s) in records else "미실행" for s in "AB"}
        index.append(f"| {item} {cases_by[item]['first_question']} | {cases_by[item]['type']} | {cases_by[item]['difficulty']} | {done['A']} | {done['B']} |")
        for scenario in "AB":
            if (item, scenario) in records:
                body += sample_actual(records[(item, scenario)], cases_by[item], golds[item])
            else:
                body += [f"## {item}-{scenario}. {cases_by[item]['first_question']}", "", "**미실행** — 실행 기록이 없어요.", ""]
    head = [f"# 골든셋 {version} 샘플: 물품 {len(ids)}개 × A형·B형 (기대 시나리오)", "", NOTICE, ""]
    actual = [f"# 실제 상담 결과 샘플 (골든셋 {version})", "", "> 아래는 **실제 실행 기록 원문**이에요. 사용자 발화는 평가용 가상 사용자(로컬 LLM)와 정해 둔 문장이에요.", "",
              "원본 기록: " + ", ".join(Path(f).name for f in files), "", *index, ""]
    for path, lines in ((golden_path, head + [x for i in ids for x in sample_golden(cases_by[i], golds[i])]), (actual_path, actual + body)):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(path)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("golden", "results", "sample"))
    parser.add_argument("raw", nargs="*")
    parser.add_argument("--out")
    parser.add_argument("--version", default="v7")
    parser.add_argument("--ids", help="sample: 물품 ID (쉼표)")
    parser.add_argument("--golden-out", help="sample: 기대 시나리오 문서")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    if args.mode == "golden":
        golden(args.version)
    elif args.mode == "sample":
        sample(args.ids.split(","), args.raw, args.golden_out, args.out, args.version)
    else:
        results(args.raw, args.out)


if __name__ == "__main__":
    main()
