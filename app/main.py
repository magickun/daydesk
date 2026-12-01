"""HTTP API and the desk pages."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import store

STATIC = Path(__file__).resolve().parent / "static"
PUBLIC_PATHS = {"/login", "/logout", "/api/login", "/api/register", "/api/logout", "/api/auth", "/api/health", "/favicon.ico"}


def _db_path() -> str:
    return os.environ.get("DAYDESK_DB", str(store.ROOT / "data" / "daydesk.db"))


def _user_id(request: Request) -> int | None:
    return store.user_for_session(request.cookies.get("daydesk_session", ""))


def _cookie_secure(request: Request) -> bool:
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


def _set_session(response: Response, request: Request, token: str) -> Response:
    response.set_cookie(
        "daydesk_session",
        token,
        max_age=60 * 60 * 24 * 30,
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request),
        path="/",
    )
    return response


def _clear_session(response: Response, request: Request) -> Response:
    store.logout(request.cookies.get("daydesk_session", ""))
    response.delete_cookie(
        "daydesk_session",
        path="/",
        httponly=True,
        samesite="lax",
        secure=_cookie_secure(request),
    )
    return response


@asynccontextmanager
async def lifespan(_app: FastAPI):
    store.configure(_db_path())
    yield
    store.close()


class LoginRequired:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        if path in PUBLIC_PATHS or path.startswith("/static/"):
            await self.app(scope, receive, send)
            return
        user_id = _user_id(Request(scope))
        if user_id is None:
            if path.startswith("/api/"):
                response = JSONResponse({"detail": "请先登录"}, status_code=401)
            else:
                response = RedirectResponse("/login", status_code=302)
            await response(scope, receive, send)
            return
        token = store.bind_user(user_id)
        try:
            if store.password_locked() and not _password_change_allowed(scope):
                response = JSONResponse({"detail": "请先设置新密码"}, status_code=403)
                await response(scope, receive, send)
                return
            await self.app(scope, receive, send)
        finally:
            store.reset_user(token)


def _password_change_allowed(scope) -> bool:
    path = scope.get("path") or ""
    method = scope.get("method") or "GET"
    if path == "/" and method == "GET":
        return True
    if path == "/api/board" and method == "GET":
        return True
    if path == "/api/account/password" and method == "POST":
        return True
    if path == "/logout" and method == "GET":
        return True
    return path == "/api/logout" and method == "POST"


app = FastAPI(title="Daydesk", lifespan=lifespan)
app.add_middleware(LoginRequired)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class TodoIn(BaseModel):
    title: str
    due_date: str | None = None
    start_date: str | None = None
    goal_id: int | None = None
    priority: str = "normal"
    waiting: bool = False
    repeat: str = ""


class LaterIn(BaseModel):
    date: str


class StepIn(BaseModel):
    title: str


class SparkIn(BaseModel):
    text: str


class FlowIn(BaseModel):
    action: str
    title: str = ""
    origin: str = ""
    outline: str = ""
    body: str = ""
    hypothesis: str = ""
    smallest_step: str = ""


class SparkPatch(BaseModel):
    title: str | None = None
    origin: str | None = None
    outline: str | None = None
    body: str | None = None
    result: str | None = None
    settle: bool = False


class BlockIn(BaseModel):
    day: str
    start: str
    end: str
    title: str
    todo_id: int | None = None
    repeat: bool = False


class DispositionIn(BaseModel):
    todo_id: int
    action: str
    date: str | None = None


class DailyIn(BaseModel):
    blocker: str = ""
    next: list[str] = Field(default_factory=list)
    items: list[DispositionIn] = Field(default_factory=list)


class WeeklyIn(BaseModel):
    goals: list[str] = Field(default_factory=list)


class GoalsIn(BaseModel):
    goals: list[str] = Field(default_factory=list)


class ProfileIn(BaseModel):
    title: str
    note: str = ""
    theme: str = "paper"


class AuthIn(BaseModel):
    username: str
    password: str
    token: str = ""
    invite: str = ""
    admin_token: str = ""


class PasswordIn(BaseModel):
    current: str
    new: str


def _call(fn, *args):
    try:
        return fn(*args)
    except store.AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except store.Forbidden as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except store.DeskError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/health")
def health():
    store.ready()
    return {"ok": True}


@app.get("/api/auth")
def auth_status():
    return store.auth_status()


@app.get("/api/board")
def get_board():
    return store.board()


@app.post("/api/todos")
def post_todo(body: TodoIn):
    return _call(
        store.create_todo,
        body.title,
        body.due_date,
        body.goal_id,
        body.priority,
        body.waiting,
        body.start_date,
        body.repeat,
    )


@app.post("/api/todos/{todo_id}/done")
def post_done(todo_id: int):
    return _call(store.finish_todo, todo_id)


@app.post("/api/todos/{todo_id}/postpone")
def post_postpone(todo_id: int):
    return _call(store.postpone_todo, todo_id)


@app.post("/api/todos/{todo_id}/drop")
def post_drop(todo_id: int):
    return _call(store.drop_todo, todo_id)


@app.post("/api/todos/{todo_id}/later")
def post_later(todo_id: int, body: LaterIn):
    return _call(store.defer_todo, todo_id, body.date)


@app.post("/api/todos/{todo_id}/show")
def post_show(todo_id: int):
    return _call(store.show_todo, todo_id)


@app.post("/api/todos/{todo_id}/steps")
def post_step(todo_id: int, body: StepIn):
    return _call(store.add_step, todo_id, body.title)


@app.post("/api/todos/{todo_id}/steps/{step_id}")
def post_toggle_step(todo_id: int, step_id: int):
    return _call(store.toggle_step, todo_id, step_id)


@app.delete("/api/todos/{todo_id}/steps/{step_id}")
def remove_step(todo_id: int, step_id: int):
    return _call(store.delete_step, todo_id, step_id)


@app.post("/api/sparks")
def post_spark(body: SparkIn):
    return _call(store.add_spark, body.text)


@app.delete("/api/sparks/{spark_id}")
def remove_spark(spark_id: int):
    return _call(store.delete_spark, spark_id)


@app.post("/api/sparks/{spark_id}/flow")
def post_flow(spark_id: int, body: FlowIn):
    return _call(store.flow_spark, spark_id, body.action, body.model_dump())


@app.patch("/api/sparks/{spark_id}")
def patch_spark(spark_id: int, body: SparkPatch):
    return _call(store.update_spark, spark_id, body.model_dump())


@app.post("/api/blocks")
def post_block(body: BlockIn):
    return _call(store.add_block, body.day, body.start, body.end, body.title, body.todo_id, body.repeat)


@app.delete("/api/blocks/{block_id}")
def remove_block(block_id: int):
    return _call(store.delete_block, block_id)


@app.delete("/api/routines/{routine_id}")
def remove_routine(routine_id: int):
    return _call(store.delete_routine, routine_id)


@app.post("/api/reviews/daily")
def post_daily(body: DailyIn):
    return _call(store.save_daily, body.blocker, body.next, [item.model_dump() for item in body.items])


@app.post("/api/reviews/weekly")
def post_weekly(body: WeeklyIn):
    return _call(store.save_next_goals, body.goals)


@app.put("/api/goals")
def put_goals(body: GoalsIn):
    return _call(store.save_current_goals, body.goals)


@app.put("/api/profile")
def put_profile(body: ProfileIn):
    return _call(store.save_profile, body.title, body.note, body.theme)


@app.post("/api/register", status_code=204)
def register(body: AuthIn, request: Request):
    token = _call(store.register, body.username, body.password, body.token, body.invite, body.admin_token)
    return _set_session(Response(status_code=204), request, token)


@app.get("/api/invites")
def get_invites():
    return _call(store.list_invites)


@app.post("/api/invites")
def post_invite():
    return _call(store.create_invite)


@app.post("/api/invites/{invite_id}/revoke")
def post_revoke_invite(invite_id: int):
    return _call(store.revoke_invite, invite_id)


@app.delete("/api/invites/{invite_id}")
def delete_invite(invite_id: int):
    return _call(store.delete_invite, invite_id)


@app.post("/api/login", status_code=204)
def login(body: AuthIn, request: Request):
    token = _call(store.login, body.username, body.password)
    return _set_session(Response(status_code=204), request, token)


@app.post("/api/account/password")
def post_password(body: PasswordIn, request: Request):
    return _call(
        store.change_password,
        body.current,
        body.new,
        request.cookies.get("daydesk_session", ""),
    )


@app.get("/api/members")
def get_members():
    return _call(store.list_members)


@app.post("/api/members/{user_id}/reset-password")
def post_reset_password(user_id: int):
    return _call(store.reset_password, user_id)


@app.post("/api/logout", status_code=204)
def logout(request: Request):
    return _clear_session(Response(status_code=204), request)


@app.get("/logout")
def logout_page(request: Request):
    return _clear_session(RedirectResponse("/login", status_code=302), request)


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/login")
def login_page(request: Request):
    if _user_id(request) is not None:
        return RedirectResponse("/", status_code=302)
    return FileResponse(STATIC / "login.html")


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)
