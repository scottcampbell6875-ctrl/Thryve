"""Shared request handling: who is asking, whether they may, and how refusals are reported."""
from __future__ import annotations

from contextlib import contextmanager

from fastapi import HTTPException, Request

from ..errors import NotFound
from ..models import Person
from ..services import Services

COOKIE = "thryve_session"


def services(request: Request) -> Services:
    return request.app.state.services


def session_token(request: Request) -> str | None:
    scheme, _, bearer = request.headers.get("authorization", "").partition(" ")
    return bearer if scheme.lower() == "bearer" else request.cookies.get(COOKIE)


def current_person(request: Request) -> Person | None:
    s = services(request)
    person_id = s.sessions.read(session_token(request))
    return s.store.person(person_id) if person_id else None


def signed_in(request: Request) -> Person:
    person = current_person(request)
    if person is None:
        raise HTTPException(401, "Sign in first.")
    return person


class Allowed:
    """`Depends(Allowed("plan.read"))` on a route with {athlete_id}. Checks, audits and returns the person."""

    def __init__(self, action: str):
        self.action = action

    def __call__(self, request: Request, athlete_id: str) -> Person:
        person = signed_in(request)
        services(request).access.authorize(person, self.action, athlete_id)  # NotFound and Forbidden reach the one handler
        return person


@contextmanager
def found(what: str):
    """Reports a missing id as 404. Wrap only a lookup (a catalog or registry `get`), never a whole service call:
    a KeyError from deeper inside would otherwise turn a bug into "not found". Services raise NotFound themselves."""
    try:
        yield
    except KeyError:
        raise NotFound(f"{what} not found") from None
