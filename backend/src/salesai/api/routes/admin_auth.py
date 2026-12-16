"""Sign-in to the console (ADR 0047, 0056, 0085) and its security screen (ADR 0048). Mounted only by the admin application. The first proof is the
admin's email (ADR 0091): the answer is a ticket naming the codes this sign-in needs, all typed on one screen; any email gets the same kind of answer.
Networks that fail three times in 15 minutes are blocked; only the other admin unblocks them. Seeing sessions and attempts needs a session; ending a session also needs a fresh
authenticator code."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from salesai.api.deps import RT, Operator, client_ip
from salesai.api.errors import ApiError  # noqa: F401
from salesai.modules.auth import ClientInfo, SignIn, clean_geo, clean_language, clean_place

router = APIRouter(prefix="/admin/v1/auth", tags=["admin-auth"])
DEVICE_COOKIE = "admin_device"


def client_info(rt: Any, request: Request) -> ClientInfo:
    """Where a request came from: the address (behind the trusted proxy), the browser's own description and language, and what the proxy says about the
    place (country, and city and region when it sends them). The console holds no location database of its own."""
    s = rt.settings
    h = request.headers
    return ClientInfo(ip=client_ip(request), user_agent=(h.get("user-agent") or "")[:300] or None,
                      geo=clean_geo(h.get(s.admin_geo_header)) if s.admin_geo_header else None,
                      city=clean_place(h.get(s.admin_geo_city_header)) if s.admin_geo_city_header else None,
                      region=clean_place(h.get(s.admin_geo_region_header)) if s.admin_geo_region_header else None,
                      language=clean_language(h.get("accept-language")))


class StartIn(BaseModel):
    email: str = Field(min_length=3, max_length=254, description="the admin's email (ADMIN_1_EMAIL or ADMIN_2_EMAIL); any email gets the same kind of answer")


class FinishIn(BaseModel):
    ticket: str = Field(min_length=10, max_length=2000)
    authenticator: str | None = Field(None, max_length=12)
    whatsapp: str | None = Field(None, max_length=12)
    email: str | None = Field(None, max_length=12)


class UnblockIn(BaseModel):
    code: str = Field(min_length=1, max_length=12, description="a fresh authenticator code")


class TicketIn(BaseModel):
    ticket: str = Field(min_length=10, max_length=2000)


class StepUpSend(TicketIn):
    channel: str = Field(pattern="^(whatsapp|email)$", description="where to send the code")


class ExtendIn(BaseModel):
    code: str = Field(min_length=1, max_length=12)


class RevokeIn(BaseModel):
    code: str = Field(min_length=1, max_length=12, description="a fresh authenticator code: ending a session is as protected as signing in")
    forget_browser: bool = Field(True, description="also stop trusting that browser, so it needs the WhatsApp code again")


class RevokeAllIn(BaseModel):
    code: str = Field(min_length=1, max_length=12)
    include_this_session: bool = Field(False, description="sign out everywhere, this browser too, and forget every trusted browser")


class SessionOut(BaseModel):
    id: uuid.UUID
    status: str = Field(description="active | ended | expired")
    is_current: bool
    mine: bool = Field(True, description="false for the other admin's live session: shown, but only they can end it")
    username: str | None = Field(None, description="the admin the session belongs to")
    device: str = Field(description="for example 'Chrome 142 on Windows'")
    user_agent: str | None
    browser_id: str | None = Field(description="the same value means the same browser")
    ip: str | None
    network: str | None
    country: str | None
    where: str
    usual_network: bool = Field(description="the network the founder's last good sign-in came from")
    method: str | None = Field(description="every proof used, e.g. authenticator+whatsapp+email, or extended")
    risk: str | None = Field(None, description="routine | elevated | high: how much proof this login had to give")
    proofs: str | None = Field(None, description="the proofs used, in order")
    city: str | None = Field(None, description="only when the front proxy sends it")
    region: str | None = Field(None, description="only when the front proxy sends it")
    language: str | None = Field(None, description="the browser's preferred language")
    step_up_reason: str | None
    started_at: datetime
    last_seen_at: datetime | None
    ended_at: datetime | None
    ended_reason: str | None
    expires_at: datetime
    duration_s: int


class EventOut(BaseModel):
    id: int
    action: str
    at: datetime
    who: str | None = Field(None, description="the admin's username; empty for an attempt whose username matched nobody")
    detail: dict[str, Any]


class ActivityOut(BaseModel):
    id: int
    action: str
    at: datetime
    who: str | None = Field(None, description="the admin who did it")
    business_id: uuid.UUID | None
    business_name: str | None
    detail: dict[str, Any]


def _answer(rt: Any, response: Response, result: SignIn) -> dict[str, Any]:
    if result.session is not None:
        if result.device_token:      # a trusted browser: only ever sent back to the sign-in endpoints, never readable by scripts
            response.set_cookie(DEVICE_COOKIE, result.device_token, max_age=rt.settings.admin_device_trust_days * 86400, httponly=True,
                                samesite="strict", secure=rt.settings.env != "dev", path="/admin/v1/auth")
        return {"access_token": result.session.access_token, "expires_in": result.session.expires_in, "role": result.session.role}
    assert result.ticket is not None
    return {"step_up": "codes", "risk": result.risk, "needs": result.needs, "channels": result.channels, "done": result.done,
            "authenticator_ok": result.authenticator_ok, "name": result.name, "ticket": result.ticket.access_token, "expires_in": result.ticket.expires_in}


@router.post("/start", summary="The email. Returns a ticket and the codes this sign-in needs (authenticator always; WhatsApp and email by risk)")
async def start(body: StartIn, rt: RT, request: Request, response: Response) -> dict[str, Any]:
    return _answer(rt, response, await rt.admin_auth.start(body.email, client_info(rt, request), request.cookies.get(DEVICE_COOKIE)))


@router.post("/status", summary="Where a sign-in stands (so a page refresh loses nothing). Sends nothing")
async def status(body: TicketIn, rt: RT, response: Response) -> dict[str, Any]:
    return _answer(rt, response, await rt.admin_auth.ticket_status(body.ticket))


@router.post("/send", status_code=202, summary="Send one code, by WhatsApp or email, to the admin signing in")
async def send(body: StepUpSend, rt: RT, request: Request) -> dict[str, Any]:
    wait = await rt.admin_auth.send_code(body.ticket, body.channel, client_info(rt, request))
    return {"status": "sent", "channel": body.channel, "resend_in": wait}


@router.post("/finish", summary="Every code typed, checked together. Returns the session, or what is still needed; a wrong code keeps the right ones")
async def finish(body: FinishIn, rt: RT, request: Request, response: Response) -> dict[str, Any]:
    codes = {"authenticator": body.authenticator or "", "whatsapp": body.whatsapp or "", "email": body.email or ""}
    return _answer(rt, response, await rt.admin_auth.finish(body.ticket, codes, client_info(rt, request), request.cookies.get(DEVICE_COOKIE)))


@router.post("/extend", summary="Extend the session with a fresh authenticator code")
async def extend(body: ExtendIn, rt: RT, p: Operator, request: Request) -> dict[str, Any]:
    s = await rt.admin_auth.extend(p, body.code, client_info(rt, request))
    return {"access_token": s.access_token, "expires_in": s.expires_in, "role": s.role}


@router.post("/logout", status_code=204, summary="End this session now (only this one; it needs no code)")
async def logout(rt: RT, p: Operator) -> None:
    await rt.admin_auth.logout(p)


@router.get("/me", summary="Who is signed in and until when, and who the other admin is (if there is one)")
async def me(rt: RT, p: Operator) -> dict[str, Any]:
    admin = rt.admin_auth.admin_of(p)
    others = [a.username for a in rt.admin_auth.admins() if a.slot != admin.slot]
    return {"username": admin.username, "admin": admin.slot, "phone": p.phone, "email": admin.email, "role": p.role, "other_admin": others[0] if others else None,
            "expires_at": await rt.admin_auth.expires_at(p)}


@router.get("/sessions", response_model=list[SessionOut], summary="Your console sessions, and the other admin's live ones (read-only): where from, on what, how proven")
async def sessions(rt: RT, p: Operator, limit: int = 50) -> list[dict[str, Any]]:
    return await rt.admin_auth.list_sessions(p, min(max(limit, 1), 200))


@router.get("/events", response_model=list[EventOut], summary="Console sign-in activity, newest first: sign-ins, refused attempts, locks, ended sessions")
async def events(rt: RT, p: Operator, limit: int = 100) -> list[dict[str, Any]]:  # noqa: ARG001
    return await rt.admin_auth.list_events(min(max(limit, 1), 500))


@router.get("/activity", response_model=list[ActivityOut], summary="Who did what in the console, newest first (ADR 0085)")
async def activity(rt: RT, p: Operator, limit: int = 100) -> list[dict[str, Any]]:  # noqa: ARG001
    return await rt.admin_auth.list_activity(min(max(limit, 1), 500))


@router.post("/sessions/{session_id}/revoke", status_code=204, summary="End one of your own sessions. Needs a fresh authenticator code")
async def revoke_session(session_id: uuid.UUID, body: RevokeIn, rt: RT, p: Operator, request: Request) -> None:
    await rt.admin_auth.revoke_session(p, session_id, body.code, client_info(rt, request), forget_browser=body.forget_browser)


@router.post("/sessions/revoke-others", summary="End every other session of yours (or all, with include_this_session). Needs a fresh authenticator code")
async def revoke_others(body: RevokeAllIn, rt: RT, p: Operator, request: Request) -> dict[str, int]:
    ended = await rt.admin_auth.revoke_others(p, body.code, client_info(rt, request), everywhere=body.include_this_session)
    return {"ended": ended}


class BlockedOut(BaseModel):
    id: int
    network: str
    reason: str
    blocked_at: datetime
    expires_at: datetime | None = Field(None, description="set only with one admin: the block lifts by itself then")
    active: bool
    for_admin: str | None = Field(None, description="the admin whose sign-in was being tried there; only the OTHER admin can unblock")
    unblocked_at: datetime | None
    unblocked_by: str | None


@router.get("/blocked-networks", response_model=list[BlockedOut], summary="Networks blocked from the console sign-in (ADR 0091), active first")
async def blocked_networks(rt: RT, p: Operator) -> list[dict[str, Any]]:  # noqa: ARG001
    return await rt.admin_auth.blocked_networks()


@router.post("/blocked-networks/{block_id}/unblock", status_code=204, summary="Lift a block. Only the other admin, with a fresh authenticator code")
async def unblock(block_id: int, body: UnblockIn, rt: RT, p: Operator, request: Request) -> None:
    await rt.admin_auth.unblock(p, block_id, body.code, client_info(rt, request))
