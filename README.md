# Twiggy Genie

Order food by asking, from Twiggy's own chat and voice app or from any MCP assistant such as Claude or Cursor. Diet, allergy and confirmation rules are enforced in code, so no model output can break them.

- **Live app:** https://twiggy-genie-two-nu.vercel.app
- **API and MCP endpoint:** https://twiggy-genie-b1ww.onrender.com and `https://twiggy-genie-b1ww.onrender.com/mcp`
- **Test login:** `demo@example.com` / `twiggy-demo-2026`, or press **Try it now** (no account needed)

| Part | Stack |
|---|---|
| Commerce API, MCP server, agent | Python 3.11, FastAPI, SQLAlchemy, official MCP SDK |
| Database | Postgres (Neon). SQLite for local work and tests |
| Model | `gpt-oss-120b` on Nebius, with `DeepSeek-V4.1-Flash` as fallback, then a rule-based planner |
| Voice | Deepgram, proxied by the API. Falls back to the browser's speech engine |
| Web app | React, TypeScript, Vite, Motion |

How it fits together, and why: [ARCHITECTURE.md](ARCHITECTURE.md).

## Get a test token and connect over MCP

```bash
curl -X POST https://twiggy-genie-b1ww.onrender.com/api/eval/token -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
# {"token":"tw_eval_..."}   a fresh user with this profile
```

Use it as `Authorization: Bearer <token>` on `/mcp` (Streamable HTTP). A signed-in user can create a token on the **Connect** screen, which also shows ready-made settings for Cursor, Claude Desktop and Claude Code.

```bash
claude mcp add --transport http twiggy https://twiggy-genie-b1ww.onrender.com/mcp --header "Authorization: Bearer <token>"
npx @modelcontextprotocol/inspector     # choose Streamable HTTP, paste the URL and the header
```

| Tool | What it does |
|---|---|
| `search_restaurants` | Filters by dish, cuisine, veg, diet, price, rating, spice and delivery time. Returns only dishes that are safe for the user, and counts what it hid |
| `get_menu` | Full menu. Unsafe dishes are marked `allowed: false` with the reason |
| `add_to_cart`, `view_cart` | One restaurant per cart. Every add is checked again |
| `preview_order` | Returns a `confirmation_id`: 10 minutes, single use, void if the cart or address changes |
| `place_order` | Needs that id. Above ₹2,000 it refuses once and returns a second id, so the user is asked twice |
| `track_order`, `cancel_order` | Cancelling works until the kitchen starts |
| `update_cart_item`, `get_order_history` | Extra tools, for edits and "my usual" |

## Run it locally

```bash
cd backend
python -m venv .venv && .venv/Scripts/activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env                                # delete the DATABASE_URL line to use SQLite
uvicorn app.main:app --reload                       # http://localhost:8000/docs

cd ../frontend
npm install && cp .env.example .env.local && npm run dev   # http://localhost:5173
```

The 120 restaurants and 3,000 dishes are loaded on first start. Without API keys everything still runs: Genie uses its rule-based planner, and voice uses the browser.

## Evals

```bash
python evals/run_evals.py --api http://localhost:8000 --out evals/results   # 40 intents + 7 conversations
python evals/mcp_check.py --api http://localhost:8000                       # 15 traps through a real MCP client
pytest                                                                      # unit and HTTP tests
```

The runner acts as a user over HTTP. It judges the cart, the preview and the orders in the database, not how the reply sounds. After each request a scripted user picks an offered alternative if needed, then says yes, so every case covers the full path to a placed order.

| Metric | Result |
|---|---|
| Task success, sample intents | 40/40 |
| Task success, multi-turn conversations | 7/7 |
| Constraint violations | 0 |
| Tool calls per task (average) | 4.1 |
| Turn latency, all turns (median / p95) | 78 ms / 3198 ms |
| Turn latency, turns using the model (median) | 1680 ms |
| Time to first visible activity (median) | 30 ms |
| Model cost per task (average) | $0.00092 |
| Turns answered by: model / code rules / fallback planner | 54 / 63 / 0 |
| Model | deepseek-ai/DeepSeek-V4.1-Flash-1017-fast, openai/gpt-oss-120b |

Two full runs before the last fix (run 7 below) also passed all 40 intents with no violations.

The first reply to every request is in [backend/evals/results.md](backend/evals/results.md).

