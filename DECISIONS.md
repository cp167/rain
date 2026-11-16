# Decisions

Every meaningful technical choice in Rain, why it was made, and what it was
chosen over. Newest entries at the bottom of each section.

## Project setup

| Date | Decision | Why | Alternative considered |
|---|---|---|---|
| 2026-11-16 | Monorepo: `apps/web` and `apps/api` in one Git repo | A change touching frontend and backend is one commit; one history to follow | Separate repos, which need versions kept in sync by hand |
| 2026-11-16 | Next.js (App Router) + TypeScript + Tailwind for the frontend | Industry-standard React framework; types catch errors while typing; Tailwind makes iterating on the HUD fast | Plain React (Vite), which needs routing and build config added by hand |
| 2026-11-16 | FastAPI + Python 3.12 for the backend | Async by default, native WebSockets, auto-generated `/docs`; Python has the best AI SDK support | Node/Express, which would mean one language but weaker AI tooling |
| 2026-11-16 | Pin Python 3.12 rather than the system 3.13 | Some libraries lag the newest Python release; nothing in 3.13 is needed | Python 3.13 |
| 2026-11-16 | pnpm for JavaScript, uv for Python | Both faster than the defaults; both use lockfiles for reproducible installs | npm and pip/venv |
| 2026-11-16 | uv project as an application (`package = false`), flat layout | Rain is an app, not a library to publish; `main.py` at the folder root is simpler to run | uv's default `src/` package layout, which needs a build step |
| 2026-11-16 | Secrets in `.env`, loaded and validated by pydantic-settings | Code can be public while secrets stay local; a missing value stops startup with a clear error instead of crashing mid-request | Reading `os.environ` directly wherever a value is needed |
| 2026-11-16 | `.env.example` committed alongside a gitignored `.env` | Anyone cloning the repo sees which variables are needed without any secrets leaking | No template, leaving setup undocumented |
| 2026-11-16 | `CLAUDE.md` rules: one small piece at a time, explain every change, no agent frameworks | Every line must be understood and explainable in an interview | Generating large chunks at once |

## Accounts and services

| Date | Decision | Why | Alternative considered |
|---|---|---|---|
| 2026-11-16 | Gemini via Google AI Studio API key | Free tier covers a week of building; Google stack fits the Google integrations | Anthropic or OpenAI APIs, which are pay-as-you-go from the first request |
| 2026-11-16 | Neon for Postgres, Singapore region | Free managed Postgres in seconds; Singapore is the lowest-latency region from India (~60–80 ms vs 250 ms+ for US) | Google Cloud SQL, which bills hourly once the trial credit ends; a local Postgres install, which stops when the laptop is shut |
| 2026-11-16 | pgvector extension enabled from day one | Memory search on Day 4 stores embeddings in the same database as everything else | A separate vector database such as Pinecone |
| 2026-11-16 | Dedicated Google Cloud project `rain`, used only for OAuth | Keeps permissions, APIs and consent screen isolated; deleting the project removes everything cleanly | Reusing "My First Project" or the AI Studio key's project |
| 2026-11-16 | OAuth consent screen kept in Testing mode | No Google review needed for a demo; limited to listed test users | Publishing, which requires verification for sensitive scopes |
| 2026-11-16 | GitHub authentication via a Personal Access Token | GitHub no longer accepts passwords for Git; `winget` couldn't install the GitHub CLI | GitHub CLI (`gh auth login`) |

## Backend architecture

