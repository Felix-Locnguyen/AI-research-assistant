# Nexus AI — Trợ lý AI cá nhân (web local)

Trợ lý AI cá nhân giao tiếp qua **trang chat local** (máy này): hội thoại có bộ nhớ dài hạn,
nghiên cứu thông tin trên Internet, lời nhắc chủ động push qua SSE, xử lý nền qua hàng đợi in-process.

**Quickstart (Docker Compose — khuyến nghị):**

```bash
cp .env.example .env          # điền LLM_BASE_URL/LLM_MODEL (mặc định Ollama — xem bảng bên dưới)
docker compose up -d --build
curl localhost:8000/health    # {"status":"ok","db":"ok",...}
# mở trang chat: http://localhost:8000
```

## Stack

- **Backend:** FastAPI + uvicorn · PostgreSQL 16 (SQLAlchemy 2.0 async + asyncpg) · **Local LLM** qua OpenAI-compatible API (`openai` lib → Ollama / LM Studio, Qwen2.5-7B-Instruct Q4_K_M) · httpx · pydantic-settings
- **Docker:** app (`python:3.12-slim`) + `postgres:16-alpine`
- **Python 3.12** — không thêm dependency ngoài `requirements.txt`
- **Yêu cầu LLM:** Ollama (mặc định) hoặc LM Studio đang chạy + model đã pull/load

## Cấu trúc thư mục

```text
AI-assistant/
│
├── app/
│   ├── main.py                 # entry point, lifespan, /health, middleware log
│   │
│   ├── api/                    # REST API /api — X-API-Key, đọc + xóa
│   │   ├── routes.py
│   │   └── schemas.py
│   │
│   ├── channels/               # kênh web local + dispatcher outbound
│   │   ├── base.py             # IncomingMessage, send_text()
│   │   └── web.py              # POST /chat, SSE /chat/stream, /chat/history, hub
│   │
│   ├── static/
│   │   └── index.html          # trang chat (1 file, inline CSS/JS, không build)
│   │
│   ├── conversation/
│   │   ├── handler.py          # điều phối 1 lượt hội thoại
│   │   ├── tools.py            # khai báo + thực thi tool LLM
│   │   └── context_builder.py
│   │
│   ├── agents/
│   │   └── research.py         # pipeline nghiên cứu
│   │
│   ├── memory/                 # manager / retriever / extractor
│   ├── research/               # search / collector / filter / summarizer
│   ├── reminders/              # service / notifier / scheduler
│   ├── mail/                   # EPIC 14: planner (outbox) / tokens (HMAC) / routes / settings
│   ├── database/               # connection / models / repository
│   │
│   └── core/
│       ├── config.py           # pydantic-settings (đọc .env)
│       ├── llm.py              # OpenAI client → local endpoint + retry + LLM_GATE + JSON helper
│       ├── queue.py            # hàng đợi tin nhắn + retry/dead-letter (T58–T59)
│       ├── ratelimit.py        # RateGate cho LLM/search (T60)
│       ├── alert.py            # ALERT_WEBHOOK_URL (T69)
│       └── mailer.py           # SMTP stdlib + template email nhắc nhở (EPIC 14)
│
├── prompts/                    # assistant / research / summarizer / memory-extractor (.md)
├── tests/                      # 255 tests (pytest)
├── scripts/e2e_live.py         # e2e live với LLM local thật (ngoài CI)
├── .github/workflows/ci.yml    # CI: test + docker-build
├── pytest.ini
├── .env.example
├── Dockerfile
├── docker-compose.yml
└── README.md
```

Ghi chú: namespace packages — dự án **không** dùng `__init__.py`.

## Cài đặt local (không Docker cho app)

**Yêu cầu:** Python 3.12, PostgreSQL 16 đang chạy.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# điền DATABASE_URL (trỏ localhost + password PG local); LLM_BASE_URL/LLM_MODEL nếu khác mặc định

