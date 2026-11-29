# Nexus AI — Tổng hợp dự án

## 1. Tổng quan

Nexus AI là trợ lý AI cá nhân giao tiếp qua **trang chat local** (web, localhost): hội thoại có
bộ nhớ dài hạn, nghiên cứu thông tin trên Internet, lời nhắc chủ động push qua SSE.

**Stack:** FastAPI + uvicorn · PostgreSQL (SQLAlchemy 2.0 async + asyncpg) · Google Gemini
(`google-genai`) · httpx · pydantic-settings. Docker Compose gồm app (`python:3.12-slim`) + `postgres:16`.
Tracker công việc chính: **TASK.md** (T01–T69 theo 11 EPIC + EPIC 12 web local).

> **Lịch sử:** dự án gốc dùng webhook Telegram/Zalo/Messenger + reverse proxy Caddy — đã **xóa hẳn**
> (commit `c6ab6d3`), thay bằng kênh web local. EPIC 03/08 trong TASK.md được đánh dấu thay thế.

## 2. Kiến trúc & luồng tin nhắn

```
Trang chat (GET / — app/static/index.html)
  ├─ POST /chat {text} → queue.enqueue (trả 202 — T58)
  ├─ GET  /chat/history → đọc messages từ DB
  └─ GET  /chat/stream (SSE) ← hub.publish
        ↑
  worker (1 task): handle_message (retry ≤3, 429 → dead-letter ngay — T59)
      → UserRepository / MemoryManager / ConversationRepository (lịch sử 20 tin — T31)
      → retriever.retrieve (xếp hạng ký ức theo câu hỏi) + context_builder (prompts/assistant.md)
      → llm.generate — vòng lặp tool tối đa 3 lượt (qua LLM_GATE — T60)
           SAVE_PREFERENCE · SAVE_MEMORY · MANAGE_MEMORY · RESEARCH · REMINDER
      → lưu message → hub.publish(reply); extractor.spawn chạy nền (T32)
  scheduler nhắc đến hạn → notifier.notify → send_text("web") → hub.publish (T50/T51)
```

**SSE hub** (`app/channels/web.py`): in-process, mỗi tab 1 `asyncio.Queue`, publish bắn mọi tab,
heartbeat `: ping` 25s. Không tab nào mở → tin mất nhưng đã lưu DB (mở lại trang thấy qua history).

**User cố định:** `channel="web"`, `channel_user_id="local"` — không đổi schema DB.

**Các gói:**

| Gói | Vai trò |
|---|---|
| `api/` | REST API `/api` — X-API-Key, đọc + xóa memory/reminder, pydantic schemas |
| `channels/` | `base.py` (IncomingMessage + dispatcher `send_text`), `web.py` (router `/`, `/chat`, `/chat/stream`, `/chat/history` + SSE hub) |
| `static/` | `index.html` — UI chat 1 file (inline CSS/JS, EventSource tự reconnect) |
| `conversation/` | `handler` điều phối lượt; `tools.py` khai báo + thực thi tool LLM |
| `agents/research.py` | Pipeline nghiên cứu: tạo truy vấn → tìm kiếm → lọc → tóm tắt → lưu → định dạng |
| `memory/` | `manager` (validate/CRUD/markdown), `retriever` (token-ranking), `extractor` (trích xuất nền) |
| `reminders/` | `service` (CRUD + múi giờ + lặp), `notifier` (push qua SSE hub), `scheduler` (quét 60s) |
| `research/` | `search` (ddgs), `collector` (fetch HTML + RSS), `filter` (trùng lặp/liên quan), `summarizer` |
| `database/` | `models` (8 bảng) + `repository` (mỗi entity một repo, commit trong method) |
| `core/` | `config` (pydantic-settings), `llm` (retry/backoff + `LLM_GATE`), `queue` (async queue + retry/dead-letter, T58–T59), `ratelimit` (`RateGate`, T60), `alert` (`ALERT_WEBHOOK_URL`, T69) |

## 3. Trạng thái các EPIC

