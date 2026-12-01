import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import store
from app.main import app


def _allow_admin(monkeypatch):
    monkeypatch.setenv("DAYDESK_ADMIN_USER", "kun")
    monkeypatch.setenv("DAYDESK_ADMIN_TOKEN", "admin-token")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DAYDESK_DB", str(tmp_path / "daydesk.db"))
    monkeypatch.setenv("DAYDESK_TOKEN", "")
    _allow_admin(monkeypatch)
    with TestClient(app) as test_client:
        registered = test_client.post(
            "/api/register",
            json={"username": "kun", "password": "secret-pass", "admin_token": "admin-token"},
        )
        assert registered.status_code == 204
        yield test_client


def test_home_is_the_desk(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "记下一句灵感" in page.text
    assert "一天的桌子" not in page.text
    board = client.get("/api/board")
    assert board.status_code == 200
    body = board.json()
    assert body["profile"]["title"] == "Daydesk"
    assert body["goals"] == []
    assert body["todos"] == []


def test_todo_reaches_today_and_review(client):
    today = client.get("/api/board").json()["clock"]["today"]
    created = client.post(
        "/api/todos",
        json={"title": "写周报", "due_date": today, "priority": "high"},
    )
    assert created.status_code == 200
    body = created.json()
    assert body["top3"][0]["title"] == "写周报"
    todo_id = body["top3"][0]["id"]

    done = client.post(f"/api/todos/{todo_id}/done")
    assert done.status_code == 200
    finished = done.json()
    assert finished["top3"] == []
    assert finished["daily"]["done"][0]["title"] == "写周报"
    assert "写周报" in finished["weekly"]["done"]


def test_postpone_stops_at_the_limit(client):
    today = client.get("/api/board").json()["clock"]["today"]
    year, month, day = [int(part) for part in today.split("-")]
    from datetime import date, timedelta

    yesterday = (date(year, month, day) - timedelta(days=1)).isoformat()
    created = client.post("/api/todos", json={"title": "准备会议材料", "due_date": yesterday})
    todo_id = created.json()["risks"][0]["id"]
    for _ in range(5):
        moved = client.post(f"/api/todos/{todo_id}/postpone")
        assert moved.status_code == 200
    blocked = client.post(f"/api/todos/{todo_id}/postpone")
    assert blocked.status_code == 400
    assert "只能做掉或放弃" in blocked.json()["detail"]
    dropped = client.post(f"/api/todos/{todo_id}/drop")
    assert dropped.json()["todos"] == []


def test_spark_can_be_deleted_from_inbox(client):
    sparked = client.post("/api/sparks", json={"text": "先删掉这条"})
    spark_id = sparked.json()["inbox"][0]["id"]
    removed = client.delete(f"/api/sparks/{spark_id}")
    assert removed.status_code == 200
    assert removed.json()["inbox"] == []


def test_spark_can_become_practice(client):
    sparked = client.post("/api/sparks", json={"text": "晨会只讲三件事"})
    spark_id = sparked.json()["inbox"][0]["id"]
    moved = client.post(
        f"/api/sparks/{spark_id}/flow",
        json={"action": "try", "hypothesis": "三件事是否够用", "smallest_step": "明天晨会只列三件"},
    )
    assert moved.status_code == 200
    body = moved.json()
    assert body["inbox"] == []
    assert body["practices"][0]["smallest_step"] == "明天晨会只列三件"
    assert body["todos"][0]["title"] == "明天晨会只列三件"
    assert body["todos"][0]["source"] == "spark"


def test_weekly_goals_show_up_next_week_and_in_the_report(client):
    saved = client.put("/api/goals", json={"goals": ["把阶段文档交出去", "直播走一遍"]})
    assert saved.status_code == 200
    assert [item["title"] for item in saved.json()["goals"]] == ["把阶段文档交出去", "直播走一遍"]
    confirmed = client.post("/api/reviews/weekly", json={"goals": ["下周只留一件"]})
    body = confirmed.json()
    assert body["weekly"]["next_goals"] == ["下周只留一件"]
    assert "下周只留一件" in body["weekly"]["report"]
    assert "把阶段文档交出去" in body["weekly"]["report"]


def test_profile_renames_the_desk(client):
    saved = client.put("/api/profile", json={"title": "昆的桌子", "note": "只放今天", "theme": "stone"})
    assert saved.status_code == 200
    profile = saved.json()["profile"]
    assert profile == {"title": "昆的桌子", "note": "只放今天", "theme": "stone"}


def test_daily_review_moves_unfinished_work(client):
    today = client.get("/api/board").json()["clock"]["today"]
    created = client.post("/api/todos", json={"title": "还没做的材料", "due_date": today})
    todo_id = created.json()["todos"][0]["id"]
    saved = client.post(
        "/api/reviews/daily",
        json={
            "blocker": "材料还在等对方",
            "next": ["还没做的材料", "", ""],
            "items": [{"todo_id": todo_id, "action": "tomorrow"}],
        },
    )
    assert saved.status_code == 200
    body = saved.json()
    assert body["daily"]["saved"]["blocker"] == "材料还在等对方"
    assert body["todos"][0]["meta"][0] == "明天"
    assert "材料还在等对方" in body["weekly"]["blockers"]


def test_schedule_block_lands_on_the_chosen_day(client):
    today = client.get("/api/board").json()["clock"]["today"]
    saved = client.post(
        "/api/blocks",
        json={"day": today, "start": "10:00", "end": "11:00", "title": "写周报"},
    )
    assert saved.status_code == 200
    today_column = next(day for day in saved.json()["days"] if day["is_today"])
    assert today_column["blocks"][0]["title"] == "写周报"
    assert today_column["blocks"][0]["weekly"] is False
    removed = client.delete(f"/api/blocks/{today_column['blocks'][0]['id']}")
    column = next(day for day in removed.json()["days"] if day["is_today"])
    assert column["blocks"] == []


def test_weekly_routine_repeats_on_that_weekday(client):
    today = client.get("/api/board").json()["clock"]["today"]
    saved = client.post(
        "/api/blocks",
        json={"day": today, "start": "09:00", "end": "09:30", "title": "晨间整理", "repeat": True},
    )
    assert saved.status_code == 200
    hits = [
        day
        for day in saved.json()["days"]
        if any(block["title"] == "晨间整理" for block in day["blocks"])
    ]
    assert len(hits) == 1
    assert hits[0]["is_today"]
    block = next(item for item in hits[0]["blocks"] if item["title"] == "晨间整理")
    assert block["weekly"] is True
    missed = client.delete(f"/api/blocks/{block['id']}")
    still = next(day for day in missed.json()["days"] if day["is_today"])
    assert any(item["title"] == "晨间整理" and item["weekly"] for item in still["blocks"])
    removed = client.delete(f"/api/routines/{block['id']}")
    column = next(day for day in removed.json()["days"] if day["is_today"])
    assert all(item["title"] != "晨间整理" for item in column["blocks"])


def test_login_gates_the_api(tmp_path, monkeypatch):
    monkeypatch.setenv("DAYDESK_DB", str(tmp_path / "locked.db"))
    monkeypatch.setenv("DAYDESK_TOKEN", "")
    _allow_admin(monkeypatch)
    with TestClient(app) as locked:
        assert locked.get("/api/health").status_code == 200
        assert locked.get("/api/board").status_code == 401
        assert locked.get("/", follow_redirects=False).status_code == 302
        assert locked.post("/api/login", json={"username": "kun", "password": "secret-pass"}).status_code == 401
        assert locked.post("/api/register", json={"username": "kun", "password": "secret-pass"}).status_code == 401
        assert locked.post(
            "/api/register",
            json={"username": "kun", "password": "secret-pass", "admin_token": "admin-token"},
        ).status_code == 204
        account = locked.get("/api/board").json()["account"]
        assert account == {"username": "kun", "admin": True, "must_change_password": False}
        assert locked.post("/api/logout").status_code == 204
        assert locked.get("/api/board").status_code == 401


def test_logout_link_ends_the_session(tmp_path, monkeypatch):
    monkeypatch.setenv("DAYDESK_DB", str(tmp_path / "logout.db"))
    monkeypatch.setenv("DAYDESK_TOKEN", "")
    _allow_admin(monkeypatch)
    with TestClient(app) as client:
        registered = client.post(
            "/api/register",
            json={"username": "kun", "password": "secret-pass", "admin_token": "admin-token"},
        )
        assert registered.status_code == 204
        page = client.get("/")
        assert 'href="/logout"' in page.text
        left = client.get("/logout", follow_redirects=False, headers={"x-forwarded-proto": "https"})
        assert left.status_code == 302
        assert left.headers["location"] == "/login"
        cleared = left.headers["set-cookie"].lower()
        assert "max-age=0" in cleared
        assert "secure" in cleared
        assert client.get("/api/board").status_code == 401
        assert client.get("/login", follow_redirects=False).status_code == 200


def test_desks_stay_separate(client):
    created = client.post("/api/todos", json={"title": "只有昆看得到"})
    todo_id = created.json()["todos"][0]["id"]
    invite = client.post("/api/invites")
    assert invite.status_code == 200
    switched = client.post(
        "/api/register",
        json={"username": "lin", "password": "another-pass", "invite": invite.json()["code"]},
    )
    assert switched.status_code == 204
    body = client.get("/api/board").json()
    assert body["account"]["username"] == "lin"
    assert body["todos"] == []
    missed = client.post(f"/api/todos/{todo_id}/done")
    assert missed.status_code == 400
    client.post("/api/login", json={"username": "kun", "password": "secret-pass"})
    restored = client.get("/api/board").json()
    assert restored["account"]["username"] == "kun"
    assert restored["todos"][0]["title"] == "只有昆看得到"


def test_first_account_claims_the_old_desk(tmp_path, monkeypatch):
    db = tmp_path / "daydesk.db"
    monkeypatch.setenv("DAYDESK_DB", str(db))
    monkeypatch.setenv("DAYDESK_TOKEN", "secret-token")
    _allow_admin(monkeypatch)
    conn = sqlite3.connect(db)
    store._migrate(conn)
    conn.execute(
        """
        INSERT INTO todos (
          title, due_date, priority, status, goal_id, postpone_count,
          waiting_since, source, created_at
        ) VALUES ('原来的待办', NULL, 'normal', 'open', NULL, 0, NULL, 'manual', '2026-01-01T00:00:00+08:00')
        """
    )
    conn.commit()
    conn.close()
    with TestClient(app) as first:
        assert first.get("/api/auth").json() == {"claim_legacy": True, "claim_token": True, "needs_admin": True}
        refused = first.post(
            "/api/register",
            json={"username": "kun", "password": "secret-pass", "admin_token": "admin-token"},
        )
        assert refused.status_code == 401
        assert db.exists()
        claimed = first.post(
            "/api/register",
            json={
                "username": "kun",
                "password": "secret-pass",
                "token": "secret-token",
                "admin_token": "admin-token",
            },
        )
        assert claimed.status_code == 204
        assert first.get("/api/board").json()["todos"][0]["title"] == "原来的待办"
        assert not db.exists()
        assert (tmp_path / "desks" / "1.db").exists()
        invite = first.post("/api/invites")
        other = first.post(
            "/api/register",
            json={"username": "lin", "password": "another-pass", "invite": invite.json()["code"]},
        )
        assert other.status_code == 204
        assert first.get("/api/board").json()["todos"] == []


def test_invite_is_required_and_single_use(client):
    blocked = client.post("/api/register", json={"username": "lin", "password": "another-pass"})
    assert blocked.status_code == 400
    assert "邀请码" in blocked.json()["detail"]
    created = client.post("/api/invites")
    code = created.json()["code"]
    listed = client.get("/api/invites").json()[0]
    assert listed["code"] == code
    assert listed["status"] == "open"
    joined = client.post("/api/register", json={"username": "lin", "password": "another-pass", "invite": code})
    assert joined.status_code == 204
    assert client.get("/api/board").json()["account"]["admin"] is False
    assert client.post("/api/invites").status_code == 403
    reused = client.post("/api/register", json={"username": "wei", "password": "another-pass", "invite": code})
    assert reused.status_code == 400


def test_revoked_invite_can_be_deleted(client):
    created = client.post("/api/invites").json()
    revoked = client.post(f"/api/invites/{created['id']}/revoke")
    assert revoked.status_code == 200
    assert revoked.json()[0]["status"] == "revoked"
    removed = client.delete(f"/api/invites/{created['id']}")
    assert removed.status_code == 200
    assert removed.json() == []
    fresh = client.post("/api/invites").json()
    blocked = client.delete(f"/api/invites/{fresh['id']}")
    assert blocked.status_code == 400
    assert client.get("/api/invites").json()[0]["id"] == fresh["id"]


def test_stranger_cannot_take_admin(tmp_path, monkeypatch):
    monkeypatch.setenv("DAYDESK_DB", str(tmp_path / "daydesk.db"))
    monkeypatch.setenv("DAYDESK_TOKEN", "")
    _allow_admin(monkeypatch)
    with TestClient(app) as first:
        early = first.post("/api/register", json={"username": "lin", "password": "another-pass"})
        assert early.status_code == 400
        wrong = first.post(
            "/api/register",
            json={"username": "kun", "password": "secret-pass", "admin_token": "nope"},
        )
        assert wrong.status_code == 401
        assert first.get("/api/auth").json()["needs_admin"] is True


def test_repeating_todo_comes_back_after_it_is_done(client):
    today = client.get("/api/board").json()["clock"]["today"]
    created = client.post("/api/todos", json={"title": "写周报", "due_date": today, "repeat": "weekly"})
    todo_id = created.json()["todos"][0]["id"]
    done = client.post(f"/api/todos/{todo_id}/done")
    body = done.json()
    assert "写周报" in body["daily"]["report"]
    nxt = next(item for item in body["todos"] if item["status"] == "open")
    assert nxt["repeat"] == "weekly"
    assert nxt["due_date"] == nxt["start_date"]
    assert nxt["due_date"] > today
    assert nxt["id"] not in [item["id"] for item in body["top3"]]
    removed = client.post(f"/api/todos/{nxt['id']}/drop")
    assert [item for item in removed.json()["todos"] if item["status"] == "open"] == []


def test_steps_finish_the_todo_and_return_next_time(client):
    created = client.post("/api/todos", json={"title": "准备会议", "repeat": "weekly"})
    todo_id = created.json()["todos"][0]["id"]
    client.post(f"/api/todos/{todo_id}/steps", json={"title": "列议程"})
    second = client.post(f"/api/todos/{todo_id}/steps", json={"title": "发通知"})
    todo = next(item for item in second.json()["todos"] if item["id"] == todo_id)
    half = client.post(f"/api/todos/{todo_id}/steps/{todo['steps'][0]['id']}")
    still = next(item for item in half.json()["todos"] if item["id"] == todo_id)
    assert still["status"] == "open"
    assert still["steps"][0]["done"] is True
    finished = client.post(f"/api/todos/{todo_id}/steps/{todo['steps'][1]['id']}")
    spawned = next(item for item in finished.json()["todos"] if item["status"] == "open")
    assert spawned["title"] == "准备会议"
    assert [step["title"] for step in spawned["steps"]] == ["列议程", "发通知"]
    assert [step["done"] for step in spawned["steps"]] == [False, False]


def test_later_todo_stays_out_of_today(client):
    from datetime import date, timedelta

    today = client.get("/api/board").json()["clock"]["today"]
    year, month, day = [int(part) for part in today.split("-")]
    tomorrow = (date(year, month, day) + timedelta(days=1)).isoformat()
    refused = client.post("/api/todos", json={"title": "日期反了", "start_date": tomorrow, "due_date": today})
    assert refused.status_code == 400
    created = client.post("/api/todos", json={"title": "明天再看", "start_date": tomorrow, "due_date": tomorrow})
    body = created.json()
    assert body["top3"] == []
    todo = body["todos"][0]
    assert todo["kind"] == "later"
    shown = client.post(f"/api/todos/{todo['id']}/show")
    assert shown.json()["top3"][0]["title"] == "明天再看"


def test_unscheduled_todo_leaves_the_day_once_placed(client):
    today = client.get("/api/board").json()["clock"]["today"]
    created = client.post("/api/todos", json={"title": "排进日程", "due_date": today})
    todo_id = created.json()["todos"][0]["id"]
    day = next(item for item in created.json()["days"] if item["is_today"])
    assert day["unscheduled"] == [{"id": todo_id, "title": "排进日程"}]
    placed = client.post(
        "/api/blocks",
        json={"day": today, "start": "10:00", "end": "11:00", "title": "排进日程", "todo_id": todo_id},
    )
    day = next(item for item in placed.json()["days"] if item["is_today"])
    assert day["unscheduled"] == []
    assert day["blocks"][0]["todo_id"] == todo_id


def test_configured_user_becomes_admin_on_startup(tmp_path, monkeypatch):
    monkeypatch.setenv("DAYDESK_DB", str(tmp_path / "daydesk.db"))
    monkeypatch.setenv("DAYDESK_TOKEN", "")
    _allow_admin(monkeypatch)
    with TestClient(app) as first:
        assert first.post(
            "/api/register",
            json={"username": "kun", "password": "secret-pass", "admin_token": "admin-token"},
        ).status_code == 204
    conn = sqlite3.connect(tmp_path / "accounts.db")
    conn.execute("UPDATE users SET is_admin = 0")
    conn.commit()
    conn.close()
    with TestClient(app) as again:
        assert again.post("/api/login", json={"username": "kun", "password": "secret-pass"}).status_code == 204
        assert again.get("/api/board").json()["account"]["admin"] is True


def test_changing_password_replaces_the_old_one(client):
    other = store.login("kun", "secret-pass")
    wrong = client.post("/api/account/password", json={"current": "nope-pass", "new": "fresh-pass"})
    assert wrong.status_code == 400
    same = client.post("/api/account/password", json={"current": "secret-pass", "new": "secret-pass"})
    assert same.status_code == 400
    changed = client.post("/api/account/password", json={"current": "secret-pass", "new": "fresh-pass"})
    assert changed.status_code == 200
    assert changed.json()["account"]["must_change_password"] is False
    assert store.user_for_session(other) is None
    assert client.get("/api/board").status_code == 200
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "kun", "password": "secret-pass"}).status_code == 401
    assert client.post("/api/login", json={"username": "kun", "password": "fresh-pass"}).status_code == 204