uvicorn app.main:app --reload          # chat + API + scheduler + queue worker
curl localhost:8000/health
# mở http://localhost:8000 — trang chat
```

## Cài đặt Docker Compose (khuyến nghị)

```bash
cp .env.example .env
# TỐI THIỂU: LLM_BASE_URL/LLM_MODEL đúng máy (DATABASE_URL compose TỰ override)
docker compose up -d --build
docker compose ps                # app healthy / db healthy
curl localhost:8000/health
docker compose logs -f app
# mở http://localhost:8000 — trang chat
```

## LLM local (Ollama / LM Studio)

App gọi LLM qua OpenAI-compatible API — **server phải chạy trước khi chat**:

```bash
# Ollama (mặc định LLM_BASE_URL=http://localhost:11434/v1):
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen2.5:7b              # Q4_K_M — hoặc model khác, đổi LLM_MODEL trong .env

# LM Studio: bật server Local Server (port 1234) rồi trong .env:
# LLM_BASE_URL=http://localhost:1234/v1
# LLM_MODEL=<id model đã load>
```

Docker Compose tự trỏ `LLM_BASE_URL=http://host.docker.internal:11434/v1` (LLM chạy trên host).
Server chưa bật → `POST /chat` vẫn 202, worker retry 3 lần rồi vào dead-letter (xem `/health`).

Những gì compose lo:

- **`DATABASE_URL` được override** sang host `db` trong network (env var thắng `.env`) —
  dòng `localhost` trong `.env` chỉ dùng cho host-run.
- **Chỉ bind `127.0.0.1:8000`** trên host — web chat không auth, không expose ra LAN/public.
- **Healthchecks:** db `pg_isready` → app chỉ khởi động khi db healthy; app `/health` mỗi 30s
  (503 → container *unhealthy*; `restart: unless-stopped` chỉ restart khi process chết, không restart loop).
- **Log xoay vòng:** json-file 10MB × 3.
- **Postgres compose chỉ mở `127.0.0.1:5433`** trên host để tránh xung đột với PostgreSQL hệ thống đang dùng `5432`.
- **Queue in-process** (asyncio trong app) — không có service redis/celery.

## Cấu hình `.env`

