TODO LIST - AI Assistant (FastAPI + web local + local LLM + email)

Priority: High / Medium / Low

EPIC 01 - Project Initialization

Deliverable: FastAPI backend starts up reliably.

[x] T01 [High] Initialize Project - create the project directory structure
[x] T02 [High] Setup Environment - create virtual environment, install dependencies
[x] T03 [High] Configure Environment - set up .env and .env.example
[x] T04 [High] Setup FastAPI - initialize the app and entry point
[x] T05 [Medium] Setup Docker - create Dockerfile and docker-compose
[x] T06 [Medium] Setup Logging - configure logging and exception handling
EPIC 02 - Database & User Management

Deliverable: Database can store and retrieve user information.

[x] T07 [High] Database Connection - connect to PostgreSQL (SQLAlchemy async)
[x] T08 [High] User Model - design the users table
[x] T09 [High] Preference Model - design the user_preferences table
[x] T10 [High] Conversation Model - design conversations and messages tables
[x] T11 [High] Memory Model - design the memories table
[x] T12 [High] Reminder Model - design the reminders table
[x] T13 [High] Subscription Model - design the subscriptions table
[x] T14 [High] Article Model - design the articles table
[x] T15 [Medium] Database Migration - configure Alembic (bỏ Alembic — dùng create_all + ALTER idempotent)
[x] T16 [High] User Repository - CRUD for users and preferences
EPIC 03 - Telegram Integration

⚠️ ĐÃ THAY BẰNG WEB LOCAL (EPIC 12) — xem cuối file.

Deliverable: Users can send messages and receive replies via Telegram.

[x] T17 [High] Create Telegram Bot - create the bot and get the token
[x] T18 [High] Webhook Integration - receive messages via webhook
[x] T19 [High] Message Normalization - convert messages into a common format
[x] T20 [High] User Identification - identify Telegram users
[x] T21 [High] Message Handler - process incoming messages
[x] T22 [High] Response Handler - send replies back to Telegram
[x] T23 [Medium] Error Handling - handle send/receive errors
EPIC 04 - AI Conversation

⚠️ LLM backend chuyển từ Gemini → local LLM (EPIC 13) — interface giữ nguyên.

Deliverable: AI understands requests, maintains conversations, and calls tools.

[x] T24 [High] LLM Client - build the LLM API connection module
[x] T25 [High] System Prompt - design the assistant prompt
[x] T26 [High] Intent Classification - classify user intent (qua LLM tool-calling, không classifier riêng)
[x] T27 [High] Conversation Handler - orchestrate the conversation flow
[x] T28 [High] Context Builder - build context for each LLM call
[x] T29 [High] Tool Calling - allow the AI to call tools
[x] T30 [High] Conversation History - store conversation history
EPIC 05 - Memory Management

Deliverable: AI remembers preferences and reuses them in later sessions.

[x] T31 [High] Short-term Memory - manage temporary conversation state
[x] T32 [High] Memory Extraction - extract important information from conversations
[x] T33 [High] Memory Validation - validate information before saving
[x] T34 [High] Memory Update - add, edit, and update memories
[x] T35 [High] Memory Retrieval - retrieve relevant memories
[x] T36 [Medium] Memory Cleanup - handle expired and duplicate memories
[x] T37 [Medium] Context Generation - generate Markdown context from stored data
EPIC 06 - Research Agent

⚠️ Query-gen + summarizer dùng Gemini → chuyển local LLM (EPIC 13).

Deliverable: Users can ask the AI to search, filter, and synthesize information.

[x] T38 [High] Search Integration - integrate an Internet search tool
[x] T39 [Medium] RSS Integration - collect information from RSS feeds
[x] T40 [High] Search Query Generator - generate queries based on user preferences
[x] T41 [High] Content Extractor - extract article content
[x] T42 [High] Duplicate Detection - detect duplicate articles
[x] T43 [High] Relevance Filter - filter content by user preferences
[x] T44 [High] Content Summarizer - summarize content with an LLM
[x] T45 [High] Source Verification - check source and publication date
[x] T46 [High] Article Storage - store articles in PostgreSQL
[x] T47 [High] Research Result Formatter - format research results
EPIC 07 - Reminder System

⚠️ Kênh gửi thêm email (EPIC 14) — SSE hiện tại giữ nguyên.

Deliverable: Users receive notifications at the scheduled time.

[x] T48 [High] Reminder CRUD - create, view, edit, delete reminders
[x] T49 [High] Natural Language Parsing - understand reminder times from messages
[x] T50 [High] Scheduler - background job that periodically checks reminders
[x] T51 [High] Notifier - send notifications to the user's channel
[x] T52 [Medium] Recurring Reminders - support daily and weekly repeats
[x] T53 [Medium] Timezone Handling - handle user timezones
EPIC 08 - Additional Channels (Zalo & Messenger)

⚠️ ĐÃ THAY BẰNG WEB LOCAL (EPIC 12) — xem cuối file.

Deliverable: The same processing flow works across all 3 channels.

[x] T54 [High] Channel Base Interface - standardize a common interface for all channels
[x] T55 [High] Zalo Integration - Zalo OA webhook, send/receive messages
[x] T56 [Medium] Messenger Integration - Facebook Messenger webhook, send/receive messages
[x] T57 [Medium] Channel Adapter Test - test each channel with the standard message format
EPIC 09 - Background Queue & Scheduling

Deliverable: System stays stable under many concurrent messages.

[x] T58 [High] Task Queue - set up an async message processing queue
[x] T59 [Medium] Retry & Dead Letter - automatic retries and failed job handling
[x] T60 [Medium] Rate Limiting - limit the frequency of LLM and external API calls
EPIC 10 - Testing

