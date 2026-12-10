# Discord Activities RAG Agent (LangGraph + Gemini)

A LangGraph agent that helps developers build **Discord Activities** and follow the official **Discord developer tutorials**.
It answers from the official [discord-api-docs](https://github.com/discord/discord-api-docs) using RAG, and has a second tool for the current date and time.
Bonuses: a Streamlit chat UI and a live Discord status tool.

**All the code is in one notebook, [`agent.ipynb`](agent.ipynb), committed with its outputs**, so every result below can be seen without running anything.

| Piece | Choice |
|---|---|
| LLM | Google Gemini via `langchain-google-genai` (default `gemini-3.5-flash-lite`, configurable with `GEMINI_MODEL`) |
| Embeddings | `BAAI/bge-small-en-v1.5` (local, sentence-transformers) |
| Vector DB | Chroma, persisted in `./chroma_db`, **cosine** distance |
| Agent | Custom LangGraph `StateGraph` + `ToolNode` + `MemorySaver` |
| Tools | `search_discord_docs(query)`, `get_time(timezone)`, bonus `check_discord_status()` |
| UI (bonus) | Streamlit chat app (`streamlit run app.py`) |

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

```

Then **open `agent.ipynb` in VS Code, select the `.venv` kernel (top right: "Select Kernel" → Python Environments → `.venv`), and click Run All.**
It builds `./chroma_db`, saves `docs/agent_graph.png`, runs every sample question, writes `traces/traces.json` and `traces/traces.md`, and shows the 11 checks.
A full run makes about 15 Gemini calls.

Optional:

```powershell
# run the notebook headlessly instead (needs: pip install nbconvert)
jupyter nbconvert --to notebook --execute --inplace agent.ipynb

# bonus 2: chat UI (after the notebook has built ./chroma_db)
streamlit run app.py
```

The folder layout must be:

```
project/
├── discord-api-docs/      <- cloned docs (gitignored)
├── agent.ipynb            <- the whole project, sections 1-9 (committed with outputs)
├── app.py                 <- Streamlit chat UI (bonus 2); runs the notebook's `app`-tagged cells
├── docs/agent_graph.png
└── traces/traces.md, traces.json, invalid_shard_before.*, invalid_shard_after.*
```

### Indexed data

- `discord-api-docs/developers/activities/**/*.mdx`: **14 files** (includes `development-guides/`)
- `discord-api-docs/developers/tutorials/*.mdx`: **4 files**
- `discord-api-docs/developers/topics/opcodes-and-status-codes.mdx`: **1 extra file, beyond the assignment's scope**, added for the Invalid Shard question (see [Scope extension for Q2](#scope-extension-for-q2-before-vs-after))

Output of notebook section 4, *Chunking*, and section 5, *Embeddings + Chroma*:

```
Files indexed:        19
Chunks:               286 {'activities': 172, 'tutorials': 83, 'topics': 31}
Average chunk length: 795 chars (min 123, max 1968)
Distance metric:      cosine
```

---

## 1. Chunking method

**Header-aware Markdown splitting (H1/H2/H3), then size-limited packing (1200 chars, 150 overlap).**

1. Each cleaned document is split at H1/H2/H3 headers. The splitter tracks code fences, so `# comment` lines inside bash or Python code are not treated as headers.
2. Each section is broken into **units**: paragraphs, plus whole fenced code blocks as single units.
3. Units are packed greedily into chunks of up to **1200 characters**. When a new chunk starts, the previous chunk's last paragraph is carried over if it is ≤ 150 chars, which gives about **150 chars of overlap**.
4. A single prose paragraph longer than 1200 chars goes through LangChain's `RecursiveCharacterTextSplitter(1200, 150)`. A code block is only split if it is longer than 2400 chars. No block in this corpus is that long, so **no code block was split** (verified: no chunk has an unbalanced ```` ``` ````).
   A Markdown table longer than 1200 chars is split **by rows**, and every piece repeats the table's header row and nearest `####`–`######` heading. This matters for the status-code tables in `opcodes-and-status-codes.mdx`, where a row like `| 4010 | Invalid shard | ... | false |` is meaningless without the `Reconnect` column name.
5. Each chunk's text starts with the **document title and header path**, e.g.
   `Networking\nSection: Using External Resources\n\n...`, so a chunk keeps its context even when the paragraph alone is vague.

**Why:** the docs are written as task-oriented sections ("Configure your app", "URL Mapping"), so a header section is the natural unit of meaning. Fixed-size splitting would cut `.env` examples and code samples in half, and those are exactly what developers ask about. The 5 chunks above 1500 chars are all sections that end in a code block kept whole.

Metadata stored per chunk: `source` (file path), `title`, `description`, `header_path`, `category` (`activities` / `tutorials` / `topics`), `url`.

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
| Space padding in table rows (`\| 4010 \| Invalid shard         \|`) and long `\|------\|` separators | Collapsed to single spaces / `---` | Padding wastes the 1200-char budget: collapsing it cut the opcodes file from 38 to 31 chunks |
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
The tool reports `similarity = 1 - cosine_distance` for each hit. Notebook section 5 reuses an existing `./chroma_db`. Set `REBUILD = True` in section 1 to rebuild it from scratch, for example after changing cleaning, chunking or `EXTRA_FILES`.

## 5. Sample questions and retrieved context

Top-5 chunks returned by Chroma for every `search_discord_docs` call in the final run (scores are cosine similarity). The full 300-char preview of each chunk is in [traces/traces.md](traces/traces.md).

### Q1: "My embedded web app inside Discord gets blocked by the browser's Content Security Policy whenever it tries to fetch data from my external backend API. Why is this happening and how do I fix it?"

Search 1: `"Content Security Policy CSP fetch external backend API embedded web app"`

| # | Source | Section | Score |
|---|---|---|---|
| 1 | `activities/building-an-activity.mdx` | Step 5: Authorizing & authenticating users > Calling external resources from your activity | 0.719 |
| 2 | `activities/development-guides/local-development.mdx` | Run Your Application Locally > URL Mapping | 0.716 |
| 3 | `activities/development-guides/networking.mdx` | Using External Resources | 0.698 |
| 4 | `activities/development-guides/multiplayer-experience.mdx` | Preventing unwanted activity sessions > Validating Proxy Request Headers | 0.667 |
| 5 | `activities/development-guides/multiplayer-experience.mdx` | Preventing unwanted activity sessions > Validating Proxy Request Headers | 0.666 |

Search 2: `"Construct a Full URL networking URL mappings"`

| # | Source | Section | Score |
|---|---|---|---|
| 1 | `activities/development-guides/networking.mdx` | Construct A Full URL | 0.802 |
| 2 | `activities/development-guides.mdx` | Networking | 0.748 |
| 3 | `activities/development-guides/local-development.mdx` | Run Your Application Locally > URL Mapping | 0.725 |
| 4 | `activities/development-guides/local-development.mdx` | Run Your Application Locally > URL Mapping | 0.724 |
| 5 | `activities/building-an-activity.mdx` | Step 4: Running your app in Discord > Set up your Activity URL Mapping | 0.700 |

> Key context (`networking.mdx`, Using External Resources): *"Activities in Discord are "sandboxed" via a Discord proxy. This is done to hide the users' IP addresses as well as block URLs from known malicious endpoints. To achieve this, the Discord Developer Portal has a section for configuring URL Mappings..."*

### Q2: "What is the Gateway Close Event code for Invalid Shard, and can you reconnect?"

Search: `"Gateway Close Event code Invalid Shard reconnect"`

| # | Source | Section | Score |
|---|---|---|---|
| 1 | `topics/opcodes-and-status-codes.mdx` | Gateway | 0.824 |
| 2 | `topics/opcodes-and-status-codes.mdx` | Gateway | 0.744 |
| 3 | `topics/opcodes-and-status-codes.mdx` | Gateway | 0.741 |
| 4 | `topics/opcodes-and-status-codes.mdx` | Gateway | 0.727 |
| 5 | `topics/opcodes-and-status-codes.mdx` | Gateway | 0.702 |

> The answer lives in `developers/topics/opcodes-and-status-codes.mdx`, which is **outside** the assignment's
> Activities/Tutorials scope. That single file was added to the index for this question; see
> [Scope extension for Q2: before vs after](#scope-extension-for-q2-before-vs-after) for both traces.

### Q3: "What's today's date?"

No retrieval: the agent only called `get_time`.

### Q4: Linked Roles (2 turns, same thread `q4-linked-roles`)

Turn 1: "What are Linked Roles in Discord?"

Search: `"Linked Roles"`

| # | Source | Section | Score |
|---|---|---|---|
| 1 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Introduction | 0.823 |
| 2 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Trying it out > Creating the linked role | 0.749 |
| 3 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Running your app | 0.731 |
| 4 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Trying it out > Acquiring the role | 0.721 |
| 5 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Trying it out | 0.719 |

Turn 2: "Give me the .env variables needed for that tutorial, with a comment header containing today's date.". The agent resolved "that tutorial" from the thread history.

Search 1: `"Configuring App Metadata for Linked Roles env variables"`

| # | Source | Section | Score |
|---|---|---|---|
| 1 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Introduction | 0.828 |
| 2 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Running your app | 0.814 |
| 3 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Running your app > Remix the project | 0.810 |
| 4 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Registering your metadata schema | 0.810 |
| 5 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Trying it out > Creating the linked role | 0.809 |

Search 2: `".env DISCORD_CLIENT_ID DISCORD_CLIENT_SECRET linked-roles-sample"`

| # | Source | Section | Score |
|---|---|---|---|
| 1 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Running your app > Configure your app | 0.820 |
| 2 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Running your app > Configure your app | 0.807 |
| 3 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Introduction | 0.773 |
| 4 | `tutorials/configuring-app-metadata-for-linked-roles.mdx` | Running your app > Configure your app | 0.769 |
| 5 | `activities/building-an-activity.mdx` | Step 2: Creating an app > Fetch Your OAuth2 Credentials | 0.756 |

> Key context (Configure your app): *"Copy the randomly generated UUID, and paste it into your `.env` as `COOKIE_SECRET`. Your `.env` should look something like this:"* followed by the intact code block with `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, `DISCORD_TOKEN`, `DISCORD_REDIRECT_URI`, `COOKIE_SECRET`. Keeping code blocks whole during chunking is what makes this answer possible.

### Q5: "Hi, what can you help me with?"

No retrieval: no tool was called.

## 6. The agent

![Agent graph](docs/agent_graph.png)

Notebook section 7, *The LangGraph agent*, builds a custom `StateGraph(MessagesState)`:

- **`agent` node**: Gemini with the tools bound via `bind_tools`. No temperature is set, because Gemini 3.x models use fixed sampling defaults and ignore it. A system prompt is prepended on every call. The node has a `RetryPolicy` with backoff for transient Gemini 5xx "high demand" errors.
- **`tools` node**: LangGraph `ToolNode` that runs the requested tool calls.
- **Routing**: `tools_condition` sends the flow to `tools` when the last AI message has tool calls, otherwise to `END`. `tools` always loops back to `agent`.
- **Memory**: `MemorySaver` checkpointer keyed by `thread_id`, so Q4's turn 2 sees turn 1.

Tools:

- **`search_discord_docs(query)`**: embeds the query (with the BGE query prefix), returns the **top k=5** chunks, each formatted as `source | section | score` + text. It uses `response_format="content_and_artifact"`, so the LLM sees the formatted text and the raw hits stay available as the artifact for the traces.
- **`get_time(timezone="Africa/Cairo")`**: uses `zoneinfo` (plus `tzdata` for Windows). An invalid timezone falls back to Africa/Cairo with a note instead of raising.
- **`check_discord_status()`** (bonus 3): see [Bonuses](#bonuses).

System prompt rules:
- Always search for Discord questions, answer **only** from the retrieved chunks, and cite source files.
- Say clearly when the indexed docs don't cover something, and never state codes or values that aren't in the chunks.
- Use `get_time` for anything about the date or time, with no timezone unless the user names one.
- Use no tool for greetings and small talk.
- Make follow-up search queries self-contained.
- Use `check_discord_status` only for "is Discord down right now?" questions.

## 7. Agent traces

Generated by notebook section 8, *Sample runs* (`run_question(None, "traces")`), with model `gemini-3.5-flash-lite`. Every question runs in its own `thread_id`, except the two Linked Roles turns, which share one.
Full traces with the raw chunk previews: [traces/traces.md](traces/traces.md). Machine-readable version: [traces/traces.json](traces/traces.json).

Notebook section 9, *Checks*, verifies the agent's behaviour automatically. Last run:

```
PASS  Q1 calls search_discord_docs
PASS  Q2 calls search_discord_docs
PASS  Q2 states 4010 only if the codes reference was retrieved
PASS  get_time uses the default timezone when none is named
PASS  Q3 calls only get_time
PASS  Q4a calls search_discord_docs
PASS  Q4b calls both tools
PASS  Q4b has a code block with today's date in a comment
PASS  Q5 calls no tool
PASS  Q6 calls only check_discord_status
PASS  No core question calls check_discord_status
```

| Q | Type | Thread | Tool calls (name + exact arguments) |
|---|---|---|---|
| Q1 | Docs only | `q1-csp` | `search_discord_docs({"query": "Content Security Policy CSP fetch external backend API embedded web app"})`<br>`search_discord_docs({"query": "Construct a Full URL networking URL mappings"})` |
| Q2 | Docs only | `q2-invalid-shard` | `search_discord_docs({"query": "Gateway Close Event code Invalid Shard reconnect"})` |
| Q3 | Time only | `q3-date` | `get_time({})` → `Current date and time in Africa/Cairo: Thursday, 2026-12-10 19:04:59 EET (UTC+0200)` |
| Q4a | Both tools (turn 1) | `q4-linked-roles` | `search_discord_docs({"query": "Linked Roles"})` |
| Q4b | Both tools (turn 2) | `q4-linked-roles` | `get_time({})` → `Current date and time in Africa/Cairo: Thursday, 2026-12-10 19:06:06 EET (UTC+0200)`<br>`search_discord_docs({"query": "Configuring App Metadata for Linked Roles env variables"})`<br>`search_discord_docs({"query": ".env DISCORD_CLIENT_ID DISCORD_CLIENT_SECRET linked-roles-sample"})` |
| Q5 | No tool | `q5-greeting` | _none_ |
| Q6 | Bonus: live status tool | `q6-status` | `check_discord_status({})` → `Overall status: All Systems Operational (indicator: none)` |

<details>
<summary><b>Q1 final answer (CSP)</b></summary>

Activities in Discord are sandboxed via a Discord proxy to hide user and application IP addresses and to block malicious endpoints (source: developers/activities/development-guides/networking.mdx, developers/activities/development-guides/local-development.mdx). Because of this sandbox, your web app is restricted by a Content Security Policy (CSP), and direct requests to external URLs will fail (source: developers/activities/development-guides/local-development.mdx, developers/activities/development-guides/networking.mdx).

### How to Fix It

To allow your embedded app to communicate with your external backend API, you need to configure **URL Mappings** in the Discord Developer Portal:

1. Go to your application's settings in the [Discord Developer Portal](https://discord.com/developers/applications) and navigate to the **URL Mappings** section under **Activities** (source: developers/activities/development-guides/local-development.mdx).
2. Configure a mapping by setting a **Prefix** (such as `/api`) and a **Target** (the external domain of your backend API, **omitting the protocol** like `https://`) (source: developers/activities/development-guides/local-development.mdx). 
   * *Example:* If you want to reach `https://some-api.com`, set the `PREFIX` to `/api` and the `TARGET` to `some-api.com` (source: developers/activities/development-guides/local-development.mdx).
3. Inside your application, make your network requests to the relative prefix path (e.g., `/api/v1/data`) rather than the absolute external URL. The request will then be forwarded securely through Discord's proxy to your backend API (source: developers/activities/development-guides/local-development.mdx).

*(Note: If a third-party NPM module or library is trying to fetch a hardcoded non-sandboxed URL and causing a `blocked:csp` error, you can fork the library, use a post-install patch utility like `patch-package`, or use the Embedded App SDK's `patchUrlMappings` API) (source: developers/activities/development-guides/networking.mdx).*

</details>

<details open>
<summary><b>Q2 final answer (Invalid Shard: not covered by the index)</b></summary>

The Gateway Close Event code for **Invalid shard** is **4010**. 

According to the documentation, you **cannot** reconnect (the Reconnect value is `false`) because you sent an invalid shard when identifying.

(source: developers/topics/opcodes-and-status-codes.mdx)

</details>

<details open>
<summary><b>Q3 final answer (time only)</b></summary>

Today's date is Thursday, December 10, 2026.

</details>

<details open>
<summary><b>Q4 turn 1 final answer (Linked Roles)</b></summary>

Linked roles are a type of role in Discord that require a user to connect to 3rd-party services and meet specific defined criteria (such as simply connecting to the service, having a verified account, having certain stats, or having a minimum number of followers) (source: developers/tutorials/configuring-app-metadata-for-linked-roles.mdx). 

To make this work:
* Apps can define their own role connection metadata, allowing server admins to configure linked roles in servers where the app is installed (source: developers/tutorials/configuring-app-metadata-for-linked-roles.mdx).
* Apps must set up an OAuth2 flow (including the `role_connections.write` scope) to let users authenticate and grant the required permissions (source: developers/tutorials/configuring-app-metadata-for-linked-roles.mdx).

</details>

<details open>
<summary><b>Q4 turn 2 final answer (both tools)</b></summary>

```env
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
<summary><b>Q5 final answer (no tool)</b></summary>

Hello! I can help you build Discord Activities and follow the official Discord developer tutorials. Whether you have questions about the Activities guides, developer tutorials, or the Gateway, Voice, HTTP, JSON, and RPC opcodes and status codes reference, feel free to ask!

</details>

<details open>
<summary><b>Q6 final answer (bonus: live status)</b></summary>

Discord is currently operating normally with all systems operational and no active incidents or outages reported.

</details>

### Scope extension for Q2: before vs after

The Invalid Shard question is about **Gateway close codes**, which are not covered by the assignment's folders (`activities/`, `tutorials/`).
The answer is in `developers/topics/opcodes-and-status-codes.mdx`, so **only that one file** was added to the index, beyond the assignment's scope, with metadata `category: "topics"` (`EXTRA_FILES` in notebook section 1, *Setup*).
It is mostly large Markdown tables, which led to one chunking addition: tables longer than 1200 chars are split by rows, and each piece repeats the table's header row and nearest heading.
Without that, the `4010 | Invalid shard | ... | false` row could end up in a chunk without the `Reconnect` column name.
Index stats changed from 18 files / 255 chunks to 19 files / 286 chunks (activities 172 and tutorials 83 unchanged, topics 31).

**Before** (index = Activities + Tutorials only, saved in [traces/invalid_shard_before.md](traces/invalid_shard_before.md)): retrieval only finds unrelated chunks (scores ≈0.61–0.67), and the agent honestly says the docs don't cover it instead of answering from memory.

Tool call: `search_discord_docs({"query": "Gateway Close Event code Invalid Shard reconnect"})`

| # | Source | Section | Score |
|---|---|---|---|
| 1 | `activities/how-activities-work.mdx` | Activity Lifecycle | 0.674 |
| 2 | `tutorials/hosting-on-cloudflare-workers.mdx` | Code deep dive | 0.640 |
| 3 | `activities/development-guides/production-readiness.mdx` | Static IP Addresses | 0.620 |
| 4 | `activities/development-guides/local-development.mdx` | Run Your Application Locally > Running Your Application Through A Network Tunnel | 0.617 |
| 5 | `activities/development-guides/production-readiness.mdx` | Backward Compatibility | 0.612 |

Final answer:

> The indexed documentation (which covers Discord Activities and developer tutorials) does not contain information regarding Gateway Close Event codes for "Invalid Shard" or whether you can reconnect for that specific code. 
> 
> The available documentation covers topics such as Activity lifecycle disconnections and errors, hosting on Cloudflare Workers, production readiness, and local development, but does not include the full reference list of Gateway close codes. You can likely find this documented in the main Discord API Gateway documentation section on Close Event Codes.

**After** (index + `opcodes-and-status-codes.mdx`, saved in [traces/invalid_shard_after.md](traces/invalid_shard_after.md)): the close-code table chunks rank first (0.82), and the agent answers from them with a citation.

Tool call: `search_discord_docs({"query": "Gateway Close Event code Invalid Shard reconnect"})`

| # | Source | Section | Score |
|---|---|---|---|
| 1 | `topics/opcodes-and-status-codes.mdx` | Gateway | 0.824 |
| 2 | `topics/opcodes-and-status-codes.mdx` | Gateway | 0.744 |
| 3 | `topics/opcodes-and-status-codes.mdx` | Gateway | 0.741 |
| 4 | `topics/opcodes-and-status-codes.mdx` | Gateway | 0.727 |
| 5 | `topics/opcodes-and-status-codes.mdx` | Gateway | 0.702 |

Final answer:

> The Gateway Close Event code for **Invalid shard** is **4010**. 
> 
> According to the documentation, you **cannot** reconnect (`Reconnect` value is `false`), as you sent an invalid shard when identifying.
> 
> (source: developers/topics/opcodes-and-status-codes.mdx)


---

## Bonuses

### Bonus 2: Streamlit chat app (`app.py`)

```powershell
streamlit run app.py
```

- Uses the **same agent** as the notebook. Streamlit can't run a notebook, so `app.py` reads `agent.ipynb` and executes only the code cells tagged `app` (sections 1, 5, 6 and 7: setup, retrieval, tools, agent). It does this once, with `@st.cache_resource`, so no agent code is duplicated outside the notebook.
- Each browser session gets its own `thread_id` (`uuid4`, kept in `st.session_state`), so follow-up questions work. The sidebar has a **New conversation** button that starts a fresh thread.
- Under every answer, a **"Tool calls"** expander shows each tool name, its exact JSON arguments, the tool output (time or status), and for searches the retrieved sources, sections and scores.
- Tested headlessly with `streamlit.testing.v1.AppTest`: in a 2-turn conversation, turn 2 ("Which tutorial file did that answer come from?") was answered from thread memory with no tool call.

### Bonus 3: `check_discord_status()` tool

- Calls the public status API `https://discordstatus.com/api/v2/summary.json` (10 s timeout).
- Returns the overall status (`description` + `indicator`), every component whose status is not `operational`, active incidents (name, status, impact) and scheduled maintenance.
- Network errors are returned as a readable message instead of raising.
- It is the third tool in the same `ToolNode` (see the graph above). Sample **Q6** shows the agent calling it, and the checks confirm the core questions never call it.

Example output during an incident (tested with a mocked API response):

```
Overall status: Partially Degraded Service (indicator: minor)
Components with issues: Gateway (degraded performance), Voice (partial outage)
Active incident: Elevated API errors (status: investigating, impact: minor)
```

## Notes

- **Model choice:** the free tier allows about 20 requests/day for `gemini-3.5-flash`, and one full sample run uses about 15. The default is therefore `gemini-3.5-flash-lite`, which has a larger free quota. Set `GEMINI_MODEL=gemini-3.5-flash` (or any newer Flash model) in `.env` to switch.
- **HTTPS on Windows:** notebook section 1, *Setup*, calls `truststore.inject_into_ssl()` so Python uses the Windows certificate store. Without it, `draw_mermaid_png()` (mermaid.ink) failed with `CERTIFICATE_VERIFY_FAILED` on a machine whose antivirus inspects HTTPS traffic. If the PNG still can't be rendered, section 7 saves `docs/agent_graph.mmd` instead.
- The API key is only read from `.env` (gitignored); it is never hardcoded.
