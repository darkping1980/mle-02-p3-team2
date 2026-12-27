"""v7 상담 평가와 트리 평가 회차의 집계를 평가 화면 파일(eval_snapshot.json)의 dialogue_v7, tree_rounds 항목에 넣습니다. 모델·DB·MLflow 는 부르지 않습니다.

실행 위치: 프로젝트 루트
  uv run python -m trade_compliance_assistant.evaluation.runners.add_dialogue_snapshot

- v7 의 원본은 결과 폴더의 상담판정.json 이고, 집계 방식은 scoring/dialogue_score.measures 를 그대로 씁니다.
- 회차(tree_rounds)의 원본은 결과 폴더 *_트리_N차_* 의 요약.md(합계 열)와 판정.md 첫 표입니다. 값을 다시 계산하지 않고 옮깁니다.
- 기존 항목(groups, runs 등)은 바꾸지 않습니다. eval_snapshot.json 을 새로 받아 덮어썼으면 다시 실행합니다.
"""

import json
import re
from datetime import datetime
from pathlib import Path

from ..scoring.dialogue_score import measures

BASE = Path(__file__).resolve().parents[1]
SOURCE = BASE / "results" / "20261227_상담_v7_전체180_simple_project_graph" / "상담판정.json"
SNAPSHOT = BASE / "dashboard" / "eval_snapshot.json"
UNSURE = "추가 검토 필요"
# (화면 구역, 화면에 보일 이름, measures 의 이름)
METRICS = (("후보 포함률", "첫 질문 후보에 정답 호(4자리)", "A 첫 후보에 정답 호"), ("후보 포함률", "설명서 단계 뒤 정답 호(4자리)", "C 정답 4자리 후보"),
           ("후보 포함률", "설명서 단계 뒤 정답 10자리", "C 정답 10자리 후보"),
           ("기대 판정", "기대 판정 일치", "기대 판정 일치"), ("기대 판정", "정답 번호를 '맞음'", "C 정답 번호에 맞음"),
           ("기대 판정", "정답이 아닌 번호를 '맞음' (낮을수록 좋음)", "C 틀린 번호에 맞음(낮을수록 좋음)"),
           ("기대 판정", "보류해야 하는데 '맞음' (낮을수록 좋음)", "C 보류 문항에서 맞음(낮을수록 좋음)"),
           ("기대 판정", "보류해야 하는 곳에서 '확인 필요'", "C 보류 문항에서 확인 필요"),
           ("상담 품질", "첫 답에서 되물음", "A 되물음"), ("상담 품질", "되묻기 답으로 사실을 얻음", "B 되묻기 답으로 사실을 얻음"),
           ("상담 품질", "번호 검토까지 못 감 (낮을수록 좋음)", "번호 검토까지 못 간 시나리오(낮을수록 좋음)"),
           ("상담 품질", "RAGAS 근거 충실도 (평균)", "RAGAS 근거 충실도"), ("상담 품질", "RAGAS 답변 관련성 (평균)", "RAGAS 답변 관련성"),
           ("검색 품질", "정답 결정 원문이 근거에 있음", "A 정답 결정이 근거에 있음"))
RELATION = (("탐색 실행", "ran", "기대한 탐색을 실행함"), ("탐색 실행", "paths", "탐색 결과가 있음"), ("탐색 실행", "from_expected", "기대한 결정·호에서 출발"),
            ("탐색 실행", "evidence", "정답 결정 원문을 근거로 조회"), ("탐색 실행", "listed", "탐색한 결정이 근거 목록에 있음"),
            ("답변 반영", "answered", "답변 글에 결정을 제시"))


