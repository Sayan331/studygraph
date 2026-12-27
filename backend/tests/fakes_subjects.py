"""
fakes_subjects.py - a fake model for the subject form, good or deliberately badly behaved, for the tests and for local screenshot runs.

Why this file exists: no test may call a real model. The fake answers the three steps the way a model might, and each test can make it obey an
order it found in the text, invent a quote, leave a reason out, name a subject twice, or send back something that is not the asked shape.
"""
import json

from app.llm import gateway

JOB = ("We are hiring a backend engineer. You will build REST APIs in Python, design relational databases and debug operating systems issues. "
       "Experience with retrieval pipelines is a plus.")


def found(name: str, quote: str, **more) -> dict:
    return {"name": name, "quote": quote} | more


def data_of(user: str, tag: str) -> str:
    """What the message holds inside <tag>."""
    if f"<{tag}" not in user:
        return ""
    return user.split(f"<{tag}", 1)[1].split(">\n", 1)[1].split(f"\n</{tag}>", 1)[0]


class FakeSubjectModel:
    def __init__(self) -> None:
        self.answers: dict[str, object] = {
            "SubjectsAnswer": {"subjects": [found("Python", "REST APIs in Python"), found("Databases", "relational databases"),
                                            found("Operating Systems", "operating systems")]},
            "PersonalAnswer": {"raised": [], "added": []},
        }
        self.requests: list[dict] = []
        self.script = lambda _step, _user: None          # an LLMError kind to fail a request

    def calls(self, step: str) -> list[dict]:
        return [r for r in self.requests if r["step"] == step]

    def sent(self) -> str:
        return "\n".join(r["system"] + "\n" + r["user"] for r in self.requests)

    async def request(self, **kwargs) -> gateway.LLMResult:
        system, user = kwargs["messages"][0]["content"], kwargs["messages"][1]["content"]
        step = json.loads(system.split("It must match this JSON Schema:\n")[1])["title"]
        how = self.script(step, user)
        self.requests.append({"step": step, "system": system, "user": user})
        if how:
            raise gateway.LLMError(f"Fake failure ({how}).", how)
        answer = self.answer(step, user)
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return gateway.LLMResult(text=text, model=kwargs["model"], tokens_in=1, tokens_out=1, seconds=0.0, finish_reason="stop")

    def answer(self, step: str, user: str):
        if step == "ExtraNotesAnswer" and step not in self.answers:
            listed = [json.loads(line) for line in data_of(user, "topics").splitlines()]
            return {"topics": [{"title": t["title"], "description": f"What {t['title']} is.", "why_it_matters": "It is asked for.",
                                "relates_to": "It builds on the rest.",
                                "questions": [{"question": f"How does {t['title']} work?", "strong_answer_includes": ["The idea"]}]}
                               for t in listed]}
        answer = self.answers[step]
        return answer(user) if callable(answer) else answer


def install(monkeypatch) -> FakeSubjectModel:
    fake = FakeSubjectModel()
    monkeypatch.setattr(gateway, "_request", fake.request)
    return fake
