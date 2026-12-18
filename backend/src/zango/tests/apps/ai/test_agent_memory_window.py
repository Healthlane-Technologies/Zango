"""Unit tests for aligning a session history window to a turn boundary."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from django.test import SimpleTestCase

from zango.ai.agent_client import AgentClient


def _turn(start):
    """Rows for one turn with a tool round: user, tool_use, tool_result, reply."""
    contents = [
        ("user", "question"),
        ("assistant", [{"type": "tool_use", "id": "t", "name": "x", "input": {}}]),
        ("user", [{"type": "tool_result", "tool_use_id": "t", "content": "r"}]),
        ("assistant", "answer"),
    ]
    return [
        SimpleNamespace(role=role, content=content, sequence=start + i)
        for i, (role, content) in enumerate(contents)
    ]


class AlignToTurnStartTest(SimpleTestCase):
    def _align(self, window, all_rows):
        def _filter(role=None, sequence__gte=0):
            rows = [
                m
                for m in all_rows
                if m.sequence >= sequence__gte and role in (None, m.role)
            ]
            return MagicMock(
                order_by=lambda key: sorted(
                    rows, key=lambda m: m.sequence, reverse=key.startswith("-")
                )
            )

        session = SimpleNamespace(messages=SimpleNamespace(filter=_filter))
        return [m.sequence for m in AgentClient._align_to_turn_start(session, window)]

    def test_complete_window_is_unchanged(self):
        rows = _turn(1)
        self.assertEqual(self._align(rows, rows), [1, 2, 3, 4])

    def test_partial_leading_turn_is_dropped(self):
        rows = _turn(1) + _turn(5)
        self.assertEqual(self._align(rows[2:], rows), [5, 6, 7, 8])

    def test_window_inside_last_turn_loads_that_turn(self):
        rows = _turn(1) + _turn(5)
        self.assertEqual(self._align(rows[-2:], rows), [5, 6, 7, 8])

    def test_empty_history(self):
        self.assertEqual(self._align([], []), [])