| EPIC | Nội dung | Trạng thái |
|---|---|---|
| 01 | Project init (FastAPI, env, Docker) | ✅ Xong |
| 02 | Database & user management | ✅ Xong (không Alembic — dùng `create_all`) |
| 03 | ~~Telegram integration~~ | 🔄 **Thay bằng kênh web local** (EPIC 12) |
| 04 | AI conversation (tool-calling) | ✅ Xong |
| 05 | Memory management (T31–T37) | ✅ Xong |
| 06 | Research agent (T38–T47) | ✅ Xong |
| 07 | Reminder system (T48–T53) | ✅ Xong |
| 08 | ~~Zalo & Messenger~~ | 🔄 **Thay bằng kênh web local** (EPIC 12) |
| 09 | Background queue & rate limiting (T58–T60) | ✅ Xong |
| 10 | Testing & CI (T61–T64) | ✅ Xong (173 tests, CI GitHub Actions) |
| 11 | Deployment & ops (T65–T69) | ✅ Xong (compose full-stack, fail-fast DATABASE_URL, /health, README, alert tùy chọn) |
| 12 | Web local chat (thay EPIC 03/08) | ✅ Xong (POST /chat + SSE + history, xóa 3 kênh + Caddy) |

## 4. Quy ước kỹ thuật (bắt buộc khi sửa code)

- **Datetime lưu naive-UTC:** `datetime.now(UTC).replace(tzinfo=None)` — khớp `func.now()` của Postgres.
  Đổi múi giờ chỉ ở biên vào/ra qua `zoneinfo`; tz của user nằm ở `user_preferences['timezone']`,
  mặc định `Asia/Ho_Chi_Minh`.
- **Schema:** `Base.metadata.create_all` khi boot; thêm cột vào bảng cũ → `ALTER TABLE ... ADD COLUMN
  IF NOT EXISTS` idempotent trong `init_db()` (`app/database/connection.py`). Không dùng Alembic.
- **Repository:** class bọc một `AsyncSession`, commit trong method, mọi truy vấn scope theo `user_id`.
- **Tool LLM:** hằng `types.Tool` trong `conversation/tools.py` + nhánh trong `execute()` trả chuỗi
  tiếng Việt; model học id qua kết quả dạng `id=N` và tool liệt kê danh sách.
- **LLM trả JSON:** `llm.generate(..., response_schema=...)` rồi `json.loads(response.text)`.
- **Task nền** (extractor / scheduler / cleanup): `asyncio.create_task` trong lifespan, mở session riêng
  mỗi lần chạy, nuốt lỗi + log, `cancel()` ở `finally`; giữ tham chiếu task để tránh bị GC.
- **Thư viện chuyên dụng:** `ddgs` (search, có retry), `feedparser` (RSS), `beautifulsoup4` (trích HTML).
- **Test (EPIC 10):** sync tests + `asyncio.run` (không pytest-asyncio); `tests/conftest.py` ép
  `DATABASE_URL` → DB riêng `nexus_ai_test` TRƯỚC khi import app (engine bind lúc import) và swap
  engine sang **NullPool** (pool mặc định dính "attached to a different loop" với asyncio.run từng test);
  test DB gắn marker `db` + fixture `db_run(scenario)` — TOÀN BỘ scenario chạy trong MỘT loop
  (truncate trước/sau, skip tự động khi Postgres khôngreachable); không bao giờ `with TestClient(app)`
  (vô tình chạy lifespan); monkeypatch theo bound name trong module under test.
- Ghi chú/hàm và nội dung người dùng: **tiếng Việt**. Namespace packages (không `__init__.py`).

## 5. Chạy & kiểm chứng

```bash
# .env cần: GEMINI_API_KEY (+ DATABASE_URL nếu host-run — xem .env.example)
docker compose up -d --build   # app + Postgres; compose tự override DATABASE_URL → host `db`
uvicorn app.main:app --reload   # host-run (cần Postgres local)
curl localhost:8000/health      # 200 {status,db,queue,errors} / 503 degraded
# mở trang chat: http://localhost:8000  (compose bind 127.0.0.1:8000)

# Tests (CI: .github/workflows/ci.yml — 2 job: test + docker-build)
pytest -q                      # đủ bộ (cần Postgres — DB test riêng nexus_ai_test)
pytest -q -m "not db"          # không cần Postgres

# Chat qua curl (thay webhook):
curl -X POST localhost:8000/chat -H 'Content-Type: application/json' -d '{"text":"xin chào"}'
curl -sN localhost:8000/chat/stream     # SSE: reply + lời nhắc
curl localhost:8000/chat/history

# REST API: đặt API_KEY trong .env rồi restart
curl -H 'X-API-Key: YOUR_KEY' localhost:8000/api/stats

# E2E live (ngoài CI, chờ quota Gemini — 429 → exit 1):
.venv/bin/python -m scripts.e2e_live
```

