"""발표 시연용 상담 시나리오. 사이드바의 접힌 칸에서 정해 둔 문장을 한 단계씩 보냅니다.

- 답을 만들어 두거나 번호를 고르지 않습니다. 첫 질문은 '질문하기'와 같은 요청으로, 뒤의 말은 맨 아래 입력창과 같은 경로로 보냅니다.
- 한 번 누르면 한 번만 보냅니다(자동으로 이어서 실행하지 않음). 문장은 칸에서 고쳐서 보낼 수 있습니다.
- simple_project_graph 화면에만 있습니다.
"""

from time import perf_counter

import streamlit as st

from .result_view import RULE_MAX_FOLLOWUPS, QuestionRequest, followups_used, new_consultation, reviewed_rows, tree_open

FIRST = "demo_first"
AFTER_REVIEW = True                                                   # 번호를 정리해 트리가 닫힌 뒤에만 켜는 단계
MORE = ("잘 모르겠어요", "그건 어떤 자료에서 뭘 확인하면 돼요?")             # 프로그램이 되물은 것에 따라 골라 누르는 답
SCENARIOS: dict[str, dict] = {
    "1. 레드 와인 (후보 트리 → 세율)": {
        "first": "와인을 수입하려는데 HS 코드는 무엇인가요?",
        "steps": [("물품 정보 (가상 설명서)", "신선한 포도를 발효한 레드와인이고 거품이 없는 비발포성이에요. 750ml 유리병, 알코올 13.5%, 주정 강화는 안 했어요."),
                  ("후속: 기본·협정 세율 (번호 정리 뒤)", "기본 관세율과 WTO 협정세율은 얼마예요?", AFTER_REVIEW),
                  ("후속: 한미 FTA (번호 정리 뒤)", "미국산이면 한미 FTA 세율은 얼마예요?", AFTER_REVIEW)],
        "guide": "② 뒤에 트리에서 번호를 직접 고르고 **이 번호로 정리하기**를 눌러요. 결과에서 물품 설명 작성을 보여 준 뒤 ③④를 눌러요(트리가 열려 있으면 세율을 답하지 못해서 꺼 둬요).",
    },
    "2. 운동화 (재질을 모르는 상황)": {
        "first": "운동화를 수입하려고 합니다.",
        "steps": [("재질을 모름", "바닥이랑 윗부분이 뭘로 되어 있는지 잘 모르겠어요."),
                  ("확인 방법 질문", "어떤 자료에서 뭘 확인하면 돼요?"),
                  ("설명서 확인 (가상)", "제품 설명서를 확인했어요. 용도는 달리기 훈련용 스포츠화, 갑피는 폴리에스테르 메시 원단, 바닥은 고무, 발목을 덮지 않아요.")],
        "guide": "설명서를 알려 준 뒤 트리에서 번호를 골라 **이 번호로 정리하기**를 눌러요.",
    },
    "3. 주스 (정보 부족 → 확인 필요)": {
        "first": "주스를 수입하려는데 HS 코드를 알려 주세요.",
        "steps": [("어떤 주스인지 모름", "어떤 과일로 만든 건지는 잘 모르겠어요."),
                  ("확인 방법 질문", "어떤 자료를 확인해야 해요?")],
        "guide": "트리에서 아무 번호나 하나 골라 **이 번호로 정리하기**를 누르면, 정보가 모자란 상태의 검토 판정을 보여 줄 수 있어요. 판정은 실행할 때마다 다를 수 있어요.",
    },
    "4. 결정 사례 관계 조회 (Multi-hop)": {
        "first": "고시 연번 666과 같은 종전공문을 인용한 재변경 후보가 있나요?",
        "steps": [],
        "guide": "물품 상담이 아니라 결정 사례를 묻는 질문이에요. 답변에서 연결된 결정(666 → 440)을 확인해요. '후보'이며 확정된 재변경이 아니에요.",
    },
}


def start(key: str) -> None:
    """첫 질문: 새 상담으로 비우고 질문 칸에 문장을 넣은 뒤 이번 실행에서 보내게 맡김."""
    text: str = st.session_state.get(key, "").strip()

    if text:
        new_consultation()
        st.session_state["question_text"] = text
        st.session_state[FIRST] = text


def say(text_or_key: str, is_key: bool) -> None:
    """이어 말하기: 맨 아래 입력창 제출과 같은 자리(typed_said)에 맡김."""
    text: str = (st.session_state.get(text_or_key, "") if is_key else text_or_key).strip()

    if text:
        st.session_state["typed_said"] = text
        st.session_state.setdefault("demo_sent", set()).add(sent_mark(text))


def sent_mark(text: str) -> tuple:
    """이번 상담에서 보낸 문장 표시. 새 질문은 상담 ID 가 바뀌어 다시 보낼 수 있음."""
    return st.session_state.get("trade_session"), text.strip()


def was_sent(text: str) -> bool:
    return sent_mark(text) in st.session_state.get("demo_sent", set())


def demo_request() -> QuestionRequest | None:
    """시연 칸에서 첫 질문 버튼을 누른 실행에서만 새 질문 요청을 돌려줌."""
    text: str = st.session_state.pop(FIRST, "")
    return QuestionRequest(question=text, search_only=False, started=perf_counter()) if text else None


def render_demo_scenarios(box) -> None:
    """사이드바 칸. 이번 답변을 저장한 뒤에 그려야 후속 버튼이 바로 켜짐."""
    result: dict = st.session_state.get("result") or {}
    talking: bool = bool(result.get("question")) and "error" not in result
    closed: bool = not talking or followups_used() >= RULE_MAX_FOLLOWUPS

    with box.expander("시연용 상담 시나리오", expanded=False):
        name: str = st.selectbox("물품", list(SCENARIOS), key="demo_scenario")
        scenario: dict = SCENARIOS[name]
        st.caption(scenario["guide"])
        first_key: str = f"demo_text_{name}_first"
        st.text_area("① 최초 질문", value=scenario["first"], key=first_key, height=80)
        st.button("① 보내기 (새 상담)", key=f"demo_send_{name}_first", on_click=start, args=(first_key,), type="primary")

        for number, (label, text, *after_review) in enumerate(scenario["steps"], 2):
            key: str = f"demo_text_{name}_{number}"
            st.text_area(f"{'②③④⑤'[number - 2]} {label}", value=text, key=key, height=80)
            sent: bool = was_sent(st.session_state[key])                                  # 두 번 눌러 같은 답이 겹치지 않게 끔 (문장을 고치면 다시 켜짐)
            waiting: bool = bool(after_review) and (tree_open() or not reviewed_rows(result))
            st.button(f"{'②③④⑤'[number - 2]} {'보냄 ✓' if sent else '보내기'}", key=f"demo_send_{name}_{number}", on_click=say, args=(key, True),
                      disabled=closed or waiting or sent)

        st.caption("프로그램이 되물으면 골라 누르거나, 아래 입력창에 직접 써도 돼요.")

        for number, text in enumerate(MORE):
            st.button(text, key=f"demo_more_{number}", on_click=say, args=(text, False), disabled=closed or was_sent(text))
