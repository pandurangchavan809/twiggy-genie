# Architecture

One FastAPI process serves the commerce API, the MCP server, the Genie agent and the order simulator. Every path goes through the same functions in `commerce.py`, so each rule exists once.

```mermaid
flowchart LR
  Web[Web app<br/>chat, voice, cart] -->|REST, SSE, WebSocket| API
  Ext[Claude, Cursor,<br/>MCP Inspector] -->|Streamable HTTP + bearer| MCP
  subgraph Render
    API[routes/] --> Genie[agent/genie.py]
    Genie -->|same tools, in process| MCP[mcp_server.py<br/>10 typed tools]
    API --> Commerce
    MCP --> Commerce[commerce.py]
    Commerce --> Guard[guardrails.py]
    Commerce --> Catalog[catalog.py<br/>menu in memory]
    Sim[simulator.py] --> Hub[events.py]
    Commerce --> Hub
    Hub -->|live cart and order events| API
  end
  Genie --> LLM[Nebius LLM]
  API --> DG[Deepgram speech]
  Commerce --> DB[(Postgres)]
  Sim --> DB
```

## One turn of Genie

```mermaid
flowchart TD
  U[User message] --> L[Read limits in code:<br/>allergies, diet, price, time]
  L --> R{Router, in code}
  R -->|yes, right after a preview| P[place_order]
  R -->|too vague, or an edit with an empty cart| Q[Ask one question]
  R -->|picks a shown dish| A[add_to_cart]
  R -->|anything else| M[Model loop, at most 6 steps<br/>no place_order in its tool list]
  M --> C{Cart changed?}
  A --> C
  C -->|yes| V[preview_order, then<br/>code writes the total and asks]
  C -->|no| T[Model's answer, plus dish cards]
```

**Ask or act.** Code asks when there is nothing to act on: only filler words ("something nice"), or an edit with an empty cart ("make it two"). It never asks twice in a row. Otherwise the model acts on one concrete signal. If it only lists dishes for a specific request, it is told once to add the best match. A pure question gets read-only tools, so it cannot change the cart.

**Yes means yes.** `is_yes` accepts a message only if every word is agreement, and only straight after a preview. "Yes but make it two" is an edit. A yes to some other question never places an order.

## Why the confirmation id lives in code

A prompt is a request; a database row is a fact. `preview_order` stores a row with the user, a hash of the exact cart, prices and address, and an expiry. `place_order` checks all of them and consumes the row in one atomic `UPDATE ... WHERE used_at IS NULL`. This holds for a model that hallucinates, a seller's injected text, an outside MCP client, or a double click. Above ₹2,000 the first id is consumed and a second one is issued, which needs its own yes.

What it cannot prove: an outside assistant could call preview and place without asking its user. The server can only require both steps and say so in the tool descriptions. In Genie the gap is closed, because only code can place an order.

## Guardrails

| Risk | Defence |
|---|---|
| Allergen or diet | Checked in search, on every cart change, and again on preview and place |
| Limits stated only in chat | Parsed by code. They can only tighten the profile, and only the user can remove them, with a click |
| Price stated in chat | Caps the search and is passed to `add_to_cart` as `max_total` |
| Injected seller text | Descriptions are never sent to any client or model. A new one is built from typed fields. Pattern matching only decides whether to show a "blocked" badge |
| Wrong totals in replies | Any sentence with money in it is written by code from the cart |
| Model claims something untrue | A claim such as "I've added it" with no successful tool call is rejected and retried |

## Data model

```mermaid
erDiagram
  users ||--o{ auth_sessions : "hashed tokens"
  users ||--o{ cart_items : owns
  users ||--o{ confirmations : previewed
  users ||--o{ orders : placed
  users ||--o{ conversations : has
  users ||--o{ group_orders : hosts
  group_orders ||--o{ group_members : "guest users"
  restaurants ||--o{ dishes : serves
  dishes ||--o{ cart_items : in
  restaurants ||--o{ orders : receives
```

- Every query for a cart, order, confirmation or conversation filters by user id. Another user's order returns 404, not 403, so ids reveal nothing.
- Orders keep a snapshot of items and prices, so later menu changes cannot rewrite history.
- Friends in a group order are guest users. Their token works only on that group.

## Trade-offs

| Decision | Why | Cost |
|---|---|---|
| Menu held in memory | Search takes a few milliseconds and no database trip | Menu edits need a restart |
| Genie calls the MCP tools in process | Same schemas and checks as outside clients, without an HTTP hop | Not a separate MCP client over the network |
| Simulator sleeps until the next due time, stored in the database | Survives restarts, and an idle app sends no queries, so Neon can sleep | One process only |
| Events, rate limits and token cache in memory | Nothing else to run | A second instance would need Redis |
| Opaque tokens, not JWT | Can be revoked at once | One lookup per token, cached for two minutes |
| Token in local storage | The web app and API are on different domains | Exposed if the page had an XSS hole. React escapes output, and no HTML is injected |
| One restaurant per cart | One kitchen, one rider, one delivery time | Two restaurants need two orders |
| Audio goes through our server | The speech key stays private | One extra network hop |

Delivery time = preparation + distance × 1.3 (roads are not straight) at 30 km/h.

## If this grew

Redis for events and limits, OAuth for MCP clients, real maps for travel time, a held-out eval set written by someone else, and alerts on fallback rate and refused confirmations.