Lưu ý: Gemini free-tier giới hạn ~20 request/ngày — test nhiều sẽ gặp `429 RESOURCE_EXHAUSTED`.
Các pipeline đã có fallback: research suy giảm còn title+link, extractor nuốt lỗi, query-gen dùng
câu hỏi gốc. Queue (EPIC 09) + test (EPIC 10) kiểm chứng bằng unit test + curl — không cần live LLM.

## 6. Việc còn lại & điểm đã biết

- **Cả 12 EPIC (gồm web local) + REST API + hardening đã xong.** Việc lẻ: e2e live bước
  **reminder** còn chờ quota Gemini (bước memory đã PASS live 2026-11-25; lần chạy sau đó trúng 429).
- **Web local (EPIC 12):** thay hoàn toàn Telegram/Zalo/Messenger + Caddy (commit `c6ab6d3`).
  Trang chat `GET /` (UI 1 file `app/static/index.html`), `POST /chat` → 202 (queue),
  `GET /chat/stream` = SSE (reply + lời nhắc, heartbeat 25s), `GET /chat/history`.
  User cố định `channel="web"` / `channel_user_id="local"` — không đổi schema DB.
  Config bỏ 9 biến `telegram_*/zalo_*/messenger_*`; `.env` cũ chứa biến này vẫn load được
  (`extra="ignore"` trong Settings).
- **REST API:** `/api` với header `X-API-Key` — `API_KEY` trống = **tắt** (404), key sai/thiếu = 401;
  scope GET + DELETE memory/reminder; PII chỉ trả khi có key. 20 tests (`tests/test_api_rest.py`).
- **EPIC 11:** compose full-stack (healthcheck/restart/log rotation, PG chỉ `127.0.0.1`,
  app chỉ `127.0.0.1:8000` — web chat không auth), `DATABASE_URL` fail-fast khi trống,
  `/health` 200/503 + queue stats + error counter, README tiếng Việt,
  alert tùy chọn `ALERT_WEBHOOK_URL` (500 + dead-letter).
- **Test:** 173 tests (đã xóa test webhook 3 kênh, thêm `tests/test_web_chat.py`) —
  CI `.github/workflows/ci.yml` (Python 3.12 + postgres:16 service, job docker-build).
  Lưu ý: `LLM_GATE` trong `llm.py` từng bị mất trong commit `a709840` → đã khôi phục ở đầu EPIC 10.
- **Queue (EPIC 09):** in-memory — mất job đang chờ khi restart (`POST /chat` đã trả 202 nên
  không redeliver; queue đầy → 503); 1 worker FIFO (giữ thứ tự hội thoại);
  notifier/scheduler KHÔNG qua queue (push thẳng qua SSE hub, retry theo tick).
- **Bảo mật:** trang chat **không auth** — compose bind `127.0.0.1:8000` (local-only;
  muốn LAN phải tự đổi ports + chấp nhận rủi ro); `database_url` mặc định `""` + fail-fast —
  mọi secret chỉ nằm trong `.env` (không commit).
- **Giới hạn đã biết:** lời nhắc chủ động chỉ hiện khi tab chat đang mở (SSE) — đóng tab thì
  không push (xem lại qua `/api/users/{id}/reminders`); Gemini free-tier ~20 req/ngày → 429
  vào dead-letter ngay.
- **Kiểm chứng đã chạy:** 173 tests green (toàn bộ db trên Postgres local, skip khi không có PG);
  curl `/chat` → 202 + SSE push; e2e live: quota probe + memory PASS với Gemini thật,
  cleanup 0 rows — bước reminder chờ lần chạy sau (quota 20/ngày).
