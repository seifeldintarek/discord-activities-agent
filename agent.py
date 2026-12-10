import truststore

truststore.inject_into_ssl()

import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests
from dotenv import load_dotenv
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai.chat_models import GoogleAPIError
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from langgraph.types import RetryPolicy

from retriever import search

load_dotenv()

DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_TIMEZONE = "Africa/Cairo"
STATUS_URL = "https://discordstatus.com/api/v2/summary.json"
DOCS_DIR = Path(__file__).parent / "docs"

SYSTEM_PROMPT = """You are a Discord developer assistant. You help developers build Discord Activities \
and follow the official Discord developer tutorials.

Tools:
- search_discord_docs: searches the indexed Discord docs: the Activities guides, the developer Tutorials, and the \
Opcodes and Status Codes reference (Gateway, Voice, HTTP, JSON and RPC codes).
- get_time: returns the current date and time for an IANA timezone.
- check_discord_status: returns Discord's live service status (outages, degraded components, incidents).

Rules:
1. For ANY question about Discord, call search_discord_docs before answering, even if you think you know the answer. \
Answer ONLY from the retrieved chunks and cite the source file path(s) you used, e.g. (source: developers/activities/overview.mdx).
2. If the retrieved chunks do not contain the answer, say clearly that the indexed docs (Activities, Tutorials and the \
Opcodes and Status Codes reference) do not cover it, summarize what the retrieved docs DO cover, and name the docs section where it is likely documented. \
Never fill gaps from your own memory: do not state any code, number, variable name, URL or behavior that does not \
appear in the retrieved chunks, not even as an example or a "for reference" hint.
3. For anything involving the current date or time (including "today", "now", or putting today's date in output), \
call get_time. Never guess the date. Only pass a timezone if the user explicitly names a place or timezone; \
otherwise call get_time with no arguments so the default (Africa/Cairo) is used. Never assume the user's location.
4. For greetings, thanks or small talk, reply directly without calling any tool, and briefly explain what you can help with.
5. In follow-up turns, use the conversation history to resolve references like "that tutorial", and make every \
search query self-contained by including the topic from earlier turns (e.g. "linked roles tutorial .env variables").
6. When a question needs both docs and the date, call both tools.
7. If the user asks whether Discord is down, slow or having an outage right now, call check_discord_status \
and report its result; this live check does not need search_discord_docs.
"""


@tool(response_format="content_and_artifact")
def search_discord_docs(query: str):
    """Search the official Discord developer docs (Activities guides, developer Tutorials and the
    Opcodes and Status Codes reference for Gateway, Voice, HTTP, JSON and RPC codes).
    Use this for every Discord development question. Returns the top 5 matching chunks with
    their source file, section path and cosine similarity score."""
    hits = search(query, k=5)
    blocks = [
        f"[{i}] source: {h['source']} | section: {h['header_path']} | score: {h['score']:.3f}\n{h['text']}"
        for i, h in enumerate(hits, 1)
    ]
    return "\n\n---\n\n".join(blocks), hits


