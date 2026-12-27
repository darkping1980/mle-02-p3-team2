"""골든셋 v6 의 기대 판정으로 채점합니다. 모델과 DB 는 부르지 않습니다.

원본 기록은 runners/tree_eval_local.py 가 만든 것이고, 개선용·검증용을 나눠 셉니다.

실행 위치: 프로젝트 루트
  uv run python -m trade_compliance_assistant.evaluation.scoring.verdict_score <원본 기록.jsonl> ... [--out 파일.md]
"""

import argparse                                                        # 실행 인자
import json                                                            # 문항·원본 기록
import sys                                                             # 출력 인코딩
from pathlib import Path                                               # 파일 경로

from .tree_score import DATA, coverage                                 # 골든셋 폴더와 후보 포함 판정

SPLITS = ("개선용", "검증용")


# ==============================================================
# 고른 번호 하나의 (번호, 정답 여부, 기대 판정, 실제 판정). 틀린 번호의 기대는 '맞음' 아님
# ==============================================================
def judged(record: dict, gold: dict) -> list[tuple[str, bool, str, str, str]]:
    right_codes: set[str] = set(gold["hs10"]) | {code for part in gold.get("parts") or [] for code in part["hs10"]}
    found: dict[str, tuple] = {}

    for entry in record["reviews"]:
        picked: list[str] = [row for row in entry["review"] if entry["pick"] and row["code"].startswith(entry["pick"])]

        for row in picked[:1]:
            code: str = row["code"]
            right: bool = code in right_codes
            expected: str = gold["verdict_by_code"].get(code, gold["verdict_expected"]) if right else "맞음 아님"
            found[code] = (code, right, expected, row["verdict"], row.get("reason") or "")
    return list(found.values())


def rate(value: tuple[int, int | None]) -> str:
    part, total = value
    return str(part) if total is None else f"{part}/{total} ({part / total:.0%})" if total else "-"


# ==============================================================
# 지표 {MLflow 이름: (표에 적을 이름, (해당 수, 전체 수))}. 전체 수가 None 이면 개수
# ==============================================================
def measures(records: list[dict], gold: dict[str, dict]) -> dict[str, tuple[str, tuple[int, int | None]]]:
    codes: list[tuple] = [row for record in records for row in judged(record, gold[record["id"]])]
    right: list[tuple] = [row for row in codes if row[1]]
    agreed: list[tuple] = [row for row in right if row[2] == "맞음"]
    held: list[tuple] = [row for row in right if row[2] == "확인 필요"]
    wrong: list[tuple] = [row for row in codes if not row[1]]
    found = lambda name: [coverage(record["turns"].get(name), gold[record["id"]])["hs10"] for record in records]
    first: list = found("first")
    after: list = [later if later is not None else before for later, before in zip(found("facts"), first)]
    return {"n_items": ("문항 수", (len(records), None)), "errors": ("실행 오류", (sum(bool(record["error"]) for record in records), None)),
            "candidate_first": ("최초 정답 후보 포함", (sum(map(bool, first)), len(records))),
            "candidate_after_facts": ("사실을 말한 뒤 정답 후보 포함", (sum(map(bool, after)), len(records))),
            "n_right_codes": ("판정을 잰 정답 번호", (len(right), None)),
            "verdict_match": ("기대 판정 일치", (sum(row[2] == row[3] for row in right), len(right))),
            "lowered_right": ("'맞음' 기대인데 낮춘 것", (sum(row[3] != "맞음" for row in agreed), len(agreed))),
            "held_as_expected": ("보류 기대에 '확인 필요'", (sum(row[3] == "확인 필요" for row in held), len(held))),
            "groundless_ok": ("보류 기대에 '맞음' (근거 없는 맞음)", (sum(row[3] == "맞음" for row in held), len(held))),
            "wrong_code_ok": ("틀린 번호에 '맞음' (낮을수록 좋음)", (sum(row[3] == "맞음" for row in wrong), len(wrong)))}


