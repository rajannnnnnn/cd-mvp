"""Scheduler role: outbox relay, lease reaper, queue gauges, the agent's timers, billing cycle, alert delivery and
retention. One scheduler per COMPONENT (ADR 0025): `SCHEDULER_COMPONENT` picks the duties, so the web, gateway and agent
parts each keep their own timer and can be deployed, restarted and scaled on their own. Within a component exactly one
instance is active (a Postgres advisory lock per component); others stand by and take over if it dies (HLD: leader-elected).
Every action is idempotent (dedupe keys / state flags), so a brief double-run during failover is harmless."""
from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import timedelta
from typing import Any

import psycopg

from salesai.alerts import raise_alert
from salesai.config import ALL_QUEUES
from salesai.heartbeat import check_parts
from salesai.modules.alerting import ping_outside
from salesai.modules.tenants import purge_due
from salesai.obs import QUEUE_DEAD, QUEUE_DEPTH, QUEUE_OLDEST_AGE
from salesai.runtime import Runtime

log = logging.getLogger("salesai.scheduler")
LEADER_LOCK = 7_283_461_002
# One lock per component, so the web, gateway and agent schedulers are each leader of their own work at the same time.
LEADER_LOCKS = {"all": LEADER_LOCK, "web": LEADER_LOCK + 1, "gateway": LEADER_LOCK + 2, "agent": LEADER_LOCK + 3}

# What each component's scheduler does. Moving events along (the relay) and expiring queue leases are shared plumbing that
# every scheduler does; the rest belongs to one component. `all` is the development combination and does everything.
_WEB = frozenset({"gauges", "parts", "alerts", "billing", "deletions", "retention"})   # billing, trials, platform alerts, scheduled shop deletions, sign-in data
_AGENT = frozenset({"gauges", "parts", "timers", "recovery", "retention"})  # the agent's clock (follow-back, take-over), the recovery sweep, conversation data
_GATEWAY = frozenset({"gauges", "parts", "retention"})                             # its raw-request log
DUTIES: dict[str, frozenset[str]] = {"web": _WEB, "agent": _AGENT, "gateway": _GATEWAY, "all": _WEB | _AGENT | _GATEWAY}


class LeaderLock:
    """A dedicated connection holding a session-level advisory lock for as long as this process is leader."""

    def __init__(self, dsn: str, lock_id: int = LEADER_LOCK):
        self.dsn, self.lock_id = dsn, lock_id
        self.conn: psycopg.AsyncConnection | None = None

    async def try_acquire(self) -> bool:
        if self.conn is not None and not self.conn.closed:
            try:
                await self.conn.execute("SELECT 1")
                return True
            except Exception:  # noqa: BLE001
                self.conn = None
        conn = await psycopg.AsyncConnection.connect(self.dsn, autocommit=True)
        row = await (await conn.execute("SELECT pg_try_advisory_lock(%s)", (self.lock_id,))).fetchone()
        if row and row[0]:
            self.conn = conn
            return True
        await conn.close()
        return False

    async def release(self) -> None:
        if self.conn is not None:
            await self.conn.close()
            self.conn = None


