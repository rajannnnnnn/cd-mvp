"""`python -m salesai doctor`: the check the founder runs after filling in the configuration, before and after starting the stack.
Each check says what it found and what to do about it; a failed one makes the command exit non-zero. Nothing it does changes data."""
from __future__ import annotations

from salesai.config import Settings
from salesai.doctor import Check, render, run_checks


def by_name(checks: list[Check]) -> dict[str, Check]:
    return {c.name: c for c in checks}


async def test_a_working_setup_passes_the_database_and_separation_checks(rt, pg_urls):
    checks = by_name(await run_checks(rt.settings))
    assert checks["database"].status == "ok", checks["database"]
    assert checks["migrations"].status == "ok", checks["migrations"]
    assert checks["separation"].status == "ok", checks["separation"]


async def test_the_stand_in_model_is_reported_as_not_a_real_model(rt):
    c = by_name(await run_checks(rt.settings))["model"]
    assert c.status == "skip" and "stand-in" in c.detail


async def test_optional_services_that_are_not_configured_are_skipped_with_a_hint(rt):
    checks = by_name(await run_checks(rt.settings))
    assert checks["email"].status == "skip" and "SMTP_HOST" in checks["email"].hint
    assert checks["meta"].status == "skip"


async def test_an_unreachable_database_fails_with_what_to_check(rt):
    broken = rt.settings.model_copy(update={"database_url": "postgresql://nobody:x@127.0.0.1:1/none"})
    c = by_name(await run_checks(broken))["database"]
    assert c.status == "fail" and "DATABASE_URL" in c.hint


async def test_a_model_key_that_does_not_work_fails_and_says_which_step(rt, monkeypatch):
    from salesai.modules.agent.llm import factory
    class Boom:
        async def generate(self, req, schema):
            raise RuntimeError("401 invalid api key")
    monkeypatch.setattr(factory, "make_llm", lambda s: factory.StageRouter({}, default=Boom()))
    s = rt.settings.model_copy(update={"llm_provider": "openai_compat"})
    c = by_name(await run_checks(s))["model"]
    assert c.status == "fail" and "401" in c.detail and "LLM_PROVIDER" in c.hint


def test_render_lists_every_check_and_the_exit_code_follows_failures():
    cs = [Check("a", "ok", "fine"), Check("b", "skip", "not set", "set X"), Check("c", "fail", "broken", "fix Y")]
    text, code = render(cs)
    assert "a" in text and "set X" in text and "fix Y" in text and code == 1
    assert render(cs[:2])[1] == 0


def test_the_command_is_wired_and_documented():
    import pathlib
    main = (pathlib.Path(__file__).parents[1] / "src" / "salesai" / "__main__.py").read_text()
    assert '"doctor"' in main
    assert "doctor" in (pathlib.Path(__file__).parents[2] / "docs" / "GO_LIVE_CHECKLIST.md").read_text()
    assert Settings  # imported: the command reads the same settings the services do


# ---------------------------------------------------------------- the deployment check (`doctor <role> --deploy`): a deployment is not done until every real call works

async def test_the_agents_deployment_check_fails_without_a_real_model_call(rt):
    agent = rt.settings.model_copy(update={"role": "worker", "worker_queues": "conversation.turns"})
    c = by_name(await run_checks(agent, deploy=True))
    assert c["model"].status == "fail" and "stand-in" in c["model"].detail            # the stand-in model is a skip in the plain doctor and a failure here
    assert set(c) == {"database", "migrations", "model", "pictures"}            # one model call; picture reading is not probed at start-up


async def test_each_part_is_checked_for_what_it_needs_and_nothing_can_be_skipped(rt):
    api = by_name(await run_checks(rt.settings.model_copy(update={"role": "api"}), deploy=True))
    assert set(api) == {"database", "migrations", "pictures"}, api          # pings only (ADR 0083); the shop API only queues mail: no SES check, no SES key
    assert all(c.status == "ok" for n, c in api.items() if n != "pictures"), api
    mig = by_name(await run_checks(rt.settings.model_copy(update={"role": "migrate"}), deploy=True))
    assert set(mig) == {"database", "migrations", "separation"} and all(c.status == "ok" for c in mig.values())   # the login separation (INV-1) once, in the migration
    assert not any(c.status == "skip" for c in api.values())


