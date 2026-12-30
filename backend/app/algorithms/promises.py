"""Remove unsupported security promises from notes."""
import re

HONEST = "This lowers the risk, but no defence stops every attack."

_ABOUT = re.compile(r"(?i)\b(?:secur\w+|safe(?:ty|ly|guard\w*)?|defen[cs]\w*|attack\w*|inject\w*|malicious\w*|hijack\w*|jailbr\w+|exploit\w*"
                    r"|saniti[sz]\w+|guardrail\w*|untrusted|leak\w*|adversar\w+|vulnerab\w+|breach\w*|encrypt\w+|authenticat\w+|threat\w*"
                    r"|phishing|malware|tamper\w*|spoof\w*|xss|csrf|hack\w*|cross[- ]site|bypass\w*|trick(?:ed|s|ing)?\b|password\w*"
                    r"|(?:run|execute)[sd]? (?:\w+ )?code)")
_PROMISE = re.compile(
    r"(?i)\b(?:ensur(?:e[sd]?|ing)|guarantee[sd]?|guaranteeing)\b[^.!?]*?\b(?:cannot|can not|can't|can never|will never|will not|won't)\b"
    r"|\bguarantee[sd]?\b[^.!?]*?\b(?:safe|secure|safety|security|protected|protection)\b"
    r"|\b(?:completely|fully|entirely|totally|always|reliably|100%)\s+(?:(?:be\s+)?)(?:prevent|block|stop|protect|secure|safe|eliminat|defeat"
    r"|neutrali[sz]|immune)\w*"
    r"|\b(?:prevents|blocks|stops|eliminates|defeats|neutrali[sz]es|will prevent|will block|will stop|will eliminate)\s+(?:all|every|any)\b"
    r"|\b(?:makes?|renders?|making|rendering)\b[^.!?]{0,60}?\b(?:impossible|immune|unhackable|completely safe|completely secure|fully safe"
    r"|fully secure)\b"
    r"|\bcannot be (?:hijacked|injected|bypassed|broken|hacked|exploited|tricked|overridden|manipulated)\b"
    r"|\b(?:is|are) (?:immune|unhackable|(?:completely|fully|totally|100%|always) (?:safe|secure))\b"
    r"|\beliminates? (?:the )?(?:risk|threat|possibility)\b")
# The sentence already says the opposite.
_HONEST = re.compile(r"(?i)\b(?:no|not|never|nor|cannot|can't)\b[^.!?]{0,40}?\b(?:guarantee\w*|ensure\w*|completely|fully|entirely|always|every|all)\b"
                     r"|\b(?:no|not a single) (?:single )?(?:defen[cs]e|method|filter|technique|approach|measure|prompt)\b"
                     r"|\bimpossible to (?:guarantee|ensure|fully|completely)\b"
                     r"|n't\b[^.!?]{0,40}?\b(?:guarantee\w*|ensure\w*|completely|fully|always|every|all)\b")
_SENTENCE = re.compile(r"(?<=[.!?])(?<!e\.g\.)(?<!i\.e\.)(?<!vs\.)\s+")


def honest(text: str, topic: str = "") -> str:
    """Replace unsupported security promises with a plain warning."""
    about_topic = bool(_ABOUT.search(topic.replace("-", " ").replace("_", " ").replace(".", " ")))
    out: list[str] = []
    changed = False
    for sentence in _SENTENCE.split(text):
        promising = (not sentence.rstrip().endswith("?") and _PROMISE.search(sentence) and not _HONEST.search(sentence)
                     and (about_topic or _ABOUT.search(sentence)))
        if not promising:
            out.append(sentence)
        else:
            changed = True
            if HONEST not in out:
                out.append(HONEST)
    return " ".join(out) if changed else text


def honest_questions(questions: list, topic: str = "") -> None:
    """Apply the same promise check to interview questions."""
    for question in questions:
        for field in ("follow_ups", "strong_answer_includes"):
            values = getattr(question, field, None)
            if values:
                setattr(question, field, [honest(value, f"{topic} {question.question}") for value in values])