Deliverable: Green test suite; code changes do not break existing features.

[x] T61 [High] Unit Tests - per-module tests (repository, handler, memory, ...)
[x] T62 [High] API Tests - test FastAPI endpoints with TestClient
[x] T63 [Medium] Channel Mock Test - mock Telegram/Zalo/Messenger for integration tests
[x] T64 [Medium] CI Setup - run tests automatically (GitHub Actions)
EPIC 11 - Deployment & Operations

Deliverable: Project installs on another machine and runs reliably.

[x] T65 [High] Compose Full Stack - Docker Compose with app + PostgreSQL + queue
[x] T66 [High] Secrets Management - manage secrets safely (never commit .env)
[x] T67 [Medium] Health Check - system status endpoint
[x] T68 [Medium] Production README - installation, configuration, and run guide
[x] T69 [Low] Monitoring & Alerts - centralized logging and error alerts
Suggested Sprint Order
Sprint	Epics	Outcome
1	01 + 02	Backend runs, DB stores users
2	03 + 04	Chat with the AI via Telegram
3	05	AI has long-term memory
4	06	Research Agent
5	07 + 09	Reminders + background queue
6	08	Add Zalo and Messenger
7	10 + 11	Testing, CI, deployment
8	12	Web local chat (thay 03 + 08)
9	13	Local LLM (thay Gemini)
10	14	Nhắc nhở qua email

EPIC 12 - Web Local Chat (thay thế EPIC 03 + 08)

Deliverable: Giao tiếp hoàn toàn qua trang chat local (localhost) — không webhook, không kênh thứ 3.

[x] T70 [High] Web Chat Page - trang chat GET / (app/static/index.html, UI 1 file, không build)
[x] T71 [High] Chat Endpoint - POST /chat nhận tin → queue (202 / 400 rỗng / 503 queue đầy)
[x] T72 [High] SSE Stream - GET /chat/stream push reply + lời nhắc (hub in-process, heartbeat 25s)
[x] T73 [Medium] Chat History - GET /chat/history đọc messages từ DB khi mở trang
[x] T74 [High] Remove Old Channels - xóa telegram/zalo/messenger + scripts/telegram_poll + webhook secrets
[x] T75 [Medium] Remove Caddy Proxy - xóa Caddyfile + service proxy; app chỉ bind 127.0.0.1:8000
[x] T76 [High] Update Tests - xóa test webhook 3 kênh, thêm tests/test_web_chat.py (173 tests xanh)
[x] T77 [Medium] Update Docs - README/AGENT/TASK phản ánh giao tiếp web local

EPIC 13 - Local LLM (Qwen2.5-7B-Instruct Q4_K_M)

Deliverable: Thay Gemini API bằng LLM local qua OpenAI-compatible endpoint — interface với app giữ nguyên.

[x] T78 [High] LLM Config - LLM_BASE_URL / LLM_MODEL / LLM_API_KEY / LLM_TIMEOUT_SECONDS trong .env
[x] T79 [High] OpenAI Client - viết lại app/core/llm.py (AsyncOpenAI + retry + JSON helper + LLMResponse)
[x] T80 [High] Tool Schema - app/conversation/tools.py: 5 tool → OpenAI function-calling format
[x] T81 [High] Message Format - context_builder + handler theo OpenAI chat messages (tool_calls/tool)
[x] T82 [Medium] Robust JSON Parsing - strip code-fence cho extractor/summarizer/research
[x] T83 [Medium] Prompts cho Qwen2.5 - sửa 4 prompts (tool-call rõ hơn, CHỈ JSON)
[x] T84 [High] Error Handling - timeout/connection-refused retry; queue.py check status_code 429
[x] T85 [High] Tests & Docs - cập nhật test_llm/test_conversation/test_ratelimit + e2e_live + README/AGENT (190 tests xanh)

EPIC 14 - Email Nhắc Nhở

Deliverable: Gửi lời nhắc qua email theo cài đặt người dùng — đúng thời điểm, chống gửi trùng, retry có giới hạn, kèm link hành động.

[ ] T86 [High] Email Config - SMTP_HOST/PORT/USER/PASSWORD/FROM/USE_TLS + APP_BASE_URL + MAIL_TOKEN_SECRET trong .env
[ ] T87 [High] Outbox Model - bảng email_outbox (kind lead/fire, occurrence, send_at, status, attempts, UNIQUE chống trùng)
[ ] T88 [High] Mailer - app/core/mailer.py: smtplib qua to_thread + template HTML/text (giờ theo tz user, nút hành động)
[ ] T89 [High] Action Links - HMAC token + GET /mail/act (done / cancel / disable email)
[ ] T90 [High] Outbox Planner - sinh row khi CRUD reminder, replan khi đổi cài đặt, clamp theo khung giờ
[ ] T91 [High] Scheduler Email - quét due; pending→sending→sent/failed (max 3 lần thử); repeat sinh occurrence kế tiếp
[ ] T92 [Medium] Settings API - GET/PUT /notifications/settings (web router, validation email/window/lead)
[ ] T93 [Medium] Chat Tool - tool update_notification_settings + prompts/assistant.md
[ ] T94 [Medium] Web UI - section "Cài đặt thông báo" trong app/static/index.html
[ ] T95 [High] Tests - test_mailer/test_outbox/test_mail_routes + cập nhật scheduler/reminders (~215+ tests)
[ ] T96 [Medium] Docs - README/AGENT/.env.example (SMTP, Gmail App Password, giới hạn)