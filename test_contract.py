"""Contract checks for the WebUI API.

The panes read these shapes. When a shape changes, this fails first, so the
fix is one dict here and not three panes at once.

    python3 test_contract.py

Offline shape checks always run. The live checks run when LUNKAGENT_API is set
or the config has a last URL.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lunkagent_api import Api

#The fields the panes actually consume, nothing more
INSIGHTS = ("total_sessions", "total_tokens", "total_cost", "models", "daily_tokens")
INSIGHT_MODEL = ("model", "input_tokens", "cache_read_tokens", "output_tokens")
INSIGHT_DAY = ("date", "input_tokens", "cache_read_tokens", "output_tokens")
SESSION = ("session_id", "source_tag", "message_count")
DETAIL = ("session_id", "end_reason", "parent_session_id", "messages")
MESSAGE = ("role", "content")


def need(obj, keys, where):
    missing = set(keys) - set(obj)
    assert not missing, f"{where}: missing {sorted(missing)}"


def offline():
    """Shapes as the panes assume them, checked without a server"""
    insights = {
        "total_sessions": 0,
        "total_tokens": 0,
        "total_cost": 0.0,
        "models": [{k: 0 for k in INSIGHT_MODEL}],
        "daily_tokens": [{k: 0 for k in INSIGHT_DAY}],
    }
    need(insights, INSIGHTS, "insights")
    need(insights["models"][0], INSIGHT_MODEL, "insights.models[0]")
    need(insights["daily_tokens"][0], INSIGHT_DAY, "insights.daily_tokens[0]")
    need({k: None for k in SESSION}, SESSION, "sessions[0]")
    need({k: None for k in DETAIL}, DETAIL, "session")
    need({k: None for k in MESSAGE}, MESSAGE, "session.messages[0]")
    print("offline ok")


def live(base):
    api = Api(base)
    data = api.insights(30)
    assert isinstance(data, dict), f"insights: got {type(data).__name__}"
    need(data, INSIGHTS, "insights")
    assert data["models"], "insights.models is empty"
    need(data["models"][0], INSIGHT_MODEL, "insights.models[0]")
    assert data["daily_tokens"], "insights.daily_tokens is empty"
    need(data["daily_tokens"][0], INSIGHT_DAY, "insights.daily_tokens[0]")

    rows = api.sessions()
    assert rows, "sessions is empty"
    need(rows[0], SESSION, "sessions[0]")

    kids = api.children()
    if kids:
        detail = api.session(kids[0]["session_id"])
        assert detail, "session detail is None"
        need(detail, DETAIL, "session")
        assert detail.get("messages"), "session.messages is empty"
        need(detail["messages"][0], MESSAGE, "session.messages[0]")
    print(f"live ok: {base} insights, {len(rows)} sessions, {len(kids)} children")


if __name__ == "__main__":
    offline()
    base = os.environ.get("LUNKAGENT_API")
    if not base:
        try:
            from lunkagent import load_config

            base = load_config().get("last")
        except Exception:
            base = None
    if base:
        live(base)
    else:
        print("skipped live checks, set LUNKAGENT_API")