async def test_pictures_not_in_s3_fail_every_deployment_even_in_dev(rt):
    # founder, 11 Dec 2026: S3 is mandatory; pictures kept in the database (the tests' setting) never deploy
    for role in ({"role": "api"}, {"role": "worker", "worker_queues": "conversation.turns"}, {"role": "worker", "worker_queues": "outbound.actions"}):
        c = by_name(await run_checks(rt.settings.model_copy(update={**role, "env": "dev", "media_storage": "db"}), deploy=True))
        assert c["pictures"].status == "fail" and "S3" in c["pictures"].detail, role


async def test_mail_not_in_ses_fails_every_mail_sending_part_even_in_dev(rt):
    # founder, 12 Dec 2026: SES is mandatory; the parts that send mail cannot deploy without it, and every missing value is named
    bare = {"env": "dev", "email_transport": "smtp", "ses_region": "", "ses_access_key_id": "", "ses_secret_access_key": "",
            "alert_email_from": "", "alert_email_to": ""}
    for part in ("gateway", "agent"):             # their timers send no mail and no alerts: not asked for SES or an alert address
        c = by_name(await run_checks(rt.settings.model_copy(update={"role": "scheduler", "scheduler_component": part, **bare}), deploy=True))
        assert "email" not in c and "alerts" not in c, part
    c = by_name(await run_checks(rt.settings.model_copy(update={"role": "scheduler", "scheduler_component": "web", **bare}), deploy=True))      # the web part's timers send it
    assert c["email"].status == "fail"
    for name in ("EMAIL_TRANSPORT=ses", "SES_REGION", "SES_ACCESS_KEY_ID", "SES_SECRET_ACCESS_KEY", "ALERT_EMAIL_FROM", "ALERT_EMAIL_TO"):
        assert name in c["email"].detail, name
    c = by_name(await run_checks(rt.settings.model_copy(update={"role": "admin", **bare, "admin_email_from": "", "admin_1_email": ""}), deploy=True))
    assert c["email"].status == "fail"                                    # the console sends its sign-in codes: asked for ITS sender and recipient
    for name in ("SES_REGION", "SES_ACCESS_KEY_ID", "SES_SECRET_ACCESS_KEY", "ADMIN_EMAIL_FROM", "ADMIN_1_EMAIL"):
        assert name in c["email"].detail, name
    assert "ALERT_EMAIL" not in c["email"].detail
    assert "email" not in by_name(await run_checks(rt.settings.model_copy(update={"role": "api", **bare}), deploy=True))   # queues mail only
    for queues in ("conversation.turns", "outbound.actions"):          # the agent and the gateway send no mail: not asked for it
        c = by_name(await run_checks(rt.settings.model_copy(update={"role": "worker", "worker_queues": queues, **bare}), deploy=True))
        assert "email" not in c, queues


async def test_ses_that_does_not_answer_fails_with_the_reason(rt, monkeypatch):
    from salesai import doctor
    def boom(*a, **k):
        raise RuntimeError("InvalidClientTokenId: The security token included in the request is invalid")
    monkeypatch.setattr(doctor, "ses_check", boom)
    s = rt.settings.model_copy(update={"role": "scheduler", "email_transport": "ses", "ses_region": "ap-south-1", "ses_access_key_id": "AKIAEXAMPLE",
                                       "ses_secret_access_key": "x" * 20, "alert_email_from": "a@b.co", "alert_email_to": "c@d.co"})
    c = by_name(await run_checks(s, deploy=True))["email"]
    assert c.status == "fail" and "InvalidClientTokenId" in c.detail and "SES_REGION" in c.hint
    monkeypatch.setattr(doctor, "ses_check", lambda *a, **k: "SES ap-south-1 reachable, limit 200 per day")
    assert by_name(await run_checks(s, deploy=True))["email"].status == "ok"