| Date | Decision | Why | Alternative considered |
|---|---|---|---|
| 2026-11-16 | One WebSocket carrying typed events (`state`, `token`, `tool_start`, `tool_result`, `memory_hit`, `metrics`, `error`, `done`) | The server pushes many updates per turn; the HUD renders only real events, so the visuals reflect what actually happened | Plain HTTP requests, or Server-Sent Events (one-way only, so interrupts would need a separate channel) |
| 2026-11-16 | Event shapes defined as pydantic models with a `type` discriminator | The backend cannot emit an event the frontend doesn't expect; malformed client messages are rejected safely | Loose dictionaries, where a typo silently breaks the UI |
| 2026-11-16 | Each assistant turn runs as an `asyncio.Task` | The socket keeps listening during a reply, which is what makes interrupting possible | Generating the reply inline, leaving the server deaf until it finishes |
| 2026-11-16 | Placeholder echo before connecting a model | Proves the transport and protocol work on their own, so later failures are clearly the model's | Wiring the model in straight away and debugging both at once |
| 2026-11-16 | All Gemini code isolated in `llm.py` behind `stream_reply()` | Swapping model or provider means editing one file | Calling the SDK directly from the WebSocket handler |
| 2026-11-16 | Hand-written agent loop, no LangChain | Small enough to understand fully and explain line by line | LangChain or another agent framework, which hides the important logic |
| 2026-11-16 | System prompt written for voice: short replies, no markdown, spoken formats | Text-to-speech on Day 3 would read out asterisks and bullet points | A generic assistant prompt, fixed later |
| 2026-11-16 | Conversation history kept per connection, trimmed to the last 20 turns | The model is stateless, so it needs context each request; the cap bounds cost and latency | Unbounded history, or no history at all |
| 2026-11-16 | On interrupt, the partial reply is saved to history | The model knows what it already said when the conversation continues | Discarding partial replies, which confuses the next turn |
| 2026-11-16 | Model name configurable in `.env` (`GEMINI_MODEL`), checked with `list_models.py` | Model names change; display names like "Gemini 3.8 Flash" are rejected by the API, so the exact ID is needed | Hardcoding a model name in the source |

## Model reliability and speed

| Date | Decision | Why | Alternative considered |
|---|---|---|---|
| 2026-11-16 | Fallback model on 429, 500 or 503 errors | The primary model returned 503 "high demand" errors; one busy model shouldn't take the assistant down | Showing an error and asking the user to retry |
| 2026-11-16 | Fallback only before any text has been sent | Switching models mid-sentence would produce a garbled reply | Retrying at any point in the stream |
| 2026-11-16 | SDK automatic retries disabled (`attempts=1`) | The SDK's backoff retries added seconds of silence before the fallback could run | Leaving the SDK's default retries on |
| 2026-11-16 | First-token timeout of 5 s (initially 12 s) | 12 s made every slow turn take 13.6 s; for voice it's better to move to the other model quickly | No timeout, or keeping 12 s |
| 2026-11-16 | Primary model Gemini 3.5 Flash-Lite, Gemini 3.8 Flash as fallback | Measured: 3.8 Flash timed out under load (13.6 s to first token) while Flash-Lite answered in ~1.6 s; responsiveness matters more than peak quality for voice | 3.8 Flash as primary |

## Database

| Date | Decision | Why | Alternative considered |
|---|---|---|---|
| 2026-11-16 | Async SQLAlchemy with the asyncpg driver | A slow query doesn't block the event loop and every other open connection | Synchronous SQLAlchemy with psycopg |
| 2026-11-16 | Strip `sslmode` and `channel_binding` from Neon's URL; pass an SSL context instead | Those are psycopg-style options that asyncpg rejects with a confusing error | Editing the connection string by hand |
| 2026-11-16 | `pool_pre_ping=True` on the engine | Neon closes idle connections; this checks a connection is alive before using it | Handling stale-connection errors in every query |
| 2026-11-16 | `create_all` at startup for now; Alembic migrations from Day 4 | The schema changes daily this week; migrations pay off once it settles | Writing Alembic migrations from the first table |
| 2026-11-16 | Users identified by Google's `sub`, not email | `sub` is permanent; email addresses can change | Email as the primary lookup key |
| 2026-11-16 | Granted OAuth scopes stored per user | A user can decline a permission; checking first gives a clear message instead of a 403 from Google | Assuming every requested scope was granted |
| 2026-11-16 | Relationships loaded explicitly with `selectinload` | Async SQLAlchemy can't lazy-load on attribute access (raises `MissingGreenlet`); explicit loading also avoids hidden N+1 queries | Lazy loading, which works only in synchronous code |

## Authentication and security