def cell(value) -> dict:
    """measures 의 값: 건수는 {ok, n}, 평균은 '0.64 (n=210)' 문자열."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value != "-":
        mean, count = value.split(" (n=")
        return {"mean": float(mean), "n": int(count.rstrip(")"))}
    return {"n": 0}


def build(rows: list[dict]) -> dict:
    sure = [r for r in rows if r["state"] != UNSURE]
    verify = [r for r in sure if r["split"] == "검증용"]
    groups = {"검증용": verify, "검증용 A형": [r for r in verify if r["scenario"] == "A"], "검증용 B형": [r for r in verify if r["scenario"] == "B"],
              "전체 (참고)": rows, "개선용 (참고)": [r for r in sure if r["split"] == "개선용"], "추가 검토 (참고)": [r for r in rows if r["state"] == UNSURE]}
    found = {name: measures(chosen) for name, chosen in groups.items()}
    reasons = {"검증용": "대표 수치. 개선에 쓰지 않았고 정답이 '추가 검토 필요'가 아닌 것",
               "개선용 (참고)": "코드와 문항을 보며 고치는 데 쓴 물품이라 대표 수치에서 뺌",
               "추가 검토 (참고)": "정답이 '추가 검토 필요'라 맞고 틀림을 확정할 수 없어 뺌", "전체 (참고)": "실행한 모든 시나리오"}
    return {"measured_on": "2026-12-27", "package": "simple_project_graph", "columns": list(groups),
            "scope": [{"name": name, "scenarios": len(groups[name]), "reason": reason} for name, reason in reasons.items()],
            "metrics": [{"section": section, "label": label, "values": [cell(found[name][key]) for name in groups]} for section, label, key in METRICS],
            "relation": [{"section": section, "label": label, "values": [{"ok": sum(r["relation"][key] for r in chosen if r["relation"]),
                                                                          "n": sum(bool(r["relation"]) for r in chosen)} for chosen in groups.values()]}
                         for section, key, label in RELATION]}


def breakdown(rows: list[dict], field: str) -> list[dict]:
    """검증용(대표 수치와 같은 대상)을 유형·난이도로 나눈 값."""
    picked = [r for r in rows if r["state"] != UNSURE and r["split"] == "검증용"]
    found: list[dict] = []

    for name in dict.fromkeys(r[field] for r in picked):
        chosen = [r for r in picked if r[field] == name]
        counted = measures(chosen)
        found.append({"name": name, "scenarios": len(chosen), "first_hs4": cell(counted["A 첫 후보에 정답 호"]),
                      "final_hs10": cell(counted["C 정답 10자리 후보"]), "verdict": cell(counted["기대 판정 일치"])})
    return found


def table_rows(path: Path) -> list[list[str]]:
    """파일의 첫 번째 표를 칸 목록으로. 구분선은 뺌."""
    found: list[list[str]] = []

    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("|"):
            cells = [part.strip() for part in line.strip("|").split("|")]

            if not set("".join(cells)) <= set("-: "):
                found.append(cells)
        elif found:
            break
    return found


def tree_rounds() -> list[dict]:
    found: list[dict] = []

    for folder in (BASE / "results").glob("*_트리_*차_*"):
        day, number, package = re.fullmatch(r"(\d{8})_트리_(\d+)차_(.+)", folder.name).groups()
        text = (folder / "요약.md").read_text(encoding="utf-8")
        head = {key: (m.group(1).strip() if (m := re.search(pattern, text, re.M)) else "") for key, pattern in (
            ("note", r"^- 바꾼 점: (.+)$"), ("golden", r"^- 골든셋 (v\d+)"), ("answer_llm", r"답변 LLM (\w+)"), ("judge_llm", r"채점 LLM (\w+)"), ("stages", r"^- 단계: (.+)$"))}
        summary = table_rows(folder / "요약.md")
        judged = table_rows(folder / "판정.md") if (folder / "판정.md").exists() else []
        found.append(head | {"round": int(number), "date": f"{day[:4]}-{day[4:6]}-{day[6:]}", "package": package, "parts": summary[0][2:],
                             "values": {row[0]: row[1] for row in summary[1:]}, "judged": judged})
    return sorted(found, key=lambda row: row["round"])


def main() -> None:
    rows: list[dict] = json.loads(SOURCE.read_text(encoding="utf-8"))["items"]
    data: dict = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    added = ("dialogue_v7", "tree_rounds")
    before = json.dumps({k: v for k, v in data.items() if k not in added}, ensure_ascii=False, sort_keys=True)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    data["dialogue_v7"] = build(rows) | {"updated_at": now, "by_type": breakdown(rows, "type"), "by_difficulty": breakdown(rows, "difficulty")}
    data["tree_rounds"] = {"updated_at": now, "rounds": tree_rounds()}
    assert before == json.dumps({k: v for k, v in data.items() if k not in added}, ensure_ascii=False, sort_keys=True)
    SNAPSHOT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    found = data["dialogue_v7"]
    print("dialogue_v7:", [(row["name"], row["scenarios"]) for row in found["scope"]])
    for key in ("by_type", "by_difficulty"):
        print(key, [(row["name"], row["scenarios"], row["verdict"]) for row in found[key]])
    for item in [*found["metrics"], *found["relation"]]:
        print(" ", item["label"], item["values"][0])
    print("tree_rounds:", [(row["round"], row["golden"], row["values"].get("문항 수"), row["parts"][:2], bool(row["judged"])) for row in data["tree_rounds"]["rounds"]])


if __name__ == "__main__":
    main()
