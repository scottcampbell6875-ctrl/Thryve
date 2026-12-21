import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("THRYVE_RATE_LIMIT", "off")  # the suite sends hundreds of requests a second; tests/test_security.py checks the limits

from app.ai import AI, ModelReply, Permit  # noqa: E402
from app.coaches import CoachRegistry  # noqa: E402
from app.demo import Demo  # noqa: E402
from app.engine import Engine  # noqa: E402
from app.policy import load_policy  # noqa: E402
from app.store import Store  # noqa: E402

ATHLETE = "athlete-001"


def build() -> Demo:
    policy = load_policy(ROOT / "policies")
    engine = Engine(Store(), policy, CoachRegistry.from_folder(ROOT / "policies" / "coaches", policy))
    demo = Demo(engine, ROOT / "scenarios")
    demo.reset()
    return demo


class FakeModel:
    """Stands in for Claude. `replies` maps a task id to an output, an exception, or a function of the content."""

    def __init__(self, **replies):
        self.replies, self.seen = {"wording_check": {"same_meaning": True, "problem": "none"}, **replies}, []

    def ask(self, task, content):
        self.seen.append((task.id, str(content)))
        reply = self.replies[task.id]
        if callable(reply) and not isinstance(reply, (type, Exception)):
            reply = reply(content)
        if isinstance(reply, Exception):
            raise reply
        return ModelReply(task.output.model_validate(reply), "fake-model", 10, 5)


def fake_ai(**replies) -> AI:
    return AI(FakeModel(**replies))


ALL = Permit(wording=True, understanding=True)


@pytest.fixture
def demo() -> Demo:
    return build()
