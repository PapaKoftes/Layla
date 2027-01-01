"""
Tests for unified intent router.
"""
import sys
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parent.parent
if str(AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(AGENT_DIR))


def test_route_intent_meta_self_defaults_to_chat():
    from services.tools.intent_router import route_intent

    rd = route_intent("please explain your full capabilities", context="", workspace_root="")
    assert rd.task_type == "chat"
    assert rd.is_meta_self is True
    assert rd.has_workspace_signals is False


def test_route_intent_traceback_is_workspace_signal():
    from services.tools.intent_router import route_intent

    rd = route_intent("please explain this traceback in foo.py line 12", context="", workspace_root="")
    assert rd.has_workspace_signals is True
    assert rd.task_type in ("reasoning", "coding", "default")


def test_route_intent_mixed_sets_multi_intent():
    from services.tools.intent_router import route_intent

    rd = route_intent("explain your capabilities and read agent/agent_loop.py", context="", workspace_root="")
    assert rd.multi_intent is True


def test_an_explicit_memory_lookup_is_told_to_search_not_to_reason():
    """Measured: every backend answered "Search your saved memory for ..." with action=reason (0/31 runs)."""
    from services.tools.intent_router import route_intent

    for g in ("Search your saved memory for anything you know about the operator's preferred editor and report back.",
              "Check your memories for my dog's name", "What do you remember about my project?",
              "do you recall which editor I use?"):
        hints = " ".join(route_intent(g).routing_hints)
        assert "memory_lookup" in hints and "search_memories" in hints, (g, hints)
        assert 'prefer action="reason"' not in hints, (g, hints)


def test_saving_and_plain_chat_keep_conversation_first():
    from services.tools.intent_router import route_intent

    for g in ("Remember that my favourite editor is Helix.", "hi, how are you?", "tell me a joke about memory leaks"):
        hints = " ".join(route_intent(g).routing_hints)
        assert "memory_lookup" not in hints, (g, hints)
        assert "Conversation-first" in hints, (g, hints)