def test_reset_password_must_be_changed_before_the_desk_works(client):
    invite = client.post("/api/invites").json()["code"]
    joined = client.post(
        "/api/register",
        json={"username": "lin", "password": "another-pass", "invite": invite},
    )
    assert joined.status_code == 204
    assert client.post("/api/login", json={"username": "kun", "password": "secret-pass"}).status_code == 204
    members = client.get("/api/members").json()
    me = next(item for item in members if item["self"])
    lin = next(item for item in members if item["username"] == "lin")
    assert client.post(f"/api/members/{me['id']}/reset-password").status_code == 400
    reset = client.post(f"/api/members/{lin['id']}/reset-password")
    assert reset.status_code == 200
    temporary = reset.json()["password"]
    assert reset.json()["username"] == "lin"
    assert client.post("/api/login", json={"username": "lin", "password": "another-pass"}).status_code == 401
    assert client.post("/api/login", json={"username": "lin", "password": temporary}).status_code == 204
    assert client.get("/api/board").json()["account"]["must_change_password"] is True
    blocked = client.post("/api/todos", json={"title": "还不能写"})
    assert blocked.status_code == 403
    assert "新密码" in blocked.json()["detail"]
    changed = client.post("/api/account/password", json={"current": temporary, "new": "lin-new-pass"})
    assert changed.status_code == 200
    assert changed.json()["account"]["must_change_password"] is False
    assert client.post("/api/todos", json={"title": "现在可以写"}).status_code == 200
    assert client.get("/api/members").status_code == 403
