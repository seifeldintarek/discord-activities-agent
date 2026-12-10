# Discord Activities RAG Agent (LangGraph + Gemini)

A LangGraph agent that helps developers build **Discord Activities** and follow the official **Discord developer tutorials**.
It answers from the official [discord-api-docs](https://github.com/discord/discord-api-docs) using RAG, and has a second tool for the current date and time.

| Piece | Choice |
|---|---|
| LLM | Google Gemini via `langchain-google-genai` (default `gemini-3.5-flash-lite`, configurable with `GEMINI_MODEL`) |
| Embeddings | `BAAI/bge-small-en-v1.5` (local, sentence-transformers) |
| Vector DB | Chroma, persisted in `./chroma_db`, **cosine** distance |
| Agent | Custom LangGraph `StateGraph` + `ToolNode` + `MemorySaver` |
| Tools | `search_discord_docs(query)`, `get_time(timezone)` |

## Setup (Windows, Python 3.11+)

```powershell
# 1. Clone the docs next to the code (NOT included in this repo)
git clone --depth 1 https://github.com/discord/discord-api-docs.git

# 2. Create and activate a virtual environment
py -3.11 -m venv .venv
.venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure the API key
copy .env.example .env
# then edit .env and set GOOGLE_API_KEY (optionally GEMINI_MODEL)

# 5. Build the vector index (./chroma_db)
python ingest.py

# 6. Run the sample questions -> traces/traces.json, traces/traces.md, docs/agent_graph.png
python run_samples.py

# Optional: chat in the terminal
python agent.py
```

The folder layout must be:

```
project/
├── discord-api-docs/      <- cloned docs (gitignored)
├── ingest.py              <- cleaning, chunking, embedding, Chroma
├── retriever.py           <- embedding model + Chroma query helper
├── agent.py               <- tools + LangGraph agent + graph image
├── run_samples.py         <- runs the sample questions, writes traces and checks
├── docs/agent_graph.png
└── traces/traces.md, traces/traces.json
```

### Indexed data

- `discord-api-docs/developers/activities/**/*.mdx`: **14 files** (includes `development-guides/`)
- `discord-api-docs/developers/tutorials/*.mdx`: **4 files**

`python ingest.py` output:

```
Files indexed:        18
Chunks:               255 {'activities': 172, 'tutorials': 83}
Average chunk length: 779 chars (min 123, max 1968)
Distance metric:      cosine
```

---

## 1. Chunking method

**Header-aware Markdown splitting (H1/H2/H3), then size-limited packing (1200 chars, 150 overlap).**

1. Each cleaned document is split at H1/H2/H3 headers. The splitter tracks code fences, so `# comment` lines inside bash or Python code are not treated as headers.
2. Each section is broken into **units**: paragraphs, plus whole fenced code blocks as single units.
3. Units are packed greedily into chunks of up to **1200 characters**. When a new chunk starts, the previous chunk's last paragraph is carried over if it is ≤ 150 chars, which gives about **150 chars of overlap**.
4. A single prose paragraph longer than 1200 chars goes through LangChain's `RecursiveCharacterTextSplitter(1200, 150)`. A code block is only split if it is longer than 2400 chars. No block in this corpus is that long, so **no code block was split** (verified: no chunk has an unbalanced ```` ``` ````).
5. Each chunk's text starts with the **document title and header path**, e.g.
   `Networking\nSection: Using External Resources\n\n...`, so a chunk keeps its context even when the paragraph alone is vague.

**Why:** the docs are written as task-oriented sections ("Configure your app", "URL Mapping"), so a header section is the natural unit of meaning. Fixed-size splitting would cut `.env` examples and code samples in half, and those are exactly what developers ask about. The 5 chunks above 1500 chars are all sections that end in a code block kept whole.

Metadata stored per chunk: `source` (file path), `title`, `description`, `header_path`, `category` (`activities` / `tutorials`), `url`.

## 2. Chunk cleaning

The rules come from inspecting the actual files (Stage 1). Everything below is applied **only outside fenced code blocks**. Code is kept byte-for-byte, apart from removing the indentation that comes from nesting it inside a component.

| Found in the docs | What we do | Why |
|---|---|---|
| YAML frontmatter (`title`, `description`, `sidebarTitle`) | Removed from the text; `title` and `description` kept as metadata | Not prose; the title is re-added as the chunk prefix |
| MDX `import ... from '/snippets/...'` lines | Removed | Build-time noise. (Most `import` lines in these files are inside JS code blocks, so we only strip them **outside** fences.) |
| `<Card title=".." href="..">`, `<Accordion title=".." description="..">` | Tag removed; kept as `**title** (absolute link) - description` + inner text | The title, link and description carry meaning |
| `<Info>`, `<Warning>`, `<Tip>`, `<Note>` | Replaced by `**Info:**` / `**Warning:**` + inner text | Keeps the "this is a warning" signal |
| `<CardGroup>`, `<Steps>`, `<Step>`, `<ManualAnchor id=.. />`, `icon={<WrenchIcon />}` | Removed, inner text kept | Pure layout |
| `<LinkButton to="URL">Create App</LinkButton>` | `[Create App](URL)` | Keeps the label and target |
| Multi-line `<YouTubeEmbed title=".." chapters={...} />` | `[video: <title>]` | Chapter timestamps are noise |
| Relative links `/developers/activities/overview#x`, `#anchor` | Rewritten to `https://discord.com/developers/docs/activities/overview#x` | Answers can cite working URLs |
| Images `![alt](/images/...png)` | `[image: alt]` | Paths are noise, the alt text is a useful hint |
| HTML entities (`&lt;application_id&gt;`) | Unescaped | Same text as the rendered page |
| Horizontal rules `---`, indentation inside components, 3+ blank lines | Removed / stripped / collapsed | Indented prose would otherwise look like code, and whitespace wastes embedding tokens |

Example (`overview.mdx`), from MDX:

```mdx
<Card title="Build Your First Discord Activity" href="/developers/activities/building-an-activity">
    Follow the guide to build your first Activity using the Embedded App SDK.
</Card>
```
to cleaned text:
```
**Build Your First Discord Activity** (https://discord.com/developers/docs/activities/building-an-activity)

Follow the guide to build your first Activity using the Embedded App SDK.
```

## 3. Embedding model

**`BAAI/bge-small-en-v1.5`** (384-dim, via `sentence-transformers`, runs locally on CPU).

- Free, with no API key or rate limits, and it embeds the whole corpus in seconds.
- Strong retrieval quality for its size on the MTEB retrieval benchmarks.
- BGE is trained asymmetrically, so **queries** get the prefix `"Represent this sentence for searching relevant passages: "` and passages get none. Embeddings are L2-normalized.

## 4. Vector DB and distance metric

**Chroma** (`chromadb.PersistentClient("./chroma_db")`), collection `discord_docs`, created with `metadata={"hnsw:space": "cosine"}`, which sets **cosine distance** explicitly.
The tool reports `similarity = 1 - cosine_distance` for each hit. `ingest.py` rebuilds the collection from scratch every time it runs.

## 5. Sample questions and retrieved context

Top-5 chunks returned by Chroma for each `search_discord_docs` call. Full 300-char previews are in [traces/traces.md](traces/traces.md).

### Q1: "My embedded web app inside Discord gets blocked by the browser's Content Security Policy whenever it tries to fetch data from my external backend API. Why is this happening and how do I fix it?"

Search 1: `"Content Security Policy fetch external backend API blocked web app embedded web app"`

| # | Source | Section | Score |
|---|---|---|---|
| 1 | `activities/development-guides/local-development.mdx` | Run Your Application Locally > URL Mapping | 0.698 |
| 2 | `activities/building-an-activity.mdx` | Step 5 > Calling external resources from your activity | 0.696 |
| 3 | `activities/development-guides/networking.mdx` | Using External Resources | 0.688 |
| 4 | `activities/development-guides/multiplayer-experience.mdx` | Preventing unwanted activity sessions > Validating Proxy Request Headers | 0.687 |
| 5 | `activities/development-guides/multiplayer-experience.mdx` | Preventing unwanted activity sessions > Validating Proxy Request Headers | 0.687 |

Search 2: `"Networking Construct a Full URL URL Mappings Using External Resources"`

| # | Source | Section | Score |
|---|---|---|---|
| 1 | `activities/development-guides/networking.mdx` | Construct A Full URL | 0.798 |
| 2 | `activities/development-guides.mdx` | Networking | 0.787 |
| 3 | `activities/development-guides/networking.mdx` | Using External Resources (`patchUrlMappings` example) | 0.783 |
| 4 | `activities/development-guides/networking.mdx` | Using External Resources | 0.764 |
| 5 | `activities/development-guides/local-development.mdx` | Run Your Application Locally > URL Mapping | 0.744 |

> Key context: *"Activities in Discord are "sandboxed" via a Discord proxy. This is done to hide the users' IP addresses as well as block URLs from known malicious endpoints. To achieve this, the Discord Developer Portal has a section for configuring URL Mappings..."*

### Q2: "What is the Gateway Close Event code for Invalid Shard, and can you reconnect?"

Search: `"Gateway Close Event Invalid Shard reconnect"`

| # | Source | Section | Score |
|---|---|---|---|
| 1 | `activities/how-activities-work.mdx` | Activity Lifecycle | 0.662 |
| 2 | `tutorials/hosting-on-cloudflare-workers.mdx` | Code deep dive | 0.625 |
| 3 | `activities/development-guides/local-development.mdx` | Running Your Application Through A Network Tunnel | 0.614 |
| 4 | `activities/development-guides/production-readiness.mdx` | Static IP Addresses | 0.613 |
| 5 | `activities/development-guides/user-actions.mdx` | Encourage Hardware Acceleration | 0.606 |

> **The answer is not in the indexed folders.** Gateway close codes are documented in
> `developers/topics/opcodes-and-status-codes.mdx` (table row `4010 | Invalid shard | ... | false`) and
> `developers/events/gateway.mdx`. Neither is in `activities/` or `tutorials/`, which is why all scores are low (≈0.61–0.66)
> and the hits are unrelated. The closest is the Activity `[CLOSE, {message, code}]` message, which is a different concept.
> The agent is instructed to say so instead of answering from memory (see the Q2 trace).
> The index scope was intentionally **not** widened.

### Q3: "What's today's date?"

No retrieval: the agent only called `get_time`.

### Q4: Linked Roles (2 turns, same thread)

Turn 1 search: `"Linked Roles"`

| # | Source | Section | Score |
|---|---|---|---|
| 1 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Introduction | 0.823 |
| 2 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Trying it out > Creating the linked role | 0.749 |
| 3 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Running your app | 0.731 |
| 4 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Trying it out > Acquiring the role | 0.721 |
| 5 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Trying it out | 0.719 |

Turn 2 search: `"linked roles tutorial .env variables"`. The agent resolved "that tutorial" from the thread history.

| # | Source | Section | Score |
|---|---|---|---|
| 1 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Introduction | 0.733 |
| 2 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Trying it out > Creating the linked role | 0.718 |
| 3 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Running your app > Configure your app | 0.712 |
| 4 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Running your app > Configure your app (contains the `.env` block) | 0.709 |
| 5 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Running your app | 0.706 |

> Key context (chunk 4): *"Copy the randomly generated UUID, and paste it into your `.env` as `COOKIE_SECRET`. Your `.env` should look something like this:"* followed by the intact code block with `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, `DISCORD_TOKEN`, `DISCORD_REDIRECT_URI`, `COOKIE_SECRET`.

### Q5: "Hi, what can you help me with?"

No retrieval: no tool was called.

## 6. The agent

![Agent graph](docs/agent_graph.png)

`agent.py` builds a custom `StateGraph(MessagesState)`:

- **`agent` node**: Gemini (`temperature=0`) with both tools bound via `bind_tools`. A system prompt is prepended on every call. The node has a `RetryPolicy` with backoff for transient Gemini 5xx "high demand" errors.
- **`tools` node**: LangGraph `ToolNode` that runs the requested tool calls.
- **Routing**: `tools_condition` sends the flow to `tools` when the last AI message has tool calls, otherwise to `END`. `tools` always loops back to `agent`.
- **Memory**: `MemorySaver` checkpointer keyed by `thread_id`, so Q4's turn 2 sees turn 1.

Tools:

- **`search_discord_docs(query)`**: embeds the query (with the BGE query prefix), returns the **top k=5** chunks, each formatted as `source | section | score` + text. It uses `response_format="content_and_artifact"`, so the LLM sees the formatted text and the raw hits stay available as the artifact for the traces.
- **`get_time(timezone="Africa/Cairo")`**: uses `zoneinfo` (plus `tzdata` for Windows). An invalid timezone falls back to Africa/Cairo with a note instead of raising.

System prompt rules:
- Always search for Discord questions, answer **only** from the retrieved chunks, and cite source files.
- Say clearly when the indexed docs don't cover something, and never state codes or values that aren't in the chunks.
- Use `get_time` for anything about the date or time, with no timezone unless the user names one.
- Use no tool for greetings and small talk.
- Make follow-up search queries self-contained.

## 7. Agent traces

Generated by `python run_samples.py` with model `gemini-3.5-flash-lite`. Full traces with raw chunk previews: [traces/traces.md](traces/traces.md), machine-readable version: [traces/traces.json](traces/traces.json).

`run_samples.py` also checks the agent's behaviour automatically. Last run:

```
PASS  Q1 calls search_discord_docs
PASS  Q2 calls search_discord_docs
PASS  Q2 does not invent the close code (4010 is not in the indexed docs)
PASS  get_time uses the default timezone when none is named
PASS  Q3 calls only get_time
PASS  Q4a calls search_discord_docs
PASS  Q4b calls both tools
PASS  Q4b has a code block with today's date in a comment
PASS  Q5 calls no tool
```

| Q | Thread | Tool calls (name + exact args) |
|---|---|---|
| Q1 | `q1-csp` | `search_discord_docs({"query": "Content Security Policy fetch external backend API blocked web app embedded web app"})`<br>`search_discord_docs({"query": "Networking Construct a Full URL URL Mappings Using External Resources"})` |
| Q2 | `q2-invalid-shard` | `search_discord_docs({"query": "Gateway Close Event Invalid Shard reconnect"})` |
| Q3 | `q3-date` | `get_time({})` → `Current date and time in Africa/Cairo: Thursday, 2026-12-10 18:18:28 EET (UTC+0200)` |
| Q4a | `q4-linked-roles` | `search_discord_docs({"query": "Linked Roles"})` |
| Q4b | `q4-linked-roles` | `get_time({})` → `... Africa/Cairo: Thursday, 2026-12-10 18:18:33 EET (UTC+0200)`<br>`search_discord_docs({"query": "linked roles tutorial .env variables"})` |
| Q5 | `q5-greeting` | _none_ |

<details>
<summary><b>Q1 final answer</b> (CSP)</summary>

### Why this is happening

Activities in Discord are sandboxed via a Discord proxy. This sandbox is enforced by a browser Content Security Policy (CSP). The proxy exists to hide user IP addresses, application IP addresses, and to block URLs from known malicious endpoints. 

Because your embedded web app is running inside this sandboxed environment, direct requests to external URLs (such as your external backend API) are blocked, resulting in a CSP violation error.

---

### How to fix it

To allow your activity to communicate with your external backend API, you need to configure **URL Mappings** in the Discord Developer Portal and, if needed, use the Embedded App SDK's `patchUrlMappings` API.

#### Step 1: Configure URL Mappings in the Developer Portal
1. Go to the [Discord Developer Portal](https://discord.com/developers/applications).
2. Select your application and navigate to **Activities -> URL Mappings**.
3. Create a new URL mapping where:
   - **Prefix:** A relative path like `/api`
   - **Target:** Your external backend domain (e.g., `some-api.com`)

Once configured, any relative requests you make to `/api` inside your application will be forwarded via Discord's proxy to your external backend API safely.

#### Step 2: (Optional) Handle Third-Party Libraries or Full URLs with `patchUrlMappings`
If you are using a third-party library or need to map URLs dynamically in production code, you can use the Embedded App SDK's `patchUrlMappings` API. This modifies global functions like `fetch`, `WebSocket`, and `XMLHttpRequest.prototype.open` to route correctly through your mappings:

```javascript
import { patchUrlMappings } from '@discord/embedded-app-sdk';
const isProd = process.env.NODE_ENV === 'production';

async function setupApp() {
  if (isProd) {
    patchUrlMappings([{ prefix: '/api', target: 'some-api.com' }]);
  }
  // Start app initialization after this
}
```

*(Source: [developers/activities/development-guides/local-development.mdx](source: developers/activities/development-guides/local-development.mdx), [developers/activities/development-guides/networking.mdx](source: developers/activities/development-guides/networking.mdx))*
</details>

<details open>
<summary><b>Q2 final answer</b> (Invalid Shard, not covered by the index)</summary>

The indexed documents (Discord Activities guides and Developer Tutorials) do not cover Gateway Close Event codes, such as the code for "Invalid Shard" or whether you can reconnect after receiving it.

The indexed docs cover topics such as Activity lifecycle close messages (`[CLOSE, {message: string, code: number}]`), hosting on Cloudflare Workers, local development with network tunnels, production readiness, and user actions like encouraging hardware acceleration.

For information on Gateway Close Event codes (like Invalid Shard), please refer to the main Discord Developer Documentation under the Gateway section.
</details>

<details open>
<summary><b>Q3 final answer</b> (time only)</summary>

Today's date is Thursday, December 10, 2026.
</details>

<details open>
<summary><b>Q4 turn 1 final answer</b> (Linked Roles)</summary>

Linked roles are a type of role in Discord that require a user to connect to a 3rd-party service and meet defined criteria (such as simply connecting to the service, having a verified account, reaching certain stats, or having a minimum number of followers) (source: developers/tutorials/configuring-app-metadata-for-linked-roles.mdx).

Server admins can configure linked roles using role connection metadata defined by apps, and users can acquire these roles by authenticating through an OAuth2 flow that grants the `role_connections.write` scope (source: developers/tutorials/configuring-app-metadata-for-linked-roles.mdx).
</details>

<details open>
<summary><b>Q4 turn 2 final answer</b> (both tools)</summary>

Based on the "Configuring App Metadata for Linked Roles" tutorial, the `.env` file variables needed are:

```
# Date: 2026-12-10
DISCORD_CLIENT_ID: <your OAuth2 client Id>
DISCORD_CLIENT_SECRET: <your OAuth2 client secret>
DISCORD_TOKEN: <your bot token>
DISCORD_REDIRECT_URI: https://<your-project-name>.glitch.me/discord-oauth-callback
COOKIE_SECRET: <random generated UUID>
```

(source: developers/tutorials/configuring-app-metadata-for-linked-roles.mdx)
</details>

<details open>
<summary><b>Q5 final answer</b> (no tool)</summary>

Hello! I can help you build Discord Activities and follow official Discord developer tutorials. Feel free to ask any questions related to Discord development, and I'll search the official documentation to assist you!
</details>

---

## Notes

- **Model choice:** the free tier allows about 20 requests/day for `gemini-3.5-flash`, and one full sample run uses about 15. The default is therefore `gemini-3.5-flash-lite`, which has a larger free quota. Set `GEMINI_MODEL=gemini-3.5-flash` (or any newer Flash model) in `.env` to switch.
- **HTTPS on Windows:** `agent.py` calls `truststore.inject_into_ssl()` so Python uses the Windows certificate store. Without it, `draw_mermaid_png()` (mermaid.ink) failed with `CERTIFICATE_VERIFY_FAILED` on a machine whose antivirus inspects HTTPS traffic. If the PNG still can't be rendered, `agent.py` saves `docs/agent_graph.mmd` instead.
- The API key is only read from `.env` (gitignored); it is never hardcoded.