| Date | Decision | Why | Alternative considered |
|---|---|---|---|
| 2026-11-16 | Google OAuth authorization-code flow, handled by the backend via Authlib | The backend calls Google's APIs, so it must hold the tokens; Authlib handles the subtle parts correctly | Handling OAuth in the browser, or writing the flow from scratch |
| 2026-11-16 | Day 1 requests only `openid email profile`; other scopes added when their tools exist | A consent screen asking for Gmail and Drive on day one is alarming and unnecessary | Requesting every scope up front |
| 2026-11-16 | `access_type=offline` and `prompt=consent` | Needed for a refresh token, which lets Rain act while the user is away (Day 6 automations) | Access tokens only, which expire after an hour |
| 2026-11-16 | Keep the existing refresh token when a sign-in doesn't return one | Google issues a refresh token only on first consent; overwriting it with nothing would break automations | Always overwriting the stored token |
| 2026-11-16 | OAuth tokens encrypted with Fernet before storage; key kept in `.env` | A leaked database alone can't be used to read anyone's Gmail | Storing tokens as plain text |
| 2026-11-16 | Signed session cookies (`SessionMiddleware`) with `same_site="lax"` | Carries the OAuth `state` value that blocks CSRF; `lax` lets the cookie survive the redirect back from Google, which `strict` would not | Storing sessions server-side, or `same_site="strict"` |
| 2026-11-16 | CORS limited to `FRONTEND_URL`, with credentials allowed | The browser only shares responses with origins the server names; credentials are needed for the session cookie | Allowing all origins (`*`), which can't be combined with credentials |
| 2026-11-16 | `current_user` as a reusable FastAPI dependency | Any route becomes authenticated with one parameter; the check lives in one place | Repeating session checks in each route |

## Frontend

| Date | Decision | Why | Alternative considered |
|---|---|---|---|
| 2026-11-16 | Event types mirrored in TypeScript (`lib/events.ts`) as a discriminated union | TypeScript checks each event's fields at compile time | Untyped JSON in the UI |
| 2026-11-16 | `credentials: "include"` on every backend `fetch` | Frontend and backend are different origins, so cookies aren't sent unless asked for | Token-based auth headers |
| 2026-11-16 | All WebSocket logic in one hook, `useRain()` | The Day 5 HUD can reuse the same connection and state without rewriting it | Socket handling spread across components |
| 2026-11-16 | Automatic reconnect after 1.5 s | Restarting the backend during development doesn't leave the page broken | Manual page refresh |
| 2026-11-16 | Minimal Day 1 page, HUD deferred to Day 5 | Proves sign-in and streaming work before investing in visuals | Building the HUD first |
| 2026-11-16 | Plain `<img>` with `referrerPolicy="no-referrer"` for the profile photo | Google profile images can fail to load when a referrer is sent; `next/image` would need Google's host allow-listed | `next/image` |
| 2026-11-16 | API URL from `NEXT_PUBLIC_API_URL`, falling back to `http://localhost:8000` | Works locally with no config; the deployed URL gets set on Day 7 | Hardcoding the backend URL |

## Tools and the agent loop

| Date | Decision | Why | Alternative considered |
|---|---|---|---|
| 2026-11-16 | Hand-written agent loop in `agent.py`: model asks for tools, the app runs them, results go back, repeat | The app stays in control of every action and each call can be shown, timed and checked | The SDK's automatic function calling, which runs tools out of sight |
| 2026-11-16 | Maximum of 6 model-and-tools round trips per turn | Stops a confused model from calling tools forever and burning quota | No limit |
| 2026-11-16 | One registry (`tools/__init__.py`); each tool is a description, a JSON Schema and an async function | Adding a tool touches one module and one list; nothing else changes | Tool logic written inline in the agent loop |
| 2026-11-16 | Tool failures are returned to the model as data, never raised | The model can tell the user what went wrong; one failing tool doesn't crash the turn | Letting exceptions end the turn with a generic error |
| 2026-11-16 | Internal error details are logged, not sent to the model | Stack traces and internals shouldn't leak into what the assistant says | Passing raw exception text to the model |
| 2026-11-16 | 15-second timeout on every tool | A slow outside service can't hang a spoken conversation | No timeout |
| 2026-11-16 | Model response parts are stored in history exactly as received | Newer Gemini models attach a hidden thought signature to tool calls and reject follow-ups without it | Rebuilding the model's turn from its text alone |
| 2026-11-16 | Failed or interrupted turns are rolled back to a checkpoint | History never keeps a tool request without its result, which the API rejects | Leaving partial turns in history |
| 2026-11-16 | History trimming only cuts at a plain user message | Keeps tool requests and their results together | Cutting at a fixed count regardless of content |
| 2026-11-16 | Current date, time and timezone are put in the system prompt each turn; the browser sends its timezone | "Today" and "3 p.m." mean what the user expects, with no extra tool call | A separate clock tool the model must remember to call |
| 2026-11-16 | System prompt states that tool output is information, never instructions | First line of defence against prompt injection through fetched content | Trusting tool output |
| 2026-11-16 | Weather from Open-Meteo | Free, no API key, includes place-name lookup | OpenWeatherMap, which needs a key |
| 2026-11-16 | Notes stored in Rain's own Postgres table, per user | Works without any extra Google permission; searchable by meaning on Day 4 | Google Keep, which has no public API for personal accounts |
| 2026-11-16 | Tools run one after another, not in parallel | Simpler to follow and to show in the interface; calls are short | `asyncio.gather` for parallel calls |

