"""Run a local, resumable CLI conversation with the experiment agent's model."""

import argparse
import fcntl
import hashlib
import sqlite3
import sys
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from ..research.model_client import DEFAULT_PROFILE, add_model_options, chat, normalize_profile


DATABASE = Path(__file__).resolve().parents[1] / ".sessions" / "chat.sqlite3"


class ChatInput(TypedDict):
    prompt: str


class ChatState(ChatInput, total=False):
    messages: list[dict[str, str]]


class ModelOptions(TypedDict):
    profile: str
    model: str | None


def respond(state: ChatState, runtime: Runtime[ModelOptions]) -> dict[str, list[dict[str, str]]]:
    messages = [*state.get("messages", []), {"role": "user", "content": state["prompt"]}]
    reply = chat(messages, **runtime.context)
    return {"messages": [*messages, {"role": "assistant", "content": reply}]}


builder = StateGraph(ChatState, context_schema=ModelOptions, input_schema=ChatInput)
builder.add_node("respond", respond)
builder.add_edge(START, "respond")
builder.add_edge("respond", END)


def profile_database(database: Path, profile: str) -> Path:
    profile = normalize_profile(profile)
    if profile == DEFAULT_PROFILE:
        return database
    return database.parent / "profiles" / profile / database.name


def load_history(
    session_id: str, database: Path = DATABASE, *, profile: str = DEFAULT_PROFILE
) -> list[dict[str, str]]:
    """Read the completed turns saved by either chat interface."""
    database = profile_database(database, profile)
    if not database.is_file():
        return []
    with SqliteSaver.from_conn_string(str(database)) as saver:
        graph = builder.compile(checkpointer=saver)
        state = graph.get_state({"configurable": {"thread_id": session_id}})
    return state.values.get("messages", [])


def send_message(
    session_id: str,
    prompt: str,
    database: Path = DATABASE,
    *,
    profile: str = DEFAULT_PROFILE,
    model: str | None = None,
) -> str:
    if not session_id.strip() or not prompt.strip():
        raise ValueError("会话 ID 和消息不能为空。")

    profile = normalize_profile(profile)
    database = profile_database(database, profile)
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    session_key = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    lock_path = database.with_suffix(f".{session_key}.lock")
    # Serialize turns in one conversation across CLI processes.
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with SqliteSaver.from_conn_string(str(database)) as saver:
            graph = builder.compile(checkpointer=saver)
            config = {"configurable": {"thread_id": session_id}}
            options: ModelOptions = {"profile": profile, "model": model}
            result = graph.invoke({"prompt": prompt}, config, context=options, durability="sync")
    return result["messages"][-1]["content"]


def print_reply(session_id: str, prompt: str, database: Path, options: ModelOptions) -> int:
    try:
        print(send_message(session_id, prompt, database, **options))
    except (ValueError, RuntimeError, OSError, sqlite3.Error) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def main(database: Path = DATABASE) -> int:
    parser = argparse.ArgumentParser(description="按会话 ID 保存并继续终端对话。")
    parser.add_argument("--session", default="default", help="会话 ID，默认 default")
    add_model_options(parser)
    parser.add_argument("prompt", nargs="?", help="发送一条消息，省略时进入交互模式")
    args = parser.parse_args()
    options: ModelOptions = {"profile": args.profile, "model": args.model}
    if not args.session.strip():
        parser.error("会话 ID 不能为空。")
    if args.prompt is not None:
        return print_reply(args.session, args.prompt, database, options)

    print(f"会话 {args.session!r}，API 配置 {args.profile!r}。按 Control+D 或 Control+C 退出。")
    try:
        while True:
            prompt = input("你 > ")
            if prompt.strip():
                print_reply(args.session, prompt, database, options)
    except (EOFError, KeyboardInterrupt):
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
