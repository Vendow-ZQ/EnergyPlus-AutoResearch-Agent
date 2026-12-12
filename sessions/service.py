"""Continue a conversation and save the completed turn."""

from pathlib import Path

from ..events import EXPERIMENT_SUBMITTED, AgentEvent, EventSink, append_event
from ..experiment_hooks import wake_experiment_listeners
from ..llm.config import DEFAULT_PROFILE, normalize_profile
from ..runtime.chat import run_agent
from .experiment_watches import historical_experiments, watch_experiments
from .store import SESSION_ROOT, experiment_watch_path, profile_directory, read_session, save_turn, session_lock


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
    try:
        with session_lock(directory, session_id):
            transcript = read_session(directory, session_id)
            watch_experiments(directory, transcript, historical_experiments(transcript))
            user = {"role": "user", "content": prompt}
            activity: list[AgentEvent] = []

            def emit(event: AgentEvent) -> None:
                if event["kind"] not in ("status", "answer_delta"):
                    append_event(activity, event)
                if on_event is not None:
                    on_event(event)

            def track_experiment(candidate: str, experiment: str) -> Path:
                watch_experiments(directory, transcript, {(candidate, experiment)})
                return root.resolve()

            token = EXPERIMENT_SUBMITTED.set(track_experiment)
            try:
                reply = run_agent([*transcript.messages, user], profile=request_profile, model=model, emit=emit)
            finally:
                EXPERIMENT_SUBMITTED.reset(token)
            save_turn(directory, transcript, [user, {"role": "assistant", "content": reply}], activity)
    finally:
        # A worker may have finished while this turn held the session lock.
        if experiment_watch_path(directory, session_id).is_file():
            wake_experiment_listeners(root)
    return reply
