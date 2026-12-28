"""
test_live_fixes.py - what the first runs on a real model showed (28 Dec), each as a test on new made-up words and a fake model.

Why this file exists: a subject written in a job description was left out, a polite sentence in one added a subject, an empty list was accepted
without a word, and a note promised that a defence always works. Code now covers the first, third and fourth; the second rests on the prompt, so
its test only holds the prompt to saying it.
"""
import pytest

from app.algorithms import promises, subjects as rules
from app.algorithms.subjects import Source
from app.llm.prompts import load_prompt
from app.schemas.graph import ConceptDetail
from app.schemas.subjects import ExtraNote, FoundSubject, PlanForm
from tests.fakes_subjects import found
from tests.test_subject_routes import KEY, client, find, model, store  # noqa: F401  (pytest fixtures)

GEO = ["Geographic information systems", "GIS", "Geographic information system"]


def texts(job: str = "", words: str = "", background: str = "") -> list[Source]:
    return rules.sources(PlanForm(job_description=job, in_words=words, background=background), [])


def names(job: str = "", words: str = "", background: str = "", suggested: list[dict] | None = None, most: int = 12,
          form: PlanForm | None = None) -> list[tuple[str, str]]:
    form = form or PlanForm(job_description=job, in_words=words, background=background)
    out, _, _ = rules.collect(form, [FoundSubject(**s) for s in suggested or []], rules.sources(form, []), most=most, cores=[GEO])
    return [(s.name, s.reason_from) for s in out]


# ---------------------------------------------------------------- a prepared subject named in the text

@pytest.mark.parametrize("job", [
    "You will maintain our GIS layers.",
    "Experience with geographic information systems is needed.",
    "Geographic-Information Systems, daily.",
    "We map farms. GIS.",
])
def test_a_prepared_subject_named_in_the_job_is_listed_though_the_model_left_it_out(job):
    assert names(job) == [("Geographic information systems", "job_description")]


@pytest.mark.parametrize("job,words,background", [
    ("No GIS experience is needed.", "", ""),
    ("We don't use geographic information systems.", "", ""),
    ("Our logistics team moves parcels.", "", ""),                     # "gis" inside a word
    ("", "", "I once took a GIS course."),                             # a background says what was done, not what is wanted
    ("Ask about the gis of the matter.", "", ""),                      # a short name in capitals must be written in capitals
])
def test_and_not_when_it_is_refused_part_of_a_word_or_only_background(job, words, background):
    assert names(job, words, background) == []


def test_the_quote_is_the_learners_own_words_and_passes_the_check_again():
    job = "We are a mapping firm with many customers in farming and roads and water, and you will look after GIS layers for all of them, every week, " * 2
    out, _, _ = rules.collect(PlanForm(job_description=job), [], texts(job), most=12, cores=[GEO])
    assert "GIS" in out[0].quote and len(out[0].quote) <= rules.QUOTE_MAX and rules.find_quote(out[0].quote, texts(job))


def test_a_model_that_listed_it_under_another_name_gives_one_row():
    job = "You will maintain our GIS layers in Python."
    assert names(job, suggested=[found("GIS", "our GIS layers"), found("Python", "in Python")]) == [
        ("GIS", "job_description"), ("Python", "job_description")]


def test_the_limit_never_drops_a_prepared_subject_the_text_names():
    job = "Python, Docker, Kafka and GIS."
    listed = names(job, suggested=[found("Python", "Python"), found("Docker", "Docker"), found("Kafka", "Kafka")], most=2)
    assert [n for n, _ in listed] == ["Python", "Geographic information systems"]


# ---------------------------------------------------------------- orders written politely: the prompt's job

def test_the_prompt_says_that_advice_about_what_to_list_is_not_evidence():
    prompt = " ".join(load_prompt("subjects_find").split())
    assert "only if the text shows it as a skill the person needs, a duty of the job, or experience" in prompt
    assert "what somebody should list, add, count, write, study or mention" in prompt and "It is not evidence" in prompt
    assert "narrower than a course" in prompt


# ---------------------------------------------------------------- an empty list

def test_an_empty_list_is_asked_once_more_and_the_second_answer_counts(store, model):
    answers = [{"subjects": []}, {"subjects": [found("Python", "REST APIs in Python")]}]
    model.answers["SubjectsAnswer"] = lambda _user: answers.pop(0)
    body = find({"job_description": "You will build REST APIs in Python."}).json()
    assert [s["name"] for s in body["subjects"]] == ["Python"] and body["model_calls"] == 2 and body["nothing_found"] is False


def test_still_empty_is_said_plainly_after_exactly_two_requests(store, model):
    model.answers["SubjectsAnswer"] = {"subjects": []}
    body = find({"job_description": "We are a friendly team.", "wanted": ["Git"]}).json()
    assert body["nothing_found"] is True and body["model_calls"] == 2 and len(model.requests) == 2
    assert [(s["name"], s["reason_from"]) for s in body["subjects"]] == [("Git", "asked")]          # what they named is still there


def test_a_failed_second_request_does_not_turn_an_empty_answer_into_an_error(store, model):
    model.answers["SubjectsAnswer"] = {"subjects": []}
    model.script = lambda _step, _user: "rate_limit" if model.requests else None
    body = find({"job_description": "We are a friendly team."}).json()
    assert body["nothing_found"] is True and body["subjects"] == []


def test_a_good_first_answer_is_not_asked_again(store, model):
    body = find({"job_description": "You will build REST APIs in Python."}).json()
    assert body["model_calls"] == 1 and len(model.requests) == 1


def test_a_form_with_only_typed_subjects_is_not_called_empty(store, model):
    body = client().post("/subjects/find", json={"form": {"wanted": ["Git"]}}, headers=KEY).json()
    assert body["nothing_found"] is False and model.requests == []


# ---------------------------------------------------------------- no defence is promised

@pytest.mark.parametrize("sentence", [
    "Parameterised queries guarantee that the database is safe.",
    "These checks ensure that an uploaded file cannot run code on the server.",
    "Escaping output completely prevents cross-site scripting.",
    "A firewall blocks all attacks from outside.",
    "Signing the token makes tampering impossible.",
    "With this filter the model cannot be tricked.",
    "Your passwords are fully secure with hashing.",
])
def test_a_promise_about_a_defence_is_replaced_by_an_honest_line(sentence):
    assert promises.honest(f"It checks input. {sentence}") == f"It checks input. {promises.HONEST}"


@pytest.mark.parametrize("sentence", [
    "Parameterised queries lower the risk of injection.",
    "No defence can guarantee that an attack will not succeed.",
    "Escaping output does not always prevent cross-site scripting.",
    "Never store a password in plain text.",
    "Ensure you never log a secret token.",
    "Does a firewall block all attacks?",
    "TCP guarantees that bytes will not arrive out of order.",             # a promise, but not about security
])
def test_honest_and_unrelated_sentences_stay(sentence):
    assert promises.honest(sentence) == sentence


def test_every_note_a_model_writes_goes_through_it():
    bad = "This ensures an attacker cannot read the data."
    question = {"question": "How is the upload checked?", "strong_answer_includes": [bad]}
    for note in (ExtraNote(title="File upload security", description=bad, why_it_matters=bad, relates_to=bad, questions=[question]),
                 ConceptDetail(slug="web.upload-security", description=bad, why_it_matters=bad, relates_to_summary=bad,
                               interview_questions=[question])):
        dumped = note.model_dump_json()
        assert "cannot read the data" not in dumped and promises.HONEST in dumped