async def test_the_gateways_deployment_check_needs_meta_reachable(rt):
    gw = rt.settings.model_copy(update={"role": "worker", "worker_queues": "outbound.actions", "meta_graph_base": "http://127.0.0.1:1"})
    c = by_name(await run_checks(gw, deploy=True))
    assert c["meta_reach"].status == "fail" and "META_GRAPH_BASE" in c["meta_reach"].hint and "model" not in c


def test_the_checks_live_in_the_image_and_a_failing_container_exits_and_is_restarted():
    """The founder (12 Dec 2026): the checks are not the scripts' job. Each container checks what it depends on before it serves and exits on a
    failure; compose restarts it, so it comes up once the problem is fixed. The scripts only wait for healthy, and cannot skip anything."""
    import pathlib
    import re

    import yaml
    root = pathlib.Path(__file__).parents[2]
    main = (root / "backend" / "src" / "salesai" / "__main__.py").read_text(encoding="utf-8")
    assert "await _startup_checks(s, role)" in main and "raise SystemExit(1)" in main
    assert Settings.model_fields["startup_checks"].default is True
    for part in ("gateway", "agent", "web", "admin"):
        text = (root / "deploy" / part / "docker-compose.yml").read_text(encoding="utf-8")
        assert "STARTUP_CHECKS" not in text, part                     # no compose file turns them off
        for name, svc in yaml.safe_load(text)["services"].items():
            if "build" in svc or "backend" in str(svc.get("image", "")):
                assert svc.get("restart", "") == "unless-stopped" or "restart" not in svc and "unless-stopped" in text, f"{part}/{name}"
    for name in ("stack.ps1", "stack.sh"):
        text = (root / "scripts" / name).read_text(encoding="utf-8")
        assert "DEPLOYMENT NOT DONE" in text and not re.search(r"exec .*doctor .*--deploy", text), name
        assert "skipverify" not in text.lower() and "no-verify" not in text.lower(), name


# ---------------------------------------------------------------- the real-prompt model probe: what it must catch before the first customer does

class FakeModel:
    """Answers each stage with a valid result; `flaw` changes one thing about the answer."""
    def __init__(self, flaw=None):
        self.flaw, self.calls = flaw, []

    async def generate(self, req, schema):
        from salesai.modules.agent.llm.base import LLMResult
        from salesai.modules.agent.models import CheckOutput, PlannerOutput, WriterOutput
        self.calls.append((req.stage, req.max_tokens, req.model, req.prompt_ref))
        if schema is PlannerOutput:
            refs = [{"variant_id": "00000000-0000-4000-8000-0000000000ff"}] if self.flaw == "invented_product" else [{"variant_id": "3f0c2d9e-5b1a-4c7e-9a64-0d2f6b8e1a11"}]
            out = PlannerOutput.model_validate({"intent": "availability", "product_refs": refs, "language": "hi", "rationale": "ok" if self.flaw != "garbled" else "à¤¹à¤¿"})
        elif schema is WriterOutput:
            out = WriterOutput(parts=["ji, hai. kaunsa rang?"])
        else:
            out = CheckOutput()
        tokens = {"zero": (0, 0), "near_limit": (500, req.max_tokens)}.get(self.flaw, (500, 60))
        return LLMResult(output=out, provider="fake", model="openai/gpt-oss-20b" if self.flaw != "unpriced" else "no-such-model", input_tokens=tokens[0], output_tokens=tokens[1],
                         latency_ms=99_000 if self.flaw == "slow" else 700)


def _real(rt):
    return rt.settings.model_copy(update={"role": "worker", "worker_queues": "conversation.turns", "llm_provider": "openai_compat"})


