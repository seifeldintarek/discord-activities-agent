import json
import os
import uuid
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).parent
NOTEBOOK = ROOT / "agent.ipynb"
os.chdir(ROOT)

st.set_page_config(page_title="Discord Activities Assistant", page_icon="🎮")


@st.cache_resource
def load_notebook_agent() -> dict:
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    namespace = {}
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code" and "app" in cell["metadata"].get("tags", []):
            exec("".join(cell["source"]), namespace)
    namespace["agent_graph"] = namespace["build_agent"]()
    return namespace


def new_conversation():
    st.session_state.thread_id = str(uuid.uuid4())
    st.session_state.turns = []


def show_tool_calls(tool_calls: list[dict]):
    label = f"Tool calls ({len(tool_calls)})" if tool_calls else "Tool calls (none)"
    with st.expander(label):
        if not tool_calls:
            st.caption("The agent answered without calling a tool.")
        for call in tool_calls:
            st.markdown(f"**`{call['name']}`**")
            st.code(json.dumps(call["args"], ensure_ascii=False), language="json")
            if "output" in call:
                st.text(call["output"])
            for i, chunk in enumerate(call.get("retrieved_chunks", []), 1):
                st.markdown(f"{i}. `{chunk['source']}` | {chunk['header_path']} | score **{chunk['score']:.3f}**")


nb = load_notebook_agent()

if "thread_id" not in st.session_state:
    new_conversation()

with st.sidebar:
    st.header("Session")
    st.write(f"Model: `{nb['GEMINI_MODEL']}`")
    st.write(f"Thread: `{st.session_state.thread_id[:8]}`")
    st.button("New conversation", on_click=new_conversation)
    st.caption("Tools: " + ", ".join(t.name for t in nb["TOOLS"]))

st.title("🎮 Discord Activities Assistant")
st.caption("Answers from the official Discord Activities guides and developer tutorials.")

for turn in st.session_state.turns:
    with st.chat_message("user"):
        st.markdown(turn["question"])
    with st.chat_message("assistant"):
        st.markdown(turn["final_answer"])
        show_tool_calls(turn["tool_calls"])

if question := st.chat_input("Ask about Discord Activities, tutorials, the date, or Discord's status..."):
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        try:
            with st.spinner("Thinking..."):
                turn = nb["ask"](nb["agent_graph"], question, st.session_state.thread_id)
        except Exception as error:
            st.error(f"The model call failed: {error}")
            st.stop()
        st.markdown(turn["final_answer"])
        show_tool_calls(turn["tool_calls"])
    st.session_state.turns.append({"question": question, **turn})
