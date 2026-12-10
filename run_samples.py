import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent import DEFAULT_MODEL, DEFAULT_TIMEZONE, build_agent, message_text, save_graph_image

TRACES_DIR = Path(__file__).parent / "traces"

SAMPLES = [
    {
        "id": "Q1", "type": "Docs only", "thread": "q1-csp",
        "question": "My embedded web app inside Discord gets blocked by the browser's Content Security Policy "
                    "whenever it tries to fetch data from my external backend API. Why is this happening and how do I fix it?",
    },
    {
        "id": "Q2", "type": "Docs only", "thread": "q2-invalid-shard",
        "question": "What is the Gateway Close Event code for Invalid Shard, and can you reconnect?",
    },
    {
        "id": "Q3", "type": "Time only", "thread": "q3-date",
        "question": "What's today's date?",
    },
    {
        "id": "Q4a", "type": "Both tools (turn 1)", "thread": "q4-linked-roles",
        "question": "What are Linked Roles in Discord?",
    },
    {
        "id": "Q4b", "type": "Both tools (turn 2)", "thread": "q4-linked-roles",
        "question": "Give me the .env variables needed for that tutorial, with a comment header containing today's date.",
    },
    {
        "id": "Q5", "type": "No tool", "thread": "q5-greeting",
        "question": "Hi, what can you help me with?",
    },
]


def run_turn(app, sample: dict) -> dict:
    config = {"configurable": {"thread_id": sample["thread"]}}
    before = len(app.get_state(config).values.get("messages", []))
    result = app.invoke({"messages": [HumanMessage(sample["question"])]}, config)
    new_messages = result["messages"][before:]

    calls, outputs = [], {}
    for message in new_messages:
        if isinstance(message, AIMessage):
            calls.extend(message.tool_calls)
        elif isinstance(message, ToolMessage):
            outputs[message.tool_call_id] = message

    tool_calls = []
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
        tool_calls.append(record)

    return {**sample, "tool_calls": tool_calls, "final_answer": message_text(result["messages"][-1])}


def check(traces: list[dict]) -> list[str]:
    today = datetime.now(ZoneInfo(DEFAULT_TIMEZONE))
    date_formats = {today.strftime("%Y-%m-%d"), f"{today:%B} {today.day}, {today.year}", today.strftime("%d/%m/%Y")}
    by_id = {t["id"]: t for t in traces}
    names = {key: [c["name"] for c in t["tool_calls"]] for key, t in by_id.items()}
    q4b = by_id["Q4b"]["final_answer"]

    results = [
        ("Q1 calls search_discord_docs", "search_discord_docs" in names["Q1"]),
        ("Q2 calls search_discord_docs", "search_discord_docs" in names["Q2"]),
        ("Q2 does not invent the close code (4010 is not in the indexed docs)", "4010" not in by_id["Q2"]["final_answer"]),
        ("get_time uses the default timezone when none is named",
         all(c["args"].get("timezone", DEFAULT_TIMEZONE) == DEFAULT_TIMEZONE
             for t in traces for c in t["tool_calls"] if c["name"] == "get_time")),
        ("Q3 calls only get_time", bool(names["Q3"]) and set(names["Q3"]) == {"get_time"}),
        ("Q4a calls search_discord_docs", "search_discord_docs" in names["Q4a"]),
        ("Q4b calls both tools", {"search_discord_docs", "get_time"} <= set(names["Q4b"])),
        ("Q4b has a code block with today's date in a comment",
         "```" in q4b and any(line.lstrip().startswith("#") and any(d in line for d in date_formats) for line in q4b.splitlines())),
        ("Q5 calls no tool", names["Q5"] == []),
    ]
    return [f"{'PASS' if ok else 'FAIL'}  {label}" for label, ok in results]


def to_markdown(traces: list[dict], model: str, checks: list[str]) -> str:
    lines = [f"# Agent traces\n", f"Model: `{model}` | Run at: {datetime.now(ZoneInfo(DEFAULT_TIMEZONE)):%Y-%m-%d %H:%M %Z}\n"]
    lines += ["## Checks\n", *[f"- {c}" for c in checks], ""]
    for t in traces:
        lines += [f"## {t['id']} ({t['type']})\n", f"**Thread:** `{t['thread']}`\n", f"**Question:** {t['question']}\n", "### Tool calls\n"]
        if not t["tool_calls"]:
            lines.append("_No tool was called._\n")
        for i, call in enumerate(t["tool_calls"], 1):
            lines.append(f"{i}. `{call['name']}({json.dumps(call['args'], ensure_ascii=False)})`\n")
            if "output" in call:
                lines.append(f"   Output: `{call['output']}`\n")
            for j, chunk in enumerate(call.get("retrieved_chunks", []), 1):
                lines.append(f"   - **[{j}]** `{chunk['source']}` | {chunk['header_path']} | score **{chunk['score']:.3f}**\n")
                lines.append("     ~~~~text")
                lines += [f"     {row}" for row in chunk["preview"].splitlines()]
                lines.append("     ~~~~\n")
        lines += ["### Final answer\n", t["final_answer"], "\n---\n"]
    return "\n".join(lines)


def main():
    model = os.getenv("GEMINI_MODEL", DEFAULT_MODEL)
    app = build_agent()
    save_graph_image(app)

    traces = []
    for sample in SAMPLES:
        print(f"Running {sample['id']}: {sample['question'][:70]}")
        traces.append(run_turn(app, sample))
        print(f"  tools: {[(c['name'], c['args']) for c in traces[-1]['tool_calls']]}")

    checks = check(traces)
    TRACES_DIR.mkdir(exist_ok=True)
    (TRACES_DIR / "traces.json").write_text(
        json.dumps({"model": model, "checks": checks, "traces": traces}, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (TRACES_DIR / "traces.md").write_text(to_markdown(traces, model, checks), encoding="utf-8")
    print("\n".join(checks))
    print(f"Traces written to {TRACES_DIR}")


if __name__ == "__main__":
    main()
