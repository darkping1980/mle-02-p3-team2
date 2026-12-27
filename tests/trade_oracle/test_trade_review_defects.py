"""'맞음' 판정이 낮았던 결함 세 가지의 재현 시험 (docs/05_평가/검토판정_원인분석.md)

모델·DB 를 부르지 않고 실제 자료형과 함수로 확인
"""

from trade_compliance_assistant.simple_project_graph.service import trade_candidate_tree_service as tree_service
from trade_compliance_assistant.simple_project_graph.service import trade_rule_navigation_service as rule_service


# ==============================================================
# 1. 사용자가 말한 사실이 빠지지 않음
# ==============================================================
def test_long_description_keeps_every_fact():
    said = "\n".join(f"{number}번 부품은 플라스틱이에요" for number in range(1, 13))
    merged = rule_service.with_said(None, {"facts": [], "said": said})

    assert len(merged["facts"]) == 12


def test_facts_from_earlier_turns_stay():
    facts = [f"{number}번째 사실이에요" for number in range(1, 16)]

    assert rule_service.tidy_choices({"facts": facts})["facts"] == facts


def test_long_said_is_not_cut_at_600_characters():
    said = "\n".join(f"{number}번 구성품은 스테인리스강으로 만든 조리 도구이고 식기세척기에 넣을 수 있어요" for number in range(1, 21))

    assert any(fact.startswith("20번") for fact in rule_service.split_said(None, said)["facts"])


# ==============================================================
# 2. 두 번호 비교에서 가르지 못하면 판정을 낮추지 않고, 다른 번호가 낫다고 하면 낮춤
# ==============================================================
def test_undecided_comparison_does_not_lower_verdict():
    undecided = tree_service.PairChoice(reason="둘 다 맞지 않아요", better="")

    assert tree_service.prefers_other(undecided, "6307902000") is False
    assert tree_service.prefers_other(tree_service.PairChoice(reason="r", better="6307.90-2000"), "6307902000") is True
    assert tree_service.prefers_other(None, "6307902000") is True            # 호출 실패는 확인하지 못한 것이라 종전대로


# ==============================================================
# 3. 두 번호 비교에 두 번호의 주와 통칙이 전달됨
# ==============================================================
def test_pair_comparison_receives_notes_and_general_rules():
    nodes = [{"component": "I1", "code": code, "name": name, "parent": "", "level": 10}
             for code, name in (("4421999090", "기타"), ("9403609090", "기타"))]
    tree = {"nodes": nodes, "notes": {"44": "제44류 원문", "94": "마루나 지면에 놓는 것", "71": "관계없는 주"}}
    content = tree_service.pair_content(tree, "I1", "9403609090", "4421999090", "카운터 위에서 쓰는 진열대", "통칙 원문")

    assert "마루나 지면에 놓는 것" in content and "제44류 원문" in content and "통칙 원문" in content
    assert "관계없는 주" not in content and "카운터 위에서 쓰는 진열대" in content


# ==============================================================
# 4. 부의 주가 길어도 류의 주가 남음: 류 주를 먼저 붙이고 상한이 DB 의 긴 주(제11부 7,469자)보다 넉넉함
# ==============================================================
def test_chapter_note_is_not_cut_by_long_section_note():
    assert tree_service.NOTE_CHARS >= 14000 and tree_service.ASK_NOTE_CHARS >= tree_service.NOTE_CHARS