| Biến | Bắt buộc | Mô tả |
|---|---|---|
| `ENV` | không | `development` / `production` |
| `DATABASE_URL` | **có** | App **fail-fast** nếu trống. Host-run: `postgresql+asyncpg://user:pass@localhost:5432/nexus_ai`. Compose tự override. |
| `POSTGRES_PASSWORD` | không | Chỉ cho compose (`${POSTGRES_PASSWORD:-postgres}`) — phải khớp `DATABASE_URL` nếu host-run |
| `LLM_BASE_URL` | không | Endpoint OpenAI-compatible. Mặc định `http://localhost:11434/v1` (Ollama); LM Studio: `http://localhost:1234/v1`. Compose tự override sang `host.docker.internal` |
| `LLM_MODEL` | không | Mặc định `qwen2.5:7b` (Ollama tag, Q4_K_M); LM Studio: id model đã load |
| `LLM_API_KEY` | không | Server local không kiểm tra — mặc định `local` (openai lib bắt buộc key) |
| `LLM_TIMEOUT_SECONDS` | không | Timeout 1 lượt gọi — mặc định `120` (inference local trên CPU chậm) |
| `ALERT_WEBHOOK_URL` | không | Nhận POST `{"text": "..."}` khi lỗi 500 / dead-letter. **Để trống = tắt** |
| `API_KEY` | không | Header `X-API-Key` cho `/api`. **Để trống = tắt REST API** (404) |
| `SMTP_HOST` | không | Email nhắc nhở (EPIC 14). **Để trống = tắt email**. Gmail: `smtp.gmail.com` + App Password |
| `SMTP_PORT` / `SMTP_USE_TLS` | không | Mặc định `587` + `true` (STARTTLS). Cổng 465 → `SMTP_USE_TLS=false` |
| `SMTP_USER` / `SMTP_PASSWORD` | không | Tài khoản gửi. Gmail cần [App Password](https://myaccount.google.com/apppasswords) (bật 2FA) |
| `SMTP_FROM` | không | Mặc định `Nexus AI <noreply@localhost>` |
| `APP_BASE_URL` | không | Link `Mở / Đã xong / Hủy / Tắt` trong email. **Để trống = ẩn nút** |
| `MAIL_TOKEN_SECRET` | không | HMAC ký link hành động. Để trống → tự sinh file `.mail_secret` (gitignore, chmod 600) |

> `.env` không bao giờ được commit (`.gitignore`); image Docker không COPY `.env`.

## Chat web local

Trang chat chạy cùng app — mở `http://localhost:8000` (hoặc `127.0.0.1:8000`):

| Method | Endpoint | Mô tả |
|---|---|---|
| GET | `/` | Trang chat (UI 1 file, tự load lịch sử khi mở) |
| POST | `/chat` | Gửi tin `{"text": "..."}` → **202** (đã vào queue). Rỗng → 400; queue đầy → 503 |
| GET | `/chat/stream` | **SSE** — nhận trả lời + lời nhắc chủ động (EventSource tự reconnect) |
| GET | `/chat/history` | Lịch sử hội thoại gần nhất (hiển thị khi mở lại trang) |

```bash
curl -s -X POST localhost:8000/chat -H 'Content-Type: application/json' \
  -d '{"text":"xin chào"}'                    # {"status":"queued"}
curl -sN localhost:8000/chat/stream            # xem SSE (Ctrl+C để thoát)
curl -s localhost:8000/chat/history
```

Luồng: `POST /chat` → queue (worker FIFO, retry ≤3, 429 → dead-letter) → `handle_message`
(tool-calling, memory, research, reminder) → reply publish lên **SSE hub** → mọi tab đang mở nhận được.
Lời nhắc đến hạn (scheduler 60s) cũng push qua cùng hub.

## Email nhắc nhở (EPIC 14)

Nhắc nhở gửi thêm qua email (bên cạnh SSE) — **tắt mềm khi để trống `SMTP_HOST`**:

| Method | Endpoint | Mô tả |
|---|---|---|
| GET | `/notifications/settings` | Đọc cài đặt: `email`, `enabled`, `lead_minutes`, `window`, `timezone`, `smtp_configured` |
| PUT | `/notifications/settings` | Ghi (partial — field nào gửi thì đổi). Giá trị sai → 400 + `detail` |
| GET | `/mail/act?token=...` | Link hành động trong email: `done` / `cancel` / `disable` — token HMAC 90 ngày |

Cài đặt ở **2 nơi**: section ⚙️ trên trang chat, hoặc chat với assistant
(`update_notification_settings` — chỉ truyền field cần đổi).

Cách hoạt động:

- **Đúng thời điểm:** planner sinh hàng đợi `email_outbox` khi tạo/sửa lời nhắc
  (`send_at = occurrence − lead_minutes`), scheduler quét mỗi 60s.
- **Chống gửi trùng:** `UNIQUE(reminder_id, occurrence, kind)` + trạng thái
  `pending → sending → sent` — row đã `sent` không bao giờ gửi lại (restart an toàn);
  `sending` kẹt (crash giữa chừng) tự hồi phục; lỗi thử tối đa **3 lần** rồi `failed` + alert.
- **Khung giờ:** giá trị `window` (VD `08:00-21:00`, rỗng = 24h) — đến hạn ngoài window
  → dời sang **đầu window kế tiếp** (chỉ trễ, không bao giờ sớm).
- **Giờ hiển thị theo múi giờ người dùng** (`timezone`, IANA).
- **Email lặp** (`daily`/`weekly`): sau khi gửi fire → tự sinh occurrence kế tiếp.
- **Link hành động:** token HMAC-SHA256 gắn `user_id + reminder_id` (đổi id = sai chữ ký → 400),
  secret lấy từ `MAIL_TOKEN_SECRET` → `API_KEY` → file `.mail_secret` tự sinh.

```bash
# Gmail: bật 2FA rồi tạo App Password, đặt vào .env:
#   SMTP_HOST=smtp.gmail.com  SMTP_PORT=587
#   SMTP_USER=you@gmail.com   SMTP_PASSWORD=<app-password>
#   SMTP_FROM=Nexus AI <you@gmail.com>
#   APP_BASE_URL=http://localhost:8000
curl -s localhost:8000/notifications/settings            # đọc cài đặt
curl -s -X PUT localhost:8000/notifications/settings \
  -H 'Content-Type: application/json' \
  -d '{"email":"you@gmail.com","enabled":true,"lead_minutes":15}'
```

## REST API (/api)

Quản trị nội bộ: **đọc** + **xóa memory/reminder**. Xác thực bằng header `X-API-Key`
(bắt buộc — memories/preferences là PII). `API_KEY` để trống trong `.env` = **tắt**
(mọi request `/api/*` trả 404, không quảng cáo sự tồn tại).

| Method | Endpoint | Mô tả |
|---|---|---|
| GET | `/api/users` | Danh sách user (mới nhất trước, tối đa 20) |
| GET | `/api/users/{id}` | Chi tiết user |
| GET | `/api/users/{id}/preferences` | Dict key-value |
| GET | `/api/users/{id}/memories` | Ký ức còn hiệu lực (loại đã hết hạn) |
| DELETE | `/api/users/{id}/memories/{memory_id}` | `{"deleted":true}` / 404 (scope theo user) |
| GET | `/api/users/{id}/reminders` | Lời nhắc chưa done, sắp đến hạn trước |
| DELETE | `/api/users/{id}/reminders/{reminder_id}` | `{"deleted":true}` / 404 (scope theo user) |
| GET | `/api/users/{id}/articles` | Bài nghiên cứu gần nhất của user |
| GET | `/api/users/{id}/messages` | Tin hội thoại gần nhất (tối đa 20; chưa có hội thoại → `[]`) |
| GET | `/api/stats` | Queue + số lỗi 500 |

```bash
# Bật: đặt API_KEY=... trong .env rồi restart app
curl -s localhost:8000/api/stats                          # 404 (API tắt) hoặc 401 (thiếu key)
curl -s -H 'X-API-Key: YOUR_KEY' localhost:8000/api/stats # 200
curl -s -H 'X-API-Key: YOUR_KEY' localhost:8000/api/users
curl -s -X DELETE -H 'X-API-Key: YOUR_KEY' \
  localhost:8000/api/users/1/memories/999                 # 404 nếu không thuộc user 1
```

Semantics: API tắt → **404**; key sai/thiếu khi đã bật → **401**; id không tồn tại
hoặc thuộc user khác → **404** (không rò rỉ sự tồn tại qua user khác).

## Tests & CI

```bash
pytest -q                 # đủ bộ — cần Postgres (DB test riêng nexus_ai_test, tự tạo)
pytest -q -m "not db"     # không cần Postgres
```

- `tests/conftest.py` ép `DATABASE_URL` → `nexus_ai_test` **trước** khi import app, swap engine
  sang NullPool; test DB gắn marker `db` + fixture `db_run(scenario)` (một event loop/test),
  tự skip khi Postgres khôngreachable.
- CI (`.github/workflows/ci.yml`): job `test` (Python 3.12 + postgres:16 service) +
  job `docker-build` (bắt regressions COPY).
- Không bao giờ `with TestClient(app)` trong test (vô tình chạy lifespan).
- **E2E live (ngoài CI):** `.venv/bin/python -m scripts.e2e_live` — cần LLM local chạy + model
  đã pull; server down → exit 1, pass → exit 0 (tự dọn dữ liệu `e2e-live`).

## Vận hành

- **`GET /health`** → `200 {"status":"ok","db":"ok","queue":{"pending":0,"dead_letters":0},"errors":0}`
  hoặc `503 {"status":"degraded",...}` khi DB không phản hồi.
- **Logs:** `docker compose logs -f app` (stdout, json-file đã xoay vòng). Request log dạng
  `POST /path -> status (ms)` — riêng `/health` bị loại để không spam.
- **Alert:** set `ALERT_WEBHOOK_URL` → nhận POST `{"text": "..."}` khi lỗi 500 / dead-letter;
  lỗi gửi alert chỉ ghi warning, không ảnh hưởng request.
- **Dead-letter:** log `DEAD-LETTER phase=...`; giữ tối đa 50 bản ghi gần nhất (in-memory).
- **Queue in-memory mất job đang chờ khi restart** — `POST /chat` đã trả 202 nên mất job
  đang chờ là mất vĩnh viễn (mở lại trang sẽ không thấy tin đó); queue đầy (1000) → trả 503.

## Bảo mật

- **Local-only:** compose chỉ bind `127.0.0.1:8000` — trang chat **không có auth**, chỉ truy cập
  từ chính máy này. Muốn truy cập từ máy khác: đổi `ports` thành `8000:8000` trong
  `docker-compose.yml` (hiểu rủi ro: ai cũng nói chuyện được với trợ lý) hoặc thêm reverse proxy.
- `.env` **không bao giờ commit** — kiểm tra: `git ls-files .env` phải rỗng.
- Đổi password Postgres mặc định.
- `database_url` trong code mặc định `""` (fail-fast) — mọi secret chỉ nằm trong `.env`.

### Đổi password PostgreSQL

**Host PG (postgres 18 — password hiện tại trong `.env`):**

```bash
sudo -u postgres psql -c "ALTER USER postgres PASSWORD '<mat-khau-manh-moi>';"
# sửa .env: DATABASE_URL=postgresql+asyncpg://postgres:<mat-khau-manh-moi>@localhost:5432/nexus_ai
```

Tests tự derive từ `DATABASE_URL` trong `.env` → tự động theo.

**Compose db (password `postgres` đã bake vào volume `pgdata`):** đổi `POSTGRES_PASSWORD`
trong `.env` **KHÔNG** xoay password của volume đã tồn tại — bắt buộc ALTER bên trong:

```bash
docker compose exec db psql -U postgres -c "ALTER USER postgres PASSWORD '<mat-khau-manh-moi>';"
# .env: POSTGRES_PASSWORD=<mat-khau-manh-moi>  (+ DATABASE_URL nếu host-run)
```

Không tự động hoá đổi password trong code — thao tác tay, có chủ đích.

## Giới hạn đã biết

- **LLM local phải chạy** (Ollama/LM Studio) trước khi chat — server down → retry 3 lần rồi
  dead-letter (không crash app). Qwen2.5-7B yếu hơn Gemini flash ở tool-calling/JSON — prompt
  đã siết (1 tool/lượt, CHỈ JSON) và có fallback parse bền (`loads_json`).
- **Lời nhắc chủ động chỉ hiện khi tab chat đang mở** (push qua SSE) — không có push ra
  trình duyệt khi tab đóng; muốn xem khi đóng tab: `/api/users/{id}/reminders`.
  **Email (EPIC 14) lấp lỗ hổng này** khi đã cấu hình SMTP + bật cài đặt.
- **Email cần SMTP thật** (`SMTP_HOST` trong `.env`) — unit test mock SMTP, chưa verify live
  với Gmail App Password. Ngoài khung giờ `window` → email bị dời (trễ, không bỏ).
  Web không auth → link trong email bảo vệ bằng token HMAC (90 ngày), không mở được link
  khi token sai/hết hạn.
- Queue in-process + **1 worker FIFO** (thứ tự hội thoại) + single uvicorn worker —
  không chạy multi-process/`--workers`.
- Không auth trang chat — mặc định chỉ bind localhost (xem mục Bảo mật).

---

![alt text](image.png)