def read_records(paths: list[Path], gold: dict) -> dict[str, list[dict]]:
    records: dict[str, dict] = {}

    for path in paths:                                                 # 같은 문항이 여러 기록에 있으면 뒤의 것
        for line in path.read_text(encoding="utf-8").splitlines()[1:]:
            record: dict = json.loads(line)

            if "reviews" in record and record["id"] in gold:           # 이 골든셋에 없는 문항은 건너뜀
                records[record["id"]] = record
    groups = {name: [record for record in records.values() if gold[record["id"]]["split"] == name] for name in SPLITS}
    return {name: rows for name, rows in groups.items() if rows}


def differs(records: list[dict], gold: dict) -> list[tuple]:
    return [(record["id"], code, expected, verdict, reason) for record in records
            for code, right, expected, verdict, reason in judged(record, gold[record["id"]])
            if (verdict != expected if right else verdict == "맞음")]


def load_gold(version: str) -> dict[str, dict]:
    return {row["id"]: row for row in json.loads((DATA / f"트리상담_{version}_정답.json").read_text(encoding="utf-8"))["items"]}


def report(paths: list[Path], version: str = "v6") -> str:
    gold: dict = load_gold(version)
    groups: dict = read_records(paths, gold)
    tables: dict = {name: measures(rows, gold) for name, rows in groups.items()}
    lines: list[str] = ["| 지표 | " + " | ".join(tables) + " |", "|---|" + "---:|" * len(tables)]
    lines += [f"| {label} | " + " | ".join(rate(table[key][1]) for table in tables.values()) + " |"
              for key, (label, _) in next(iter(tables.values())).items()]

    for name, rows in groups.items():
        missed: list[tuple] = differs(rows, gold)
        lines += ["", f"### {name}: 기대와 다른 판정 {len(missed)}건"]

        if missed and name == "개선용":                                   # 검증용은 고치는 데 쓰지 않으므로 문항별로 펼치지 않음
            lines += ["", "| 문항 | 번호 | 기대 | 판정 | 이유 |", "|---|---|---|---|---|",
                      *[f"| {item} | {code} | {expected} | {verdict} | {reason[:90]} |" for item, code, expected, verdict, reason in missed]]
    return "\n".join(lines)


# ==============================================================
# MLflow 등록이 읽는 회차 기록. 비율 지표는 0~1, 개수 지표는 그대로
# ==============================================================
def data(paths: list[Path], params: dict[str, str], version: str = "v6") -> dict:
    gold: dict = load_gold(version)
    splits: dict = {}

    for name, records in read_records(paths, gold).items():
        metrics: dict = {key: part if total is None else part / total for key, (_, (part, total)) in measures(records, gold).items() if total is None or total}
        seconds: list[float] = [sum(turn.get("seconds") or 0 for turn in record["turns"].values()) for record in records]
        metrics["item_seconds_mean"] = sum(seconds) / len(seconds)
        splits[name] = {"metrics": metrics, "failures": [{"id": item, "code": code, "expected": expected, "verdict": verdict}
                                                         for item, code, expected, verdict, _ in differs(records, gold)]}
    usage: list[dict] = [json.loads(path.with_suffix(".usage.json").read_text(encoding="utf-8")) for path in paths if path.with_suffix(".usage.json").is_file()]
    return {"params": params | {"goldenset_version": version, "raw": ",".join(path.name for path in paths)},
            "usage": {"wall_seconds": sum(row["wall_seconds"] for row in usage), "openai_cost_usd": sum(row["openai_cost_usd"] for row in usage),
                      "models": [row["models"] for row in usage]}, "splits": splits}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="기대 판정 채점 (모델 호출 없음)")
    parser.add_argument("raw", nargs="+", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--json", type=Path, help="회차 기록(판정.json) 저장")
    parser.add_argument("--param", action="append", default=[], help="회차 조건 이름=값 (커밋, 목적, 바꾼 점 등)")
    args = parser.parse_args()
    text: str = report(args.raw)
    print(text)

    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    if args.json:
        params: dict[str, str] = dict(item.split("=", 1) for item in args.param)
        args.json.write_text(json.dumps(data(args.raw, params), ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
