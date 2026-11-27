"""Continue a conversation and save the completed turn."""

from pathlib import Path

from ..events import AgentEvent, EventSink, append_event
from ..llm.config import DEFAULT_PROFILE, normalize_profile
from ..runtime.chat import run_agent
from .store import SESSION_ROOT, profile_directory, read_session, save_turn, session_lock


def send_message(
    session_id: str,
    prompt: str,
    root: Path = SESSION_ROOT,
    *,
    profile: str = DEFAULT_PROFILE,
    model: str | None = None,
    api_profile: str | None = None,
    on_event: EventSink | None = None,
) -> str:
    if not session_id.strip() or not prompt.strip():
        raise ValueError("会话 ID 和消息不能为空。")

    request_profile = normalize_profile(profile if api_profile is None else api_profile)
    directory = profile_directory(root, profile)
    with session_lock(directory, session_id):
        transcript = read_session(directory, session_id)
        user = {"role": "user", "content": prompt}
        activity: list[AgentEvent] = []

        def emit(event: AgentEvent) -> None:
            if event["kind"] not in ("status", "answer_delta"):
                append_event(activity, event)
            if on_event is not None:
                on_event(event)

        reply = run_agent([*transcript.messages, user], profile=request_profile, model=model, emit=emit)
        save_turn(directory, transcript, [user, {"role": "assistant", "content": reply}], activity)
    return reply