async def test_a_healthy_model_passes_with_the_real_prompts_and_the_production_limits(rt, monkeypatch):
    from salesai.modules.agent.llm import factory
    fake = FakeModel()
    monkeypatch.setattr(factory, "make_llm", lambda s: fake)
    c = by_name(await run_checks(_real(rt), deploy=True))["model"]
    assert c.status == "ok" and "one real call" in c.detail, c
    stages = [(st, mt) for st, mt, _m, _p in fake.calls]
    assert stages == [("planner", 1200)]            # ONE call (ADR 0083), with the limit a customer turn really uses
    assert all(ref.startswith("planner") for _s, _mt, _m, ref in fake.calls)                    # the shipped prompt, not a stand-in


async def test_a_model_that_goes_wrong_in_any_of_these_ways_fails_the_deployment(rt, monkeypatch):
    from salesai.modules.agent.llm import factory
    cases = {"zero": "no token usage", "near_limit": "cut off", "unpriced": "no price", "garbled": "garbled", "invented_product": "not in the list", "slow": "wait that long"}
    for flaw, expect in cases.items():
        monkeypatch.setattr(factory, "make_llm", lambda s, fl=flaw: FakeModel(fl))
        c = by_name(await run_checks(_real(rt), deploy=True))["model"]
        assert c.status == "fail" and expect in c.detail and c.hint, (flaw, c)


async def test_a_call_that_fails_outright_is_reported_with_the_reason_and_what_to_check(rt, monkeypatch):
    from salesai.modules.agent.llm import factory
    class Down:
        async def generate(self, req, schema):
            raise RuntimeError("connection: ConnectError: [SSL: WRONG_VERSION_NUMBER] wrong version number")
    monkeypatch.setattr(factory, "make_llm", lambda s: Down())
    c = by_name(await run_checks(_real(rt), deploy=True))["model"]
    assert c.status == "fail" and "WRONG_VERSION_NUMBER" in c.detail and "network" in c.hint


async def test_the_timers_deployment_check_needs_an_alert_destination_outside_development(rt):
    base = rt.settings.model_copy(update={"role": "scheduler", "alert_email_to": "", "alert_webhook_url": "", "alert_whatsapp_numbers": ""})
    dev = by_name(await run_checks(base.model_copy(update={"env": "dev"}), deploy=True))["alerts"]
    assert dev.status == "skip" and "console only" in dev.detail and "ALERT_EMAIL_TO" in dev.hint               # raised and shown in the console, nobody told: said out loud
    prod = by_name(await run_checks(base.model_copy(update={"env": "staging"}), deploy=True))["alerts"]
    assert prod.status == "fail"                                                                                # anywhere else the deployment is not done
    hook = by_name(await run_checks(base.model_copy(update={"env": "staging", "alert_webhook_url": "https://hooks.example/x"}), deploy=True))["alerts"]
    assert hook.status == "ok"


async def test_the_probe_calls_the_model_even_when_rules_would_answer_the_planner_for_free(rt, monkeypatch):
    from salesai.modules.agent.llm import factory
    seen = []
    monkeypatch.setattr(factory, "make_llm", lambda s: (seen.append(s.tiering_enabled), FakeModel())[1])
    s = _real(rt).model_copy(update={"tiering_enabled": True})
    assert by_name(await run_checks(s, deploy=True))["model"].status == "ok"
    assert seen == [False]                          # rules in front of the planner (ADR 0039) would have answered the probe without a model call, and proved nothing


def test_every_start_up_failure_says_what_it_means():
    from salesai.doctor import plain
    assert plain(RuntimeError("Error code: 401 - {'error': {'message': 'User not found.'}}")).startswith("the API key is wrong")
    assert plain(RuntimeError("AccessDenied: not authorized to perform ses:GetSendQuota")).startswith("the key works but lacks a permission")
    assert plain(RuntimeError("SignatureDoesNotMatch")).startswith("the secret key does not match")
    assert "MessageRejected" in plain(RuntimeError("MessageRejected: Email address is not verified"))
    assert plain(RuntimeError("something new")) == "RuntimeError: something new"     # unknown errors are shown as they are
