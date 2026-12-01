"""Test outbox email (EPIC 14): planner thuần + [db] scheduler gửi/thử lại/chống trùng (T95)."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.core import mailer
from app.core.config import settings
from app.database.models import EmailOutbox
from app.mail import planner
from app.reminders import scheduler

VN = ZoneInfo("Asia/Ho_Chi_Minh")


# ═══════════════════ pure: đọc cài đặt + khung giờ ═══════════════════

def test_lead_minutes_default_and_clamp():
    assert planner.lead_minutes({}) == 0
    assert planner.lead_minutes({planner.PREF_LEAD: "15"}) == 15
    assert planner.lead_minutes({planner.PREF_LEAD: "999999"}) == planner.MAX_LEAD_MINUTES  # clamp
    assert planner.lead_minutes({planner.PREF_LEAD: "-5"}) == 0
    assert planner.lead_minutes({planner.PREF_LEAD: "abc"}) == 0  # lỗi → 0


def test_parse_window_variants():
    assert planner.parse_window("") is None
    assert planner.parse_window(None) is None
    start, end = planner.parse_window("08:00-21:00")
    assert (start.hour, start.minute, end.hour, end.minute) == (8, 0, 21, 0)
    # window qua đêm: start > end — hợp lệ
    start, end = planner.parse_window("22:00-06:00")
    assert start.hour == 22 and end.hour == 6


def test_parse_window_invalid():
    assert planner.parse_window("8h-21h") is None        # lỗi cú pháp → 24h
    assert planner.parse_window("08:00-08:00") is None   # start == end → 24h
    assert planner.parse_window("25:00-99:99") is None


def test_clamp_no_window_passthrough():
    send_at = datetime(2026, 12, 1, 3, 0, 0)
    assert planner.clamp_to_window(send_at, None, VN) == send_at


def test_clamp_inside_window_unchanged():
    # 10:00 UTC = 17:00 VN — nằm trong 08:00-21:00
    send_at = datetime(2026, 12, 1, 10, 0, 0)
    window = planner.parse_window("08:00-21:00")
    assert planner.clamp_to_window(send_at, window, VN) == send_at


def test_clamp_before_start_delays_to_start():
    # 22:00 UTC 30/11 = 05:00 VN 01/12 — trước 08:00 → dời tới 08:00 VN = 01:00 UTC 01/12
    send_at = datetime(2026, 11, 30, 22, 0, 0)
    window = planner.parse_window("08:00-21:00")
    result = planner.clamp_to_window(send_at, window, VN)
    assert result == datetime(2026, 12, 1, 1, 0, 0)   # chỉ TRỄ, không sớm hơn
    assert result >= send_at


def test_clamp_after_end_delays_to_next_start():
    # 17:00 UTC = 00:00 VN 02/12 — sau 21:00 → 08:00 VN 02/12 = 01:00 UTC 02/12
    send_at = datetime(2026, 12, 1, 17, 0, 0)
    window = planner.parse_window("08:00-21:00")
    result = planner.clamp_to_window(send_at, window, VN)
    assert result == datetime(2026, 12, 2, 1, 0, 0)
    assert result >= send_at


def test_clamp_overnight_window():
    window = planner.parse_window("22:00-06:00")
    # 12:00 UTC = 19:00 VN — ngoài window qua đêm → 22:00 VN cùng ngày = 15:00 UTC
    outside = datetime(2026, 12, 1, 12, 0, 0)
    result = planner.clamp_to_window(outside, window, VN)
    assert result == datetime(2026, 12, 1, 15, 0, 0)
    # 16:00 UTC = 23:00 VN — nằm trong window → giữ nguyên
    inside = datetime(2026, 12, 1, 16, 0, 0)
    assert planner.clamp_to_window(inside, window, VN) == inside


# ═══════════════════ [db] planner ═══════════════════

async def _count_rows(session, user_id: int) -> int:
    rows = (await session.execute(
        select(EmailOutbox).where(EmailOutbox.user_id == user_id)
    )).scalars().all()
    return len(rows)


@pytest.mark.db
def test_schedule_occurrence_deduplicates(db_run):
    from app.database.repository import ReminderRepository, UserRepository

    async def scenario(session):
        user = await UserRepository(session).get_or_create("web", "u1")
        occ = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=2)
        reminder = await ReminderRepository(session).add(user.id, "việc", occ)
        prefs = {planner.PREF_LEAD: "15"}

        await planner.schedule_occurrence(session, user_id=user.id, reminder_id=reminder.id, occurrence=occ, prefs=prefs)
        await planner.schedule_occurrence(session, user_id=user.id, reminder_id=reminder.id, occurrence=occ, prefs=prefs)

        assert await _count_rows(session, user.id) == 2   # 1 fire + 1 lead — không nhân bản
        rows = (await session.execute(
            select(EmailOutbox).where(EmailOutbox.user_id == user.id)
        )).scalars().all()
        lead = next(r for r in rows if r.kind == "lead")
        fire = next(r for r in rows if r.kind == "fire")
        assert lead.send_at == occ - timedelta(minutes=15)
        assert fire.send_at == occ

    db_run(scenario)


@pytest.mark.db
def test_schedule_occurrence_no_lead_when_disabled(db_run):
    from app.database.repository import ReminderRepository, UserRepository

    async def scenario(session):
        user = await UserRepository(session).get_or_create("web", "u1")
        occ = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=2)
        reminder = await ReminderRepository(session).add(user.id, "việc", occ)
        await planner.schedule_occurrence(session, user_id=user.id, reminder_id=reminder.id, occurrence=occ, prefs={})
        rows = (await session.execute(
            select(EmailOutbox).where(EmailOutbox.user_id == user.id)
        )).scalars().all()
        assert [r.kind for r in rows] == ["fire"]   # lead_minutes=0 → chỉ fire

    db_run(scenario)


@pytest.mark.db
def test_replan_user_rebuilds_lead_rows(db_run):
    from app.database.repository import ReminderRepository, UserRepository

    async def scenario(session):
        repo = UserRepository(session)
        user = await repo.get_or_create("web", "u1")
        occ = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=3)
        reminder = await ReminderRepository(session).add(user.id, "việc", occ)

        # ban đầu không lead → chỉ fire
        await planner.schedule_occurrence(session, user_id=user.id, reminder_id=reminder.id, occurrence=occ, prefs={})
        assert await _count_rows(session, user.id) == 1

        # bật lead 15' → replan sinh row lead từ fire pending
        await repo.set_preference(user.id, planner.PREF_LEAD, "15")
        await planner.replan_user(session, user.id)
        rows = (await session.execute(
            select(EmailOutbox).where(EmailOutbox.user_id == user.id)
        )).scalars().all()
        assert sorted(r.kind for r in rows) == ["fire", "lead"]
        lead = next(r for r in rows if r.kind == "lead")
        assert lead.send_at == occ - timedelta(minutes=15)

        # tắt lead → replan xóa row lead, giữ fire
        await repo.set_preference(user.id, planner.PREF_LEAD, "0")
        await planner.replan_user(session, user.id)
        rows = (await session.execute(
            select(EmailOutbox).where(EmailOutbox.user_id == user.id)
        )).scalars().all()
        assert [r.kind for r in rows] == ["fire"]

    db_run(scenario)


@pytest.mark.db
def test_void_pending_keeps_sent_rows(db_run):
    from app.database.repository import ReminderRepository, UserRepository

    async def scenario(session):
        user = await UserRepository(session).get_or_create("web", "u1")
        occ = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)
        reminder = await ReminderRepository(session).add(user.id, "việc", occ)
        await planner.schedule_occurrence(session, user_id=user.id, reminder_id=reminder.id, occurrence=occ, prefs={})
        # đánh dấu 1 row đã gửi
        row = (await session.execute(
            select(EmailOutbox).where(EmailOutbox.user_id == user.id)
        )).scalars().one()
        row.status = "sent"
        await session.commit()

        await planner.void_pending(session, reminder.id)
        remaining = (await session.execute(
            select(EmailOutbox).where(EmailOutbox.user_id == user.id)
        )).scalars().all()
        assert len(remaining) == 1 and remaining[0].status == "sent"   # sent không bị đụng

    db_run(scenario)


@pytest.mark.db
def test_create_and_update_reminder_hook_outbox(db_run):
    from app.database.repository import ReminderRepository, UserRepository
    from app.reminders import service

    async def scenario(session):
        user = await UserRepository(session).get_or_create("web", "u1")
        future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
        reminder = await service.create_reminder(session, user.id, "họp", future, "none")
        assert await _count_rows(session, user.id) == 1     # hook create sinh fire row

        # đổi lịch → row cũ voided, sinh theo occurrence mới
        new_time = (datetime.now(UTC) + timedelta(days=2)).isoformat()
        await service.update_reminder(session, user.id, reminder.id, remind_at_raw=new_time)
        rows = (await session.execute(
            select(EmailOutbox).where(EmailOutbox.user_id == user.id)
        )).scalars().all()
        assert len(rows) == 1
        assert rows[0].occurrence == reminder.remind_at      # update đã refresh

        # xóa reminder → FK cascade xóa outbox
        await ReminderRepository(session).delete(user.id, reminder.id)
        assert await _count_rows(session, user.id) == 0

    db_run(scenario)


# ═══════════════════ [db] scheduler email ═══════════════════

def _enable_email(monkeypatch) -> "AsyncMock":
    """SMTP 'đã cấu hình' + mailer.send là AsyncMock — trả về mock để assert."""
    from unittest.mock import AsyncMock

    monkeypatch.setattr(settings, "smtp_host", "smtp.test")
    mock = AsyncMock()
    monkeypatch.setattr(mailer, "send", mock)
    return mock


async def _seed_email_user(session, window: str = ""):
    from app.database.repository import UserRepository

    repo = UserRepository(session)
    user = await repo.get_or_create("web", "u1")
    await repo.set_preference(user.id, planner.PREF_EMAIL, "nam@test.dev")
    await repo.set_preference(user.id, planner.PREF_ENABLED, "on")
    await repo.set_preference(user.id, planner.PREF_WINDOW, window)   # "" = 24h — chống flaky
    return user


async def _due_outbox(session, user_id: int, reminder_id: int, occurrence: datetime) -> EmailOutbox:
    await planner.schedule_occurrence(
        session, user_id=user_id, reminder_id=reminder_id,
        occurrence=occurrence, prefs={},     # lead=0 → chỉ fire
    )
    row = (await session.execute(
        select(EmailOutbox).where(EmailOutbox.user_id == user_id)
    )).scalars().one()
    row.send_at = occurrence                # đã là occurrence (lead=0)
    await session.commit()
    return row


@pytest.mark.db
def test_email_sent_when_due(db_run, monkeypatch):
    from app.database.repository import ReminderRepository

    _enable_email(monkeypatch)
    send_mock = mailer.send

    async def scenario(session):
        user = await _seed_email_user(session)
        due = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=2)
        reminder = await ReminderRepository(session).add(user.id, "họp sprint", due)
        await _due_outbox(session, user.id, reminder.id, due)

        await scheduler.run_once()

        send_mock.assert_awaited_once()
        assert send_mock.await_args.args[0] == "nam@test.dev"
        session.expire_all()
        row = (await session.execute(select(EmailOutbox))).scalars().one()
        assert row.status == "sent"
        assert row.attempts == 1
        assert row.sent_at is not None

    db_run(scenario)


@pytest.mark.db
def test_email_not_resent_after_sent(db_run, monkeypatch):
    """Chống gửi trùng: row đã 'sent' không bao giờ được chọn lại (kể cả restart)."""
    from app.database.repository import ReminderRepository

    _enable_email(monkeypatch)
    send_mock = mailer.send

    async def scenario(session):
        user = await _seed_email_user(session)
        due = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=2)
        reminder = await ReminderRepository(session).add(user.id, "việc", due)
        await _due_outbox(session, user.id, reminder.id, due)

        await scheduler.run_once()
        await scheduler.run_once()          # tick thứ hai (mô phỏng restart/crash sau khi gửi)

        assert send_mock.await_count == 1   # KHÔNG gửi lại

    db_run(scenario)


@pytest.mark.db
def test_email_skipped_when_disabled(db_run, monkeypatch):
    from app.database.repository import ReminderRepository, UserRepository

    _enable_email(monkeypatch)
    send_mock = mailer.send

    async def scenario(session):
        user = await _seed_email_user(session)
        await UserRepository(session).set_preference(user.id, planner.PREF_ENABLED, "off")
        due = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=2)
        reminder = await ReminderRepository(session).add(user.id, "việc", due)
        await _due_outbox(session, user.id, reminder.id, due)

        await scheduler.run_once()

        send_mock.assert_not_awaited()      # tắt email → không gửi, không retry
        session.expire_all()
        row = (await session.execute(select(EmailOutbox))).scalars().one()
        assert row.status == "skipped"       # terminal

    db_run(scenario)


@pytest.mark.db
def test_email_delayed_outside_window(db_run, monkeypatch):
    """Ngoài khung giờ → dời send_at tới đầu window kế tiếp, GIỮ pending (không gửi)."""
    from app.database.repository import ReminderRepository

    _enable_email(monkeypatch)
    send_mock = mailer.send

    async def scenario(session):
        # window bắt đầu sau "now" 2 giờ → chắc chắn now nằm ngoài window
        now_local = datetime.now(VN)
        start_local = (now_local + timedelta(hours=2)).replace(second=0, microsecond=0)
        end_local = start_local + timedelta(minutes=30)
        window = f"{start_local:%H:%M}-{end_local:%H:%M}"
        expected_utc = start_local.astimezone(UTC).replace(tzinfo=None)

        user = await _seed_email_user(session, window=window)
        due = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1)
        reminder = await ReminderRepository(session).add(user.id, "việc", due)
        await _due_outbox(session, user.id, reminder.id, due)

        await scheduler.run_once()

        send_mock.assert_not_awaited()
        session.expire_all()
        row = (await session.execute(select(EmailOutbox))).scalars().one()
        assert row.status == "pending"                    # chưa gửi — chờ vào window
        assert row.send_at == expected_utc                # dời đúng tới đầu window
        assert row.send_at > due

    db_run(scenario)


@pytest.mark.db
def test_email_retries_then_failed_with_alert(db_run, monkeypatch):
    from unittest.mock import AsyncMock

    from app.database.repository import ReminderRepository

    _enable_email(monkeypatch)
    monkeypatch.setattr(mailer, "send", AsyncMock(side_effect=OSError("smtp down")))
    alert_mock = AsyncMock()
    monkeypatch.setattr(scheduler.alert, "send_alert", alert_mock)

    async def scenario(session):
        user = await _seed_email_user(session)
        due = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=2)
        reminder = await ReminderRepository(session).add(user.id, "việc", due)
        await _due_outbox(session, user.id, reminder.id, due)

        for _ in range(scheduler.MAX_EMAIL_ATTEMPTS):
            await scheduler.run_once()

        session.expire_all()
        row = (await session.execute(select(EmailOutbox))).scalars().one()
        assert row.status == "failed"                      # hết lượt thử → failed (terminal)
        assert row.attempts == scheduler.MAX_EMAIL_ATTEMPTS
        assert "smtp down" in (row.last_error or "")
        alert_mock.assert_awaited_once()                   # cảnh báo vận hành 1 lần

    db_run(scenario)


@pytest.mark.db
def test_stale_sending_recovered_without_double_send(db_run, monkeypatch):
    """Crash giữa chừng (status='sending') → tick sau hồi phục, không gửi trùng nếu chưa tới hạn."""
    from app.database.repository import ReminderRepository

    _enable_email(monkeypatch)
    send_mock = mailer.send

    async def scenario(session):
        user = await _seed_email_user(session)
        future = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=2)
        reminder = await ReminderRepository(session).add(user.id, "việc", future)
        await _due_outbox(session, user.id, reminder.id, future)
        row = (await session.execute(select(EmailOutbox))).scalars().one()
        row.status = "sending"          # mô phỏng crash giữa claim và gửi
        row.attempts = 1
        await session.commit()

        await scheduler.run_once()

        send_mock.assert_not_awaited()  # send_at còn tương lai → chưa tới hạn gửi
        session.expire_all()
        row = (await session.execute(select(EmailOutbox))).scalars().one()
        assert row.status == "pending"  # đã hồi phục từ 'sending'
        assert row.attempts == 1        # không mất lượt thử đã tính

    db_run(scenario)


@pytest.mark.db
def test_fire_sent_chains_next_occurrence(db_run, monkeypatch):
    """Email fire của reminder lặp đã gửi → sinh row cho occurrence kế tiếp (lead + fire)."""
    from app.database.repository import ReminderRepository, UserRepository

    _enable_email(monkeypatch)

    async def scenario(session):
        repo = UserRepository(session)
        user = await repo.get_or_create("web", "u1")
        await repo.set_preference(user.id, planner.PREF_EMAIL, "nam@test.dev")
        await repo.set_preference(user.id, planner.PREF_ENABLED, "on")
        await repo.set_preference(user.id, planner.PREF_WINDOW, "")
        await repo.set_preference(user.id, planner.PREF_LEAD, "15")

        occurrence = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)
        reminder = await ReminderRepository(session).add(user.id, "uống nước", occurrence, "daily")
        user_id = user.id                         # bắt trước expire_all (lazy-load = MissingGreenlet)
        prefs = {planner.PREF_LEAD: "15"}
        await planner.schedule_occurrence(
            session, user_id=user_id, reminder_id=reminder.id, occurrence=occurrence, prefs=prefs,
        )

        await scheduler.run_once()   # lead + fire đều đến hạn → gửi → chain occurrence kế

        session.expire_all()
        rows = (await session.execute(
            select(EmailOutbox).where(EmailOutbox.user_id == user_id)
        )).scalars().all()
        old = [r for r in rows if r.occurrence == occurrence]
        assert sorted(r.kind for r in old) == ["fire", "lead"]
        assert all(r.status == "sent" for r in old)

        next_occ = occurrence + timedelta(days=1)
        new_rows = [r for r in rows if r.occurrence == next_occ]
        assert sorted(r.kind for r in new_rows) == ["fire", "lead"]   # chuỗi tiếp tục
        assert all(r.status == "pending" for r in new_rows)
        lead_new = next(r for r in new_rows if r.kind == "lead")
        assert lead_new.send_at == next_occ - timedelta(minutes=15)

    db_run(scenario)
