from src.api.ratelimit import SlidingWindowLimiter, chat_limiter, login_limiter
from tests.fakes import text_reply


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_blocks_after_the_limit_and_recovers_when_the_window_passes():
    clock = FakeClock()
    limiter = SlidingWindowLimiter(max_requests=3, window_seconds=60, clock=clock)

    assert [limiter.check("a") for _ in range(3)] == [None, None, None]
    retry_after = limiter.check("a")
    assert retry_after == 60

    clock.now += 30
    assert limiter.check("a") == 30  # still blocked, and the wait time shrinks

    clock.now += 31  # first hit is now 61s old
    assert limiter.check("a") is None


def test_keys_are_counted_separately():
    limiter = SlidingWindowLimiter(max_requests=1, window_seconds=60)

    assert limiter.check("alice") is None
    assert limiter.check("alice") is not None
    assert limiter.check("bob") is None


async def test_chat_returns_429_with_retry_after_and_only_for_the_noisy_user(
    client, make_user, script_llm, monkeypatch
):
    monkeypatch.setattr(chat_limiter, "max_requests", 2)
    script_llm([text_reply("1"), text_reply("2"), text_reply("never reached"), text_reply("bob")])
    alice = await make_user("alice@example.com")
    bob = await make_user("bob@example.com")

    ok1 = await client.post("/chat", json={"message": "a"}, headers=alice)
    ok2 = await client.post("/chat", json={"message": "b"}, headers=alice)
    blocked = await client.post("/chat", json={"message": "c"}, headers=alice)
    bob_ok = await client.post("/chat", json={"message": "hi"}, headers=bob)

    assert (ok1.status_code, ok2.status_code) == (201, 201)
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert bob_ok.status_code == 201


async def test_blocked_chat_requests_never_reach_the_llm(client, make_user, script_llm, monkeypatch):
    monkeypatch.setattr(chat_limiter, "max_requests", 1)
    llm = script_llm([text_reply("only one")])
    headers = await make_user()

    await client.post("/chat", json={"message": "a"}, headers=headers)
    await client.post("/chat", json={"message": "b"}, headers=headers)

    assert len(llm.calls) == 1  # the second request was stopped before spending any tokens


async def test_login_is_limited_per_email_so_one_account_cannot_be_hammered(
    client, monkeypatch
):
    monkeypatch.setattr(login_limiter, "max_requests", 3)
    attempt = {"email": "victim@example.com", "password": "wrong-password"}

    statuses = [(await client.post("/auth/login", json=attempt)).status_code for _ in range(5)]
    other_account = await client.post(
        "/auth/login", json={"email": "someone-else@example.com", "password": "x"}
    )

    assert statuses == [401, 401, 401, 429, 429]
    assert other_account.status_code == 401  # a different account is unaffected, not locked out
