"""
test_throttle.py - the per-minute rate limits: the limiter itself, the 429 answer, the maintenance switch, the "who is the client address"
rule, and an INVENTORY: every route of the app has exactly one limit class, and it is the class written in the table below. A new endpoint fails the build
until someone decides how often it may be called (same idea as tests/test_route_access.py).
"""
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.api import deps, throttle
from app.api.throttle import Registry
from app.auth import AuthUser
from app.limits import RateLimits
from app.main import app
from app.ratelimit import SlidingWindowLimiter
from app.settings import get_settings


# ---------------------------------------------------------------- the limiter

class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def test_allows_up_to_the_limit_then_says_how_long_to_wait():
    clock = Clock()
    lim = SlidingWindowLimiter(3, 60, clock)
    assert [lim.hit("a") for _ in range(3)] == [0.0, 0.0, 0.0]
    clock.now += 10
    wait = lim.hit("a")
    assert 49.9 < wait <= 50.0                       # the oldest request leaves the window 60 s after it was made, i.e. 50 s from now


def test_the_window_slides_a_request_at_a_time():
    clock = Clock()
    lim = SlidingWindowLimiter(2, 60, clock)
    assert lim.hit("a") == 0 and (clock.__setattr__("now", clock.now + 30) or True) and lim.hit("a") == 0
    assert lim.hit("a") > 0
    clock.now += 31                                  # the first request is now 61 s old: one place is free again, not two
    assert lim.hit("a") == 0
    assert lim.hit("a") > 0


def test_a_refused_request_is_not_counted():
    clock = Clock()
    lim = SlidingWindowLimiter(1, 60, clock)
    assert lim.hit("a") == 0
    for _ in range(50):
        assert lim.hit("a") > 0                      # hammering does not extend the wait
    clock.now += 60
    assert lim.hit("a") == 0


def test_keys_do_not_share_a_budget():
    lim = SlidingWindowLimiter(1, 60, Clock())
    assert lim.hit("a") == 0 and lim.hit("b") == 0 and lim.hit("a") > 0 and lim.hit("b") > 0


def test_idle_keys_are_forgotten_so_memory_stays_bounded():
    clock = Clock()
    lim = SlidingWindowLimiter(5, 60, clock, max_keys=100)
    for i in range(100):
        lim.hit(f"k{i}")
    clock.now += 61
    lim.hit("fresh")                                 # over max_keys: the sweep drops the 100 idle keys
    assert len(lim._events) <= 2


# ---------------------------------------------------------------- through the real app

def tiny(public=2, read=3, job=2, clock=None):
    throttle.reset_registry(Registry(RateLimits(public_per_ip=public, read_per_user=read, job_per_user=job), clock=clock or Clock()))


def test_public_routes_are_limited_per_address_with_retry_after():
    tiny(public=2)
    c = TestClient(app)
    assert c.get("/models").status_code == 200 and c.get("/models").status_code == 200
    r = c.get("/models")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1 and "try again in" in r.json()["detail"]


def test_a_spoofed_forwarded_for_header_does_not_change_the_address():
    """We key on request.client.host only. (In production uvicorn rewrites it from X-Forwarded-For for the trusted proxy ONLY.)"""
    tiny(public=2)
    c = TestClient(app)
    assert c.get("/models", headers={"X-Forwarded-For": "1.1.1.1"}).status_code == 200
    assert c.get("/models", headers={"X-Forwarded-For": "2.2.2.2"}).status_code == 200
    assert c.get("/models", headers={"X-Forwarded-For": "3.3.3.3"}).status_code == 429


def test_each_class_has_its_own_budget(monkeypatch):
    tiny(public=1, read=2, job=1)
    async def user():
        return AuthUser(id="u1", email="a@x.com", email_verified=True, dev=True)
    app.dependency_overrides[deps.optional_auth_user] = user
    try:
        c = TestClient(app)
        assert c.get("/models").status_code == 200 and c.get("/models").status_code == 429       # public used up...
        assert c.get("/me").status_code == 200 and c.get("/me").status_code == 200                # ...read is a separate budget
        assert c.get("/me").status_code == 429
        assert c.post("/keys/test", headers={"X-LLM-Key": "k"}).status_code != 429                # job budget untouched by the reads
    finally:
        app.dependency_overrides.pop(deps.optional_auth_user, None)


def test_two_users_do_not_share_a_budget():
    tiny(read=1)
    who = {"id": "u1"}
    async def user():
        return AuthUser(id=who["id"], dev=True)
    app.dependency_overrides[deps.optional_auth_user] = user
    try:
        c = TestClient(app)
        assert c.get("/me").status_code == 200 and c.get("/me").status_code == 429
        who["id"] = "u2"
        assert c.get("/me").status_code == 200                                                     # the second user is unaffected
    finally:
        app.dependency_overrides.pop(deps.optional_auth_user, None)


def test_the_limit_resets_when_the_window_passes():
    clock = Clock()
    tiny(public=1, clock=clock)
    c = TestClient(app)
    assert c.get("/models").status_code == 200 and c.get("/models").status_code == 429
    clock.now += 61
    assert c.get("/models").status_code == 200