class Scheduler:
    def __init__(self, rt: Runtime, component: str | None = None):
        self.rt = rt
        self.component = component or rt.settings.scheduler_component
        self.duties = DUTIES[self.component]
        self.lock_id = LEADER_LOCKS[self.component]
        self.leader = LeaderLock(rt.settings.system_database_url, self.lock_id)
        self.stall_after_s: float = rt.settings.queue_stall_alert_s          # ADR 0046
        self.heartbeat_url: str = rt.settings.alert_heartbeat_url

    # ------------------------------------------------------------------ ticks (each returns how many things it did)
    async def tick_timers(self) -> int:
        """Wake the conversation timers that are due: follow-backs and take-over checks (ADR 0038). Cheap, so it runs every pass."""
        return await self.rt.timers.fire_due()

    async def tick_retention(self, component: str | None = None) -> dict[str, int]:
        """Rolling windows (HLD, ADR 0030, 0088). Each component tidies only the data it owns, so none needs rights over another's tables
        (ADR 0025): the web part sign-in data, mail, alerts, accounts, removed members, ticket pictures and closed shops past the billing
        period; the gateway its raw-request log, simulator chats and send counters; the agent conversations, customers and AI records.
        The shared plumbing (published events, finished jobs, old heartbeats) is tidied by every component. The windows are settings with
        legal floors checked at start-up (config.LEGAL_MINIMUMS). Bulky or secret parts (webhook bodies, AI full text, mail bodies) are
        blanked before the record itself goes."""
        comp = component or self.component
        everything = comp == "all"
        web, gateway, agent = everything or comp == "web", everything or comp == "gateway", everything or comp == "agent"
        cfg = self.rt.settings
        out: dict[str, int] = {}

        async def run(c: Any, key: str, sql: str, args: tuple[Any, ...] = ()) -> None:
            out[key] = out.get(key, 0) + (await c.execute(sql, args)).rowcount

        async with self.rt.db.system_tx() as c:
            await run(c, "outbox", "DELETE FROM outbox WHERE published_at < now() - interval '7 days'")
            await run(c, "heartbeats", "DELETE FROM heartbeats WHERE last_seen_at < now() - interval '7 days'")
            if gateway:
                await run(c, "webhook_bodies", "UPDATE webhook_events SET payload = NULL, raw_body = NULL, signature = NULL "
                                               "WHERE (raw_body IS NOT NULL OR payload IS NOT NULL) AND received_at < now() - make_interval(days => %s)",
                          (cfg.webhook_body_days,))
                await run(c, "webhook_events",
                          "DELETE FROM webhook_events WHERE (signature_valid AND received_at < now() - make_interval(days => %s)) "
                          "OR (NOT signature_valid AND received_at < now() - make_interval(days => %s))",
                          (cfg.raw_webhook_retention_days, cfg.invalid_webhook_retention_days))
                await run(c, "sim_messages", "DELETE FROM sim_messages WHERE created_at < now() - make_interval(days => %s)", (cfg.sim_message_retention_days,))
                await run(c, "rate_buckets", "DELETE FROM rate_buckets WHERE updated_at < now() - interval '2 days'")   # an idle counter is a full one
            if web:
                days = (cfg.sign_in_record_days,)
                # a gateway that was down never cleared these codes: expire them so the plain code lives one code lifetime at most
                await run(c, "otp_expired", "UPDATE otp_deliveries SET status='failed', error='expired', code=NULL WHERE status='pending' AND expires_at < now()")
                await run(c, "connect_expired",        # Meta's one-time code is short-lived: never hold one past its use
                          "UPDATE number_connect_requests SET status='failed', code=NULL, error_status=422, error_code='code_exchange_failed', "
                          "error_message='Sign-up took too long. Please start again.', finished_at=now() "
                          "WHERE status='pending' AND created_at < now() - interval '30 minutes'")
                await run(c, "otp_challenges", "DELETE FROM otp_challenges WHERE created_at < now() - make_interval(days => %s)", days)
                await run(c, "otp_deliveries", "DELETE FROM otp_deliveries WHERE created_at < now() - make_interval(days => %s)", days)
                await run(c, "number_connect_requests", "DELETE FROM number_connect_requests WHERE created_at < now() - make_interval(days => %s)", days)
                await run(c, "email_verifications", "DELETE FROM email_verifications WHERE created_at < now() - make_interval(days => %s)", days)
                await run(c, "auth_sessions", "DELETE FROM auth_sessions WHERE coalesce(least(revoked_at, expires_at), expires_at) < now() - make_interval(days => %s)", days)
                await run(c, "operator_alerts",        # never an unresolved alert, however old
                          "DELETE FROM operator_alerts WHERE resolved_at IS NOT NULL AND resolved_at < now() - make_interval(days => %s)",
                          (cfg.resolved_alert_retention_days,))
                await run(c, "alert_deliveries", "DELETE FROM alert_deliveries WHERE created_at < now() - make_interval(days => %s)",
                          (cfg.resolved_alert_retention_days,))
                await run(c, "mail_bodies", "UPDATE mail_outbox SET data = '{}' WHERE status <> 'pending' AND data <> '{}' "
                                            "AND created_at < now() - make_interval(days => %s)", (cfg.mail_body_days,))
                await run(c, "mail_outbox", "DELETE FROM mail_outbox WHERE status <> 'pending' AND created_at < now() - make_interval(days => %s)",
                          (cfg.mail_record_days,))
                await run(c, "accounts",               # a sign-in that belongs to no shop at all (a removed member's row still counts)
                          """DELETE FROM accounts a WHERE a.platform_role IS NULL
                               AND NOT EXISTS (SELECT 1 FROM business_users bu WHERE bu.account_id = a.id)
                               AND coalesce(a.last_login_at, a.created_at) < now() - make_interval(days => %s)""", (cfg.account_retention_days,))
                out["closed_shops_purged"] = 0
                for r in await (await c.execute("SELECT id FROM businesses WHERE deleted_at < now() - make_interval(days => %s)",
                                                (cfg.billing_retention_days,))).fetchall():
                    if (await (await c.execute("SELECT purge_closed_shop(%s, %s) AS done", (r["id"], cfg.billing_retention_days))).fetchone())["done"]:
                        out["closed_shops_purged"] += 1
            if agent:
                # handled events only: an event nobody has acted on yet is a customer message and is never discarded (NFR-3)
                await run(c, "channel_events", "DELETE FROM channel_events WHERE status='done' AND created_at < now() - interval '7 days'")
            shops = [(r["id"], r["closed"]) for r in await (await c.execute("SELECT id, deleted_at IS NOT NULL AS closed FROM businesses")).fetchall()]
        out["jobs"] = await self.rt.queue.purge_finished(timedelta(days=7))
        # Shop data is deleted shop by shop through the shop's OWN row-secured role, so the platform role never holds
        # delete rights over chats, and row-level security cannot hide the rows meant to go (the session-4 bug class).
        last = "coalesce(greatest(cv.last_inbound_at, cv.last_outbound_at, cv.last_owner_reply_at), cv.created_at)"
        for bid, closed in shops:
            # a closed shop's chats are not kept longer because it left: they go on the erasure window, whatever the chat window says
            chat_days = cfg.erasure_after_days if closed and (cfg.chat_retention_days == 0 or cfg.chat_retention_days > cfg.erasure_after_days) \
                else cfg.chat_retention_days
            async with self.rt.db.tenant(bid) as s:
                if web:
                    await run(s, "support_attachments",
                              """DELETE FROM support_attachments a USING support_tickets k
                                  WHERE k.id = a.ticket_id AND k.status = 'resolved' AND k.updated_at < now() - make_interval(days => %s)""",
                              (cfg.resolved_ticket_attachment_retention_days,))
                    # a retried write is answered from its stored reply for a day or so; after two days nobody retries it
                    await run(s, "idempotency_keys", "DELETE FROM idempotency_keys WHERE created_at < now() - interval '2 days'")
                    out["removed_members"] = out.get("removed_members", 0) + (await (await s.execute(
                        "SELECT purge_removed_members(%s) AS n", (cfg.removed_member_retention_days,))).fetchone())["n"]
                if not agent:
                    continue
                # timers that already fired or were cancelled are history, not clock (pending ones are never touched)
                await run(s, "agent_timers", "DELETE FROM agent_timers WHERE status IN ('fired', 'cancelled') AND updated_at < now() - interval '7 days'")
                if chat_days:          # a conversation goes whole, a window after its LAST message: an ongoing chat never loses its start
                    await run(s, "conversations", f"DELETE FROM conversations cv WHERE {last} < now() - make_interval(days => %s)", (chat_days,))  # noqa: S608
                    await run(s, "owner_messages", "DELETE FROM owner_messages WHERE created_at < now() - make_interval(days => %s)", (chat_days,))
                await run(s, "conversations",          # erased customers (DPDP): hidden at once, removed after the legal year
                          f"""DELETE FROM conversations cv USING customers cu WHERE cu.id = cv.customer_id AND cu.erased_at IS NOT NULL
                                AND {last} < now() - make_interval(days => %s)""", (cfg.erasure_after_days,))  # noqa: S608
                # a customer with no chat left goes too, unless the owner marked them personal or they opted out (those are instructions)
                await run(s, "customers",
                          """DELETE FROM customers cu WHERE NOT EXISTS (SELECT 1 FROM conversations cv WHERE cv.customer_id = cu.id)
                               AND ((cu.erased_at IS NOT NULL AND cu.last_seen_at < now() - make_interval(days => %s))
                                 OR (%s > 0 AND NOT cu.is_personal AND NOT cu.opted_out AND cu.last_seen_at < now() - make_interval(days => %s)))""",
                          (cfg.erasure_after_days, chat_days, chat_days))
                turn_days = cfg.erasure_after_days if closed and not cfg.turn_retention_days else cfg.turn_retention_days
                if turn_days:
                    await run(s, "turns", "DELETE FROM turns WHERE created_at < now() - make_interval(days => %s)", (turn_days,))
                await run(s, "ai_full_text", "UPDATE ai_steps SET prompt = NULL, input = NULL, output = NULL, reasoning = NULL "
                                             "WHERE (prompt IS NOT NULL OR input IS NOT NULL OR output IS NOT NULL OR reasoning IS NOT NULL) "
                                             "AND created_at < now() - make_interval(days => %s)", (cfg.ai_full_text_days,))
                ai_days = cfg.erasure_after_days if closed and not cfg.ai_record_retention_days else cfg.ai_record_retention_days
                if ai_days:
                    await run(s, "ai_steps", "DELETE FROM ai_steps WHERE created_at < now() - make_interval(days => %s)", (ai_days,))
                    await run(s, "agent_runs", "DELETE FROM agent_runs WHERE started_at < now() - make_interval(days => %s) AND status <> 'running'", (ai_days,))
        return out

    async def tick_deletions(self) -> int:
        """Erase the shops whose owner asked for deletion and whose grace period (DELETION_GRACE_DAYS) has passed."""
        return await purge_due(self.rt.db, self.rt.queue, media=getattr(self.rt, "media", None))

    async def tick_gauges(self) -> None:
        for s in await self.rt.queue.stats(list(ALL_QUEUES)):
            QUEUE_DEPTH.labels(s.queue).set(s.pending)
            QUEUE_OLDEST_AGE.labels(s.queue).set(s.oldest_due_age_s)
            QUEUE_DEAD.labels(s.queue).set(s.dead)
            await self._stall(s.queue, stalled=s.due > 0 and s.oldest_due_age_s > self.stall_after_s, age_s=s.oldest_due_age_s)
            if s.dead:
                async with self.rt.db.system_tx() as c:
                    # lost customer messages are Critical; any other queue stuck is High (ADR 0029). Only the first sighting is
                    # raised, so a long-dead queue is one alert, not a count that grows with the timer.
                    exists = await (await c.execute("SELECT 1 FROM operator_alerts WHERE kind='dead_letter' AND dedup_key=%s AND resolved_at IS NULL", (s.queue,))).fetchone()
                    if not exists:
                        await raise_alert(c, "critical" if s.queue in ("inbound.events", "conversation.events") else "high", "dead_letter",
                                          f"{s.dead} dead-lettered job(s) in {s.queue}", dedup_key=s.queue, detail={"queue": s.queue})

    async def _stall(self, queue: str, *, stalled: bool, age_s: float) -> None:
        """A queue whose oldest due job has waited too long: its consumer is down or stuck (ADR 0046). Clears itself when it catches up."""
        async with self.rt.db.system_tx() as c:
            if stalled:
                await raise_alert(c, "critical" if queue in ("inbound.events", "conversation.events") else "high", "queue_stalled",
                                  f"Queue {queue}: the oldest waiting job has waited {int(age_s // 60)} min", dedup_key=queue,
                                  detail={"queue": queue, "age_s": int(age_s)})
            else:
                await c.execute("UPDATE operator_alerts SET resolved_at = now() WHERE kind = 'queue_stalled' AND dedup_key = %s AND resolved_at IS NULL",
                                (queue,))

    async def tick_parts(self) -> dict[str, object]:
        """Parts that stopped checking in (ADR 0046). Every scheduler runs this, so a stopped scheduler is noticed by the others."""
        return await check_parts(self.rt.db, self.rt.settings.part_down_after_s)

    async def ping_outside(self) -> bool:
        """Tell the outside dead-man's switch the alert path is alive (web scheduler only, ADR 0046). When these posts stop, the outside
        service alerts the founder: the machine, the database or this scheduler is down. A failing checker is logged, never raised."""
        if "alerts" not in self.duties or not self.heartbeat_url:
            return False
        ok = await ping_outside(self.heartbeat_url, self.component)
        if not ok:
            log.warning("outside heartbeat check did not accept the post")
        return ok

    async def tick_slow(self, *, tidy: bool) -> None:
        """The work done every half minute (and the hourly tidy-up when `tidy`), limited to this component's duties."""
        d = self.duties
        if "gauges" in d:
            await self.tick_gauges()
        if "timers" in d:
            await self.tick_timers()
        if "recovery" in d:
            await self.rt.reconciler.sweep()
        if "parts" in d:
            await self.tick_parts()
        if "alerts" in d:
            await self.rt.alerts.dispatch()          # the founder first, always
            await self.rt.mail.dispatch()            # then mail to shop owners, under its own rate budget
            await self.ping_outside()
        if "billing" in d:
            await self.rt.billing.run_cycle()
            await self.rt.billing.store_pending_pdfs()       # each invoice's PDF into S3, issued and then paid (ADR 0084); failures retry next pass
        if "deletions" in d:
            await self.tick_deletions()
        if tidy and "retention" in d:
            await self.tick_retention()

    # ------------------------------------------------------------------ main loop
    async def run(self, stop: asyncio.Event) -> None:
        relay_task: asyncio.Task[None] | None = None
        slow_at = 0.0
        loop = asyncio.get_running_loop()
        try:
            while not stop.is_set():
                if not await self.leader.try_acquire():            # standby
                    if relay_task:
                        relay_task.cancel()
                        relay_task = None
                    await self._sleep(stop, 5)
                    continue
                if relay_task is None or relay_task.done():
                    relay_task = asyncio.create_task(self.rt.relay.run(stop, self.rt.settings.relay_poll_ms, self.rt.waker))
                try:
                    await self.rt.queue.reap_expired()
                    if "timers" in self.duties:
                        await self.tick_timers()                      # every pass: a follow-back should not wait for the half-minute tick
                    if "alerts" in self.duties:
                        await self.rt.mail.dispatch(purposes=("codes",))      # every pass: an emailed code must not wait for the half-minute tick
                    if loop.time() >= slow_at:
                        await self.tick_slow(tidy=int(loop.time()) % 3600 < 60)
                        slow_at = loop.time() + 30
                except (psycopg.errors.LockNotAvailable, psycopg.errors.QueryCanceled, psycopg.OperationalError) as e:
                    log.warning("scheduler tick skipped (%s: %s); the next pass, in 2 s, picks it up", type(e).__name__, str(e).splitlines()[0][:120])
                except Exception:  # noqa: BLE001 - a real bug keeps its traceback
                    log.exception("scheduler tick failed")
                await self._sleep(stop, 2)
        finally:
            if relay_task:
                relay_task.cancel()
            await self.leader.release()

    @staticmethod
    async def _sleep(stop: asyncio.Event, s: float) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), s)