@tool
def get_time(timezone: str = DEFAULT_TIMEZONE) -> str:
    """Get the current date and time in an IANA timezone such as 'Africa/Cairo' or 'America/New_York'.
    Defaults to Africa/Cairo when no timezone is given."""
    note = ""
    try:
        zone = ZoneInfo(timezone.strip() or DEFAULT_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        note = f"'{timezone}' is not a valid IANA timezone, so {DEFAULT_TIMEZONE} was used instead. "
        zone = ZoneInfo(DEFAULT_TIMEZONE)
    now = datetime.now(zone)
    return f"{note}Current date and time in {zone.key}: {now.strftime('%A, %Y-%m-%d %H:%M:%S %Z (UTC%z)')}"


@tool
def check_discord_status() -> str:
    """Check Discord's live service status from discordstatus.com: the overall status,
    any components that are not operational, active incidents and scheduled maintenance.
    Use this when the user asks if Discord (or the API, Gateway, voice...) is down or having issues."""
    try:
        response = requests.get(STATUS_URL, timeout=10)
        response.raise_for_status()
        data = response.json()
    except requests.RequestException as error:
        return f"Could not reach the Discord status API: {error}"

    lines = [f"Overall status: {data['status']['description']} (indicator: {data['status']['indicator']})"]
    degraded = [c for c in data["components"] if c["status"] != "operational"]
    if degraded:
        lines.append("Components with issues: " + ", ".join(f"{c['name']} ({c['status'].replace('_', ' ')})" for c in degraded))
    else:
        lines.append(f"All {len(data['components'])} components are operational.")
    for incident in data["incidents"]:
        lines.append(f"Active incident: {incident['name']} (status: {incident['status']}, impact: {incident['impact']})")
    for maintenance in data["scheduled_maintenances"]:
        lines.append(f"Scheduled maintenance: {maintenance['name']} ({maintenance['status']})")
    return "\n".join(lines)


TOOLS = [search_discord_docs, get_time, check_discord_status]


def build_agent(tools=None, checkpointer=None):
    tools = tools or TOOLS
    llm = ChatGoogleGenerativeAI(model=os.getenv("GEMINI_MODEL", DEFAULT_MODEL), temperature=0)
    llm_with_tools = llm.bind_tools(tools)

    def agent(state: MessagesState):
        response = llm_with_tools.invoke([SystemMessage(SYSTEM_PROMPT)] + state["messages"])
        return {"messages": [response]}

    graph = StateGraph(MessagesState)
    graph.add_node("agent", agent, retry_policy=RetryPolicy(max_attempts=5, initial_interval=5.0, retry_on=GoogleAPIError))
    graph.add_node("tools", ToolNode(tools))
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition)
    graph.add_edge("tools", "agent")
    return graph.compile(checkpointer=checkpointer or MemorySaver())


def message_text(message) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    return "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)


def collect_tool_calls(messages) -> list[dict]:
    calls, outputs = [], {}
    for message in messages:
        if isinstance(message, AIMessage):
            calls.extend(message.tool_calls)
        elif isinstance(message, ToolMessage):
            outputs[message.tool_call_id] = message

    records = []
    for call in calls:
        output = outputs.get(call["id"])
        record = {"name": call["name"], "args": call["args"]}
        if output is not None and isinstance(output.artifact, list):
            record["retrieved_chunks"] = [
                {"source": h["source"], "header_path": h["header_path"], "score": h["score"], "preview": h["text"][:300]}
                for h in output.artifact
            ]
        elif output is not None:
            record["output"] = output.content
        records.append(record)
    return records


def ask(app, question: str, thread_id: str) -> dict:
    config = {"configurable": {"thread_id": thread_id}}
    before = len(app.get_state(config).values.get("messages", []))
    result = app.invoke({"messages": [HumanMessage(question)]}, config)
    return {
        "tool_calls": collect_tool_calls(result["messages"][before:]),
        "final_answer": message_text(result["messages"][-1]),
    }


def save_graph_image(app) -> Path:
    DOCS_DIR.mkdir(exist_ok=True)
    graph = app.get_graph()
    try:
        path = DOCS_DIR / "agent_graph.png"
        path.write_bytes(graph.draw_mermaid_png(max_retries=3, retry_delay=2.0))
    except Exception as error:
        path = DOCS_DIR / "agent_graph.mmd"
        path.write_text(graph.draw_mermaid(), encoding="utf-8")
        print(f"PNG rendering failed ({error}); saved Mermaid text instead.")
    return path


def main():
    app = build_agent()
    print(f"Graph saved to {save_graph_image(app)}")
    print("Ask about Discord Activities or tutorials (empty line to quit).")
    while question := input("\nYou: ").strip():
        turn = ask(app, question, thread_id="cli")
        for call in turn["tool_calls"]:
            print(f"  [tool] {call['name']}({call['args']})")
        print(f"\nAgent: {turn['final_answer']}")


if __name__ == "__main__":
    main()