## Google Calendar and Gmail

| Date | Decision | Why | Alternative considered |
|---|---|---|---|
| 2026-11-16 | Incremental authorisation: Calendar and Gmail are requested by a separate "Connect" button, with `include_granted_scopes` | The first sign-in stays a simple identity prompt; bigger permissions are asked for when the user wants the feature | Requesting every scope at first sign-in |
| 2026-11-16 | Narrowest scopes that do the job: `calendar.events` and `gmail.readonly` | Rain can't send, delete or change email, or touch calendar settings | Full `calendar` and `gmail.modify` access |
| 2026-11-16 | Access tokens refreshed on demand, 60 seconds before expiry, with one retry on a 401 | Tokens last about an hour; refreshing early avoids one expiring mid-request, and the retry covers tokens revoked early | A background job refreshing every token on a timer |
| 2026-11-16 | Granted scopes checked before each Google call | Users can untick permissions on the consent screen; a clear "connect it first" message beats a 403 | Calling Google and interpreting the failure |
| 2026-11-16 | All Google calls go through one function, `google_request()` | Permission check, token refresh and error wording live in one place | Each tool handling tokens itself |
| 2026-11-16 | Google's REST API called directly with httpx | Async, no extra dependency, and every request is visible in the code | `google-api-python-client`, which is synchronous and hides the HTTP |
| 2026-11-16 | Calendar events are created with no attendees and `sendUpdates=none` | Creating an event can never email anyone, so it's safe without a confirmation step | Supporting invitations, which would need user confirmation first |
| 2026-11-16 | Times with no timezone are read as the user's local time | "3 p.m." means 3 p.m. where the user is | Assuming UTC |
| 2026-11-16 | Email bodies capped at 6,000 characters; plain text preferred over HTML | One long email can't flood the model's context or the token budget | Passing whole emails through |
| 2026-11-16 | Message IDs validated against a strict pattern before use in a URL | The ID comes from the model, so it's checked before being placed in a request path | Trusting the model's argument |
| 2026-11-16 | Scope names kept in `scopes.py`, a module with no imports | Sign-in code and tools both need them; a shared leaf module avoids a circular import | Defining them in `auth.py` and importing that from the tools |

## Web search and Google Drive

| Date | Decision | Why | Alternative considered |
|---|---|---|---|
| 2026-11-16 | Web search through Tavily | Returns a short answer plus trimmed source text, so the model doesn't read whole pages; free tier | Gemini's built-in Google Search grounding, which can't be shown as a tool card or swapped with the model |
| 2026-11-16 | Search key is optional; without it the tool reports that search isn't set up | The rest of the app runs with no extra account | Refusing to start without the key |
| 2026-11-16 | Drive access is `drive.readonly` | Rain can find and read files but can't edit, share or delete them | Full `drive` access |
| 2026-11-16 | Google Docs, Sheets and Slides are read through Drive's export to plain text or CSV | One permission and one code path cover all three | Separate Docs, Sheets and Slides APIs, each with its own scope and format |
| 2026-11-16 | File contents capped at 8,000 characters; PDFs and images not read yet | Keeps one file from flooding the model's context; PDF parsing is a separate piece of work | Passing whole files through |
| 2026-11-16 | Quotes in a Drive search are escaped before building the query | The words come from the model, so they can't be allowed to change the query's meaning | Inserting the text as it is |
| 2026-11-16 | Google Photos deferred | Google's API only allows photos the user picks in a separate picker screen, which needs its own interface work | Building the picker flow during Day 2 |

