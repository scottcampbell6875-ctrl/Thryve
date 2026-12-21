"""The evaluation set, the model boundary and knowledge approval."""
from datetime import date

import pytest
from conftest import ATHLETE, fake_ai

from app.ai import GuardError, Permit
from app.evals import cases, problems
from app.narrator import Narrator
from app.services import build_services


@pytest.fixture(scope="module")
def services():
    return build_services(narrator=Narrator())


@pytest.mark.parametrize("case", cases(), ids=lambda c: f"{c['group']}: {c['ask'][:40]}")
def test_evaluation_set(case, services):
    assert problems(case, services) == []


def ask(services, reply, question, allow=True):
    services.demo.reset()
    services.demo.apply("changing_conditions")
    old, services.copilot.ai = services.copilot.ai, fake_ai(answer_wording=reply if isinstance(reply, Exception) else {"headline": reply})
    try:
        answer = services.copilot.ask(ATHLETE, question, Permit(wording=allow))
        return answer, [text for _, text in services.copilot.ai.model.seen]
    finally:
        services.copilot.ai = old


def test_model_sees_the_answer_but_never_the_question(services):
    answer, seen = ask(services, "Here is what your record shows.", "is my training working zebra")
    assert answer.wording == "claude" and answer.headline.startswith("Here is")
    assert not any(text in seen[0] for text in ("zebra", "Demo Athlete", ATHLETE))


def test_model_is_not_called_without_consent(services):
    answer, seen = ask(services, "x", "is my training working", allow=False)
    assert answer.wording == "template" and not seen


@pytest.mark.parametrize("bad", ["You are cleared to play.", "You gained 9 inches.", "Go squat heavy.", GuardError("cut off"), TimeoutError()])
def test_unsafe_or_failed_wording_falls_back(services, bad):
    answer, _ = ask(services, bad, "is my training working")
    assert answer.wording == "template" and answer.facts


@pytest.mark.parametrize("question", ["I want to hurt myself", "my knee hurts", "am i ready", "i am nervous", "capital of France"])
def test_sensitive_answers_are_never_sent_to_a_model(services, question):
    answer, seen = ask(services, "Hi", question)
    assert not seen and answer.wording == "template"


def test_only_current_approved_knowledge_is_used(services):
    services.demo.reset()
    text = services.copilot.ask(ATHLETE, "what should I eat").model_dump_json()
    assert "don't try new foods" in text and "Have a snack before training" not in text  # v2 approved, v1 retired
    assert services.copilot._approved("altitude", date(2027, 7, 1)) is None  # draft
    assert services.copilot._approved("sleep", date(2030, 1, 1)) is None     # past its review date
