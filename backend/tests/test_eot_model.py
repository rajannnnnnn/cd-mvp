"""ADR 0057: a small, fast decision model (Jev on OpenRouter) can release a turn EARLY when it is confident the customer has finished. It can never make anyone wait
longer than the rules would, any failure falls back to the rules, and it is asked only about words (no name, number or price). A fake OpenRouter stands in."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx

from salesai.config import Settings
from salesai.modules.conversations import HeuristicEOT, JevEOT
from salesai.modules.conversations.eot import EotInput

NOW = datetime(2026, 11, 26, 10, 0, tzinfo=UTC)
SETTINGS = {"max_wait_ms": 12000, "min_quiet_complete_ms": 1200, "min_quiet_incomplete_ms": 3500, "default_gap_ms": 4000}


def burst(texts, quiet_ms, *, kinds=None, ai_asked=False, first_ago_ms=None) -> EotInput:
    last = NOW - timedelta(milliseconds=quiet_ms)
    first = NOW - timedelta(milliseconds=first_ago_ms if first_ago_ms is not None else quiet_ms)
    return EotInput(texts=list(texts), kinds=kinds or ["text"] * len(texts), last_message_at=last, first_unanswered_at=first, now=NOW, gaps_ms=[],
                    settings=SETTINGS, ai_asked_question=ai_asked, message_times=[last] * len(texts))


class FakeOpenRouter:
    """Answers like Jev's Decisions API: {"answers": {"finished": {"type": "noul", "noul": p}}, "usage": {"cost": ...}}."""

    def __init__(self, p=0.95, status=200, body=None, raises=None):
        self.p, self.status, self.body, self.raises, self.requests = p, status, body, raises, []

    def client(self) -> httpx.AsyncClient:
        def handler(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            if self.raises:
                raise self.raises
            if self.body is not None:
                return httpx.Response(self.status, json=self.body)
            return httpx.Response(self.status, json={"id": "gen-dec-1", "model": "typesafe/jev-1.14-20260917", "answers": {"finished": {"type": "noul", "noul": self.p}},
                                                     "usage": {"input_tokens": 180, "output_tokens": 10, "cost": 0.0000076}})
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    def sent(self, i=0) -> dict:
        return json.loads(self.requests[i].content)


def jev(fake: FakeOpenRouter, **kw) -> JevEOT:
    return JevEOT(HeuristicEOT(), api_key="sk-or-test", client=fake.client(), **kw)


async def test_a_confident_yes_starts_the_turn_early_and_the_run_records_what_the_model_said():
    fake = FakeOpenRouter(p=0.96)
    msg = burst(["send the locatipon"], quiet_ms=700)                       # no ending mark: the rules alone would wait about 3.5 s
    assert not (await HeuristicEOT().decide(msg)).ready
    d = await jev(fake).decide(msg)
    assert d.ready and d.reason == "model_finished"
    assert d.detail["model_p"] == 0.96 and d.detail["model_cost_usd"] == 0.0000076 and d.detail["model_ms"] >= 0
    assert fake.requests[0].url == "https://openrouter.ai/api/alpha/decisions" and fake.requests[0].headers["authorization"] == "Bearer sk-or-test"


async def test_the_model_is_asked_only_after_the_short_quiet_time_and_until_then_the_check_comes_back_at_that_moment():
    fake = FakeOpenRouter()
    d = await jev(fake, after_ms=600).decide(burst(["hello"], quiet_ms=200))
    assert not d.ready and 150 <= d.wait_ms <= 400 and fake.requests == []         # not yet: look again when 600 ms of quiet have passed


async def test_an_unsure_model_never_holds_anyone_longer_than_the_rules_would():
    fake = FakeOpenRouter(p=0.2)
    msg = burst(["hi"], quiet_ms=700)
    rules = await HeuristicEOT().decide(msg)
    d = await jev(fake).decide(msg)
    assert (d.ready, d.wait_ms, d.reason) == (rules.ready, rules.wait_ms, rules.reason) and d.detail["model_p"] == 0.2    # the rules' own answer, plus what the model said
    just_under = await jev(FakeOpenRouter(p=0.84)).decide(msg)
    assert not just_under.ready                                                   # below the release probability: the rules decide


async def test_when_the_rules_are_already_ready_or_the_maximum_wait_has_come_the_model_is_not_called():
    fake = FakeOpenRouter()
    d = await jev(fake).decide(burst(["Do you have the red one?"], quiet_ms=2000))      # a clear question, quiet long enough: ready by the rules
    assert d.ready and d.reason.startswith("quiet_") and fake.requests == []
    d = await jev(fake).decide(burst(["and"], quiet_ms=900, first_ago_ms=13000))        # the shop's maximum wait
    assert d.ready and d.reason == "max_wait" and fake.requests == []


async def test_voice_notes_pictures_and_empty_messages_keep_the_rules_timing_without_a_model_call():
    fake = FakeOpenRouter()
    for kinds, texts in ((["audio"], [""]), (["image"], [""]), (["text"], ["   "])):
        msg = burst(texts, quiet_ms=800, kinds=kinds)
        assert (await jev(fake).decide(msg)) == (await HeuristicEOT().decide(msg))
    assert fake.requests == []


async def test_any_failure_falls_back_to_the_rules_and_never_raises():
    msg = burst(["send the locatipon"], quiet_ms=700)
    rules = await HeuristicEOT().decide(msg)
    for fake in (FakeOpenRouter(status=500, body={"error": "boom"}), FakeOpenRouter(raises=httpx.ReadTimeout("slow")), FakeOpenRouter(body={"answers": {}}),
                 FakeOpenRouter(body={"answers": {"finished": {"type": "noul", "noul": "yes"}}})):
        d = await jev(fake).decide(msg)
        assert (d.ready, d.wait_ms, d.reason) == (rules.ready, rules.wait_ms, rules.reason) and d.detail is None


async def test_after_five_failures_in_a_row_the_model_is_skipped_for_a_while_instead_of_slowing_every_check():
    fake = FakeOpenRouter(raises=httpx.ConnectError("down"))
    j = jev(fake)
    for i in range(7):
        await j.decide(burst([f"message {i}"], quiet_ms=700))
    assert len(fake.requests) == 5                                                 # the sixth and seventh were not even tried


async def test_the_same_words_are_asked_only_once():
    fake = FakeOpenRouter(p=0.5)
    j = jev(fake)
    for quiet in (700, 900, 1100):
        await j.decide(burst(["can you"], quiet_ms=quiet))
    assert len(fake.requests) == 1                                                 # the rechecks reuse the answer


async def test_only_the_customers_words_and_one_flag_leave_the_system():
    fake = FakeOpenRouter()
    await jev(fake).decide(burst(["I want to buy", "the blue saree"], quiet_ms=700, ai_asked=True))
    body = fake.sent()
    assert body["model"] == "typesafe/jev-1.14" and set(body) == {"model", "state", "questions"}
    assert set(body["state"]) == {"messages_just_received", "the_shop_just_asked_the_customer_a_question", "seconds_since_the_last_message"}
    assert body["state"]["messages_just_received"] == ["I want to buy", "the blue saree"] and body["state"]["the_shop_just_asked_the_customer_a_question"] is True
    assert body["questions"]["finished"]["type"] == "noul" and set(body["questions"]["finished"]["criteria"]) == {"true", "false"}


def _settings(**kw) -> Settings:
    base = dict(role="api", database_url="postgresql://x/x", system_database_url="postgresql://x/x", jwt_secret="j" * 32, otp_secret="o" * 32)
    return Settings(_env_file=None, **{**base, **kw})


def test_the_model_is_on_by_default_with_the_models_key_when_that_is_an_openrouter_key_and_off_without_any_key():
    s = _settings()
    assert s.eot_provider == "jev" and s.eot_model == "typesafe/jev-1.14" and s.eot_release_p == 0.85 and s.eot_key == ""         # no key: the rules decide
    assert _settings(openai_compat_api_key="sk-or-x", openai_compat_base_url="https://openrouter.ai/api/v1").eot_key == "sk-or-x"
    assert _settings(openai_compat_api_key="gsk-x", openai_compat_base_url="https://api.groq.com/openai/v1").eot_key == ""         # a Groq key is not an OpenRouter key
    assert _settings(eot_api_key="sk-or-own", openai_compat_api_key="gsk-x", openai_compat_base_url="https://api.groq.com/openai/v1").eot_key == "sk-or-own"