def test_maintenance_switch_pauses_job_routes_but_not_reads(monkeypatch):
    async def user():
        return AuthUser(id="u1", dev=True)
    app.dependency_overrides[deps.optional_auth_user] = user
    monkeypatch.setattr(get_settings(), "maintenance", True)
    try:
        c = TestClient(app)
        r = c.post("/keys/test", headers={"X-LLM-Key": "k"})
        assert r.status_code == 503 and "maintenance" in r.json()["detail"] and r.headers["Retry-After"] == "300"
        assert c.get("/me").status_code == 200 and c.get("/models").status_code == 200
    finally:
        app.dependency_overrides.pop(deps.optional_auth_user, None)


# ---------------------------------------------------------------- the inventory

CLASS_OF = {
    ("GET", "/health"): "public", ("GET", "/health/db"): "public", ("GET", "/models"): "public",
    ("GET", "/me/data"): "read", ("DELETE", "/me/data"): "read", ("DELETE", "/roadmaps/{roadmap_id}/content"): "read",
    ("GET", "/me"): "read", ("GET", "/roadmaps"): "read", ("GET", "/roadmaps/{roadmap_id}"): "read", ("GET", "/roadmaps/{roadmap_id}/path"): "read",
    ("GET", "/roadmaps/{roadmap_id}/stages"): "read", ("GET", "/roadmaps/{roadmap_id}/stages/{stage_id}"): "read",
    ("GET", "/roadmaps/{roadmap_id}/prepare_estimate"): "read", ("PUT", "/roadmaps/{roadmap_id}/progress/{concept_id}"): "read", ("GET", "/jobs/{job_id}"): "read",
    ("POST", "/keys/test"): "job", ("POST", "/roadmaps/profile"): "job", ("POST", "/roadmaps"): "job",
    ("POST", "/roadmaps/{roadmap_id}/resolve"): "job", ("POST", "/roadmaps/{roadmap_id}/path"): "job", ("POST", "/roadmaps/{roadmap_id}/run"): "job",
    ("POST", "/roadmaps/{roadmap_id}/prepare"): "job", ("POST", "/roadmaps/{roadmap_id}/fill_gaps"): "job",
    ("POST", "/nodes/{concept_id}/regenerate"): "job", ("POST", "/jobs/{job_id}/retry"): "job",
    ("GET", "/projects"): "read", ("GET", "/projects/{project_id}"): "read",
    ("GET", "/projects/repos"): "job", ("POST", "/projects"): "job", ("POST", "/projects/{project_id}/continue"): "job",
    ("POST", "/projects/{project_id}/questions"): "job", ("POST", "/projects/{project_id}/questions/{question_id}/reason"): "job",
    ("GET", "/subjects/plans/{roadmap_id}"): "read", ("POST", "/subjects/find"): "job", ("POST", "/subjects/match"): "job",
    ("POST", "/subjects/build"): "job", ("POST", "/subjects/plans/{roadmap_id}/continue"): "job",
    ("POST", "/subjects/plans/{roadmap_id}/stop"): "job", ("POST", "/subjects/plans/{roadmap_id}/stages/{stage}/notes"): "job",
    ("GET", "/subjects/plans/{roadmap_id}/pack"): "read", ("GET", "/subjects/plans/{roadmap_id}/pack/{stage}/{part}"): "read",
    ("POST", "/subjects/plans/{roadmap_id}/pack/{stage}/{part}"): "job",
}


def limit_classes(dependant) -> list[str]:
    found = []
    for d in dependant.dependencies:
        if getattr(d.call, "limit_class", None):
            found.append(d.call.limit_class)
        found.extend(limit_classes(d))
    return found


def routes_with_classes() -> dict[tuple[str, str], list[str]]:
    out: dict[tuple[str, str], list[str]] = {}

    def walk(routes, prefix):
        for r in routes:
            if isinstance(r, APIRoute):
                for m in r.methods:
                    if m not in ("HEAD", "OPTIONS"):
                        out[(m, prefix + r.path)] = limit_classes(r.dependant)
            elif hasattr(r, "original_router"):
                walk(r.original_router.routes, prefix + (r.include_context.prefix or ""))

    walk(app.routes, "")
    return out


def test_every_route_has_exactly_the_limit_class_written_in_the_table():
    """If this fails you added an endpoint: give it `dependencies=[Depends(rate_limit("public" | "read" | "job"))]` and add it to CLASS_OF."""
    actual = routes_with_classes()
    assert len(actual) >= 20, "the route walk found almost nothing, so this test would pass on an empty set"
    assert set(actual) == set(CLASS_OF), f"not in the table: {sorted(set(actual) - set(CLASS_OF))}; in the table but gone: {sorted(set(CLASS_OF) - set(actual))}"
    for route, classes in actual.items():
        assert classes == [CLASS_OF[route]], f"{route}: has {classes}, the table says {CLASS_OF[route]}"


def test_routes_that_start_work_are_never_in_the_cheap_classes():
    """A route that starts a job or an LLM call must be in the strict class (an easy mistake when copying a decorator)."""
    for (method, path), kind in CLASS_OF.items():
        if method == "POST" and path != "/jobs/{job_id}/retry" or path in ("/jobs/{job_id}/retry",):
            assert kind == "job", (method, path)