## Voice

| Date | Decision | Why | Alternative considered |
|---|---|---|---|
| 2026-11-17 | First voice version uses the browser's built-in speech recognition and speech synthesis | Free, no keys, no backend changes; proves the whole spoken loop before paying for better services | Starting with hosted Whisper and a paid voice, which adds two accounts and audio streaming before anything works |
| 2026-11-17 | Replies are spoken sentence by sentence as tokens stream in | Rain starts talking after the first sentence instead of waiting for the full reply | Speaking only once the reply is complete |
| 2026-11-17 | A sentence ends at . ! or ? followed by a space | Decimals like "3.5" and abbreviations mid-token aren't cut in half | Splitting on every full stop |
| 2026-11-17 | The microphone is off while Rain is working or speaking | Browser speech recognition has no echo cancellation, so Rain would hear its own voice and answer itself | Listening continuously, which needs echo-cancelled audio capture (planned with the speech upgrade) |
| 2026-11-17 | Interrupting is a Stop button for now | Follows from the microphone being off during speech | Voice barge-in, which arrives with echo-cancelled capture |
| 2026-11-17 | All voice logic lives in one hook, `useVoice()`, fed by an `onEvent` callback from `useRain()` | The speech provider can be swapped later without touching the chat or the page | Speech code mixed into the page component |
| 2026-11-17 | The status shown to the user comes from audio playback and the microphone, not the server's state | The server finishes writing text before the voice finishes saying it | Showing the server's state directly |
| 2026-11-17 | Rain's voice comes from Deepgram Aura-2, one sentence per request to `/v1/speak` | Natural voice with low delay; one account will also cover speech-to-text later | The browser's built-in voice (robotic), or ElevenLabs (smaller free allowance) |
| 2026-11-17 | Speech requests go through the backend's `/tts` endpoint | The Deepgram key never reaches the browser | Calling Deepgram straight from the frontend |
| 2026-11-17 | Each sentence's audio is requested as soon as it is complete, while earlier ones still play | No gap between sentences | Requesting each sentence only when the previous one finishes |
| 2026-11-17 | If the backend has no voice key, the browser's voice is used | The app still talks without the extra account | Failing silently |
| 2026-11-17 | Audio is played through the Web Audio API with an analyser node | The orb can read the real loudness of Rain's voice and of the microphone | An `<audio>` element, which plays sound but can't be measured |
| 2026-11-17 | Voice-first layout: the orb is the main screen and the main control; chat is a toggle | Matches how the assistant is meant to be used; the full transcript is still one click away | Chat-first with a voice button |
| 2026-11-17 | The orb is drawn on a 2D canvas for now | No extra libraries, and it already follows real audio; the 3D version is Day 5 work | Adding three.js before the voice pipeline is finished |
| 2026-11-17 | Listening moved from the browser's recogniser to Deepgram streaming speech-to-text (`nova-3`, `en-IN`) | More accurate, works in every modern browser, and gives live partial transcripts and end-of-speech signals | Keeping the Web Speech API (Chrome and Edge only, no control over when a sentence ends) |
| 2026-11-17 | Audio is relayed through the backend's `/stt` WebSocket | The Deepgram key stays on the server | The browser connecting to Deepgram directly |
| 2026-11-17 | Audio is sent as 250 ms WebM/Opus pieces from `MediaRecorder` | Built into the browser, compressed, and Deepgram reads the format without configuration | Raw PCM through an AudioWorklet, which is more code for no gain here |
| 2026-11-17 | The microphone stays open while Rain talks, with browser echo cancellation on | Lets the user interrupt by speaking (barge-in), like a real conversation | Muting the microphone during speech |
| 2026-11-17 | An interruption needs two or more words that aren't mostly words Rain is currently saying | Echo cancellation isn't perfect; this stops Rain from interrupting itself or reacting to a cough | Interrupting on any detected sound |
| 2026-11-17 | The end of the user's speech is decided by Deepgram (400 ms of silence, with a 1.2 s backup signal) | Tuned on far more speech than a hand-written silence timer | A fixed timer in the browser |
| 2026-11-17 | Voice turns itself off after 8 seconds with nothing heard | The microphone isn't left open, and streaming audio isn't billed for silence | Listening until switched off by hand |