**How to read these numbers**
- The agent was improved against these same cases, so expect lower success on requests it has never seen. The safety checks do not depend on the model.
- "Code rules" are turns that need no model: yes, no, picking a shown dish, vague requests. They pull the overall median down, so model turns are listed separately.
- Some requests are impossible in the dataset. No vegetarian, nut-free dish costs ₹150 or less in Hyderabad, and there is no biryani in Pune, Delhi or Bengaluru. There, the correct result is an honest "no", or alternatives the user chooses from.
- Measured on a laptop in India with a local database.

**What failed on the way, and what changed**

| Run | Result | Cause | Change |
|---|---|---|---|
| 1 | 20/40 | The provider sometimes sends the last piece of a tool call with the wrong index, so arguments lost their ending | A fragment without a name now always continues the latest call |
| 2 | 38/40, 1 violation | With nothing under ₹150, Genie showed dearer dishes | A price the user states is never relaxed |
| 3 | 38/40 | The model took peanuts for tree nuts and refused a safe dish | "The first one" is resolved in code |
| 4 | 40/40, conversations 3/6 | **"do kar do" (make it two) was read as "yes, do it" and placed the order** | "do" counts as a yes only right after a verb |
| 5 | 40/40, conversations 5/6 | "How spicy is that?" made the model add a dish | Pure questions get read-only tools |
| 6 | 40/40, conversations 5/6 | A swap needed two calls, and the model forgot one | A swap is a single atomic operation that keeps the quantity |
| 7 | Found by hand, not by the evals | Genie added a dish, then "add it" or "add the first one" made the model add it again | Code treats these as the dish already in the cart. Added as the seventh conversation |

## Feature status

| Requirement | Status |
|---|---|
| M1 Auth and profile | Done. scrypt passwords, hashed and revocable tokens, isolation tests |
| M2 Commerce API | Done. All filters, delivery time from distance, lifecycle simulator, closed-restaurant rule |
| M3 MCP server | Done. Typed inputs and outputs, bearer auth. Tested with the official MCP Python client and MCP Inspector |
| M4 Genie agent | Done. Multi-turn edits, one clarifying question, preview and yes before every order |
| M5 Guardrails in code | Done. See [guardrails.py](backend/app/guardrails.py) |
| M6 Evals | Done. All 40 intents plus 7 conversations |
| G1 Streaming and tool trace | Done |
| G2 Preference memory | Done. "My usual" from past orders |
| G3 Live tracking in chat | Done, over SSE |
| Bonus: voice | Done. Hands-free, and you can interrupt. Typed replies are read aloud too, with a mute button |
| Bonus: Hinglish and Hindi | Done, in text and voice |
| Bonus: group orders | Done. Shared link; each friend has their own diet, and allergies are pooled |
| Bonus: time and weather suggestions | Done |

**Known limits**
- Payment is out of scope: an order is final after the yes.
- `is_open` decides whether a restaurant takes orders. `open_hours` is only shown, because the brief defines closed as `is_open: false`.
- Totals are dish prices only. The dataset has no fees or taxes.
- Allergies the dataset does not track, such as sesame, are saved and shown as "cannot be checked".

## Deploy

1. **Database:** create a Neon project, ideally in **Singapore**, next to the API.
2. **API on Render:** New → Blueprint → this repo ([render.yaml](render.yaml)). Set `DATABASE_URL`, `NEBIUS_API_KEY`, `DEEPGRAM_API_KEY` and `CORS_ORIGINS` (the Vercel URL).
3. **Web on Vercel:** import the repo, set the root directory to `frontend` and `VITE_API_URL` to the Render URL.
4. Point an uptime monitor at `/health` every 5 minutes, because Render's free plan sleeps when idle. That route makes no database call, so Neon can still scale to zero.

## AI usage log

| Tool | Used for |
|---|---|
| Codex | A first prototype, which was discarded |
| Claude Code (Claude Opus 5.6) | Wrote most of the code, tests and docs in this repo, ran the tests and evals, and fixed what they found |
| `gpt-oss-120b`, DeepSeek | Genie's own model at runtime |

Decisions where AI output was checked or limited:
- The model was chosen by timing real tool calls. The one configured first got "make it two" wrong.
- The model has no access to `place_order`. Totals and confirmations are written by code.
- The evals found an order placed without consent ("do kar do"), which no code review had caught.
