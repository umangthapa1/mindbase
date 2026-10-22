"""Conversation follow-up contracts; run with tests/run_isolated.py, never live data."""
from datetime import timedelta
import re

import pytest

from database import (CalendarEventDB, ReminderDB, TaskDB, WorkflowDB, WorkflowLinkDB,
                      WorkspaceComponentDB, WorkspaceNotificationDB)
from intent_routing import route_message
from ollama import ollama_client
from test_chat_tool_routing import chat_client, send
from workspace_runtime import process_due, utcnow


@pytest.fixture(autouse=True)
def block_model_streaming(monkeypatch):
    # chat_client already rejects get_model/generate; also guard direct streaming.
    def unexpected_stream(*args, **kwargs):
        raise AssertionError("Conversation actions and clarifications must stay model-free")

    monkeypatch.setattr(ollama_client, "stream_generate", unexpected_stream)


def _saved_rows(db, *models):
    """Read back persisted business rows, excluding expected chat-history writes."""
    db.expire_all()
    models = models or (TaskDB, ReminderDB, CalendarEventDB, WorkspaceComponentDB,
                        WorkflowDB, WorkflowLinkDB, WorkspaceNotificationDB)
    return {
        model.__tablename__: [
            {column.name: getattr(row, column.name) for column in model.__table__.columns}
            for row in db.query(model).order_by(model.id)
        ]
        for model in models
    }


def _assert_counts(db, reminders=0, tasks=0):
    db.expire_all()
    assert db.query(ReminderDB).count() == reminders
    assert db.query(WorkspaceComponentDB).count() == reminders
    assert db.query(TaskDB).count() == tasks
    assert db.query(CalendarEventDB).count() == 0
    assert db.query(WorkflowDB).count() == 0
    assert db.query(WorkflowLinkDB).count() == 0


def _assert_clarification(meta, reply, timing=False):
    assert meta["intent"] == "clarification"
    assert meta["actions"] == []
    assert "?" in reply, reply
    if timing:
        assert re.search(r"\b(?:when|how long|how many|delay|time|seconds?|minutes?|hours?)\b",
                         reply, re.I), reply


def _assert_reminder_response(meta, reply, row):
    assert len(meta["actions"]) == 1
    action = meta["actions"][0]
    assert action["success"] is True
    assert action["item_id"] == row.id
    assert action["item_type"] == "reminder"
    assert "remind" in reply.lower(), reply


def _assert_active_deadline(row, before, after, seconds):
    assert row.status == "active"
    assert row.remaining_seconds == seconds
    assert before + timedelta(seconds=seconds) <= row.due_at <= after + timedelta(seconds=seconds)


def _assert_component_matches(client, db, row):
    component = db.get(WorkspaceComponentDB, row.component_id)
    assert component is not None
    assert component.kind == "reminder"
    response = client.get("/api/workspace/components")
    assert response.status_code == 200, response.text
    matching = [item for item in response.json() if item["id"] == row.component_id]
    assert len(matching) == 1
    props = matching[0]["props"]
    assert props["id"] == row.id
    assert props["label"] == row.label
    assert props["status"] == row.status
    expected_due = row.due_at.isoformat(timespec="milliseconds") + "Z" if row.due_at else None
    assert props["due_at"] == expected_due
    if row.status == "paused":
        assert props["remaining_seconds"] == row.remaining_seconds


def _create_reminder(client, db, label="call grandpa", seconds=1200):
    # Numeric setup already works; each correction test reaches its own regression.
    before = utcnow()
    conv_id, meta, reply = send(client, f"remind me to {label} in {seconds} seconds")
    after = utcnow()
    db.expire_all()
    row = db.query(ReminderDB).filter_by(conversation_id=conv_id).one()
    _assert_reminder_response(meta, reply, row)
    assert row.label.lower() == label.lower()
    assert label.lower() in reply.lower()
    _assert_active_deadline(row, before, after, seconds)
    return conv_id, row, reply


def test_missing_timing_accepts_word_duration_and_saves_one_reminder(chat_client):
    client, db = chat_client
    original = _saved_rows(db)
    conv_id, meta, reply = send(client, "remind me to call grandpa")
    _assert_clarification(meta, reply, timing=True)
    assert _saved_rows(db) == original

    before = utcnow()
    _, meta, reply = send(client, "in twenty minutes", conv_id)
    after = utcnow()
    _assert_counts(db, reminders=1)
    row = db.query(ReminderDB).one()
    assert row.label == "Call grandpa"
    assert row.conversation_id == conv_id
    _assert_active_deadline(row, before, after, 1200)
    _assert_reminder_response(meta, reply, row)
    assert "call grandpa" in reply.lower()
    _assert_component_matches(client, db, row)


def test_duration_correction_updates_same_reminder_and_component(chat_client):
    client, db = chat_client
    conv_id, row, _ = _create_reminder(client, db)
    reminder_id, component_id, original_due = row.id, row.component_id, row.due_at

    before = utcnow()
    _, meta, reply = send(client, "Actually, make that thirty minutes", conv_id)
    after = utcnow()
    _assert_counts(db, reminders=1)
    row = db.query(ReminderDB).one()
    assert (row.id, row.component_id, row.label) == (reminder_id, component_id, "Call grandpa")
    assert row.due_at != original_due
    _assert_active_deadline(row, before, after, 1800)
    _assert_reminder_response(meta, reply, row)
    _assert_component_matches(client, db, row)


def test_adjusting_paused_reminder_keeps_it_paused(chat_client):
    client, db = chat_client
    conv_id, row, _ = _create_reminder(client, db)
    reminder_id, component_id = row.id, row.component_id
    response = client.post(f"/api/workspace/reminders/{reminder_id}/actions", json={"action": "pause"})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "paused"

    _, meta, reply = send(client, "Actually, make that thirty minutes", conv_id)
    _assert_counts(db, reminders=1)
    row = db.query(ReminderDB).one()
    assert (row.id, row.component_id, row.label) == (reminder_id, component_id, "Call grandpa")
    assert row.status == "paused"
    assert row.due_at is None
    assert row.remaining_seconds == 1800
    _assert_reminder_response(meta, reply, row)
    _assert_component_matches(client, db, row)


@pytest.mark.parametrize("status", ["completed", "cancelled", "due"])
def test_duration_correction_cannot_restart_inactive_reminder(chat_client, status):
    client, db = chat_client
    conv_id, row, _ = _create_reminder(client, db)
    if status == "due":
        process_due(db, row.due_at + timedelta(seconds=1))
    else:
        action = "complete" if status == "completed" else "cancel"
        response = client.post(f"/api/workspace/reminders/{row.id}/actions", json={"action": action})
        assert response.status_code == 200, response.text
    db.refresh(row)
    assert row.status == status
    original = _saved_rows(db)

    _, meta, reply = send(client, "Actually, make that thirty minutes", conv_id)
    assert meta["actions"] == []
    assert "remind" in reply.lower(), reply
    assert "?" in reply or re.search(
        r"\b(?:completed|cancelled|canceled|due|finished|elapsed|expired|cannot|can't|restart)\b",
        reply, re.I,
    ), reply
    assert _saved_rows(db) == original
    _assert_component_matches(client, db, db.get(ReminderDB, row.id))


def test_task_to_reminder_correction_keeps_task_and_asks_for_timing(chat_client):
    client, db = chat_client
    conv_id, meta, reply = send(client, "add task: call grandpa")
    _assert_counts(db, tasks=1)
    task = db.query(TaskDB).one()
    assert task.title == "Call grandpa"
    assert meta["actions"][0]["success"] is True
    assert meta["actions"][0]["item_id"] == task.id
    assert "task" in reply.lower() and "call grandpa" in reply.lower()
    original = _saved_rows(db)
    original_task = _saved_rows(db, TaskDB)

    _, meta, reply = send(client, "No, I meant a reminder, not a task", conv_id)
    _assert_clarification(meta, reply, timing=True)
    text = reply.lower()
    assert "task" in text
    assert any(word in text for word in (
        "kept", "keep", "unchanged", "untouched", "still", "remain", "left", "retained",
        "haven't changed", "not changed", "not deleted", "won't change",
    )), reply
    assert _saved_rows(db) == original

    before = utcnow()
    _, meta, reply = send(client, "in twenty minutes", conv_id)
    after = utcnow()
    _assert_counts(db, reminders=1, tasks=1)
    assert _saved_rows(db, TaskDB) == original_task
    row = db.query(ReminderDB).one()
    assert row.label == "Call grandpa"
    assert row.conversation_id == conv_id
    _assert_active_deadline(row, before, after, 1200)
    _assert_reminder_response(meta, reply, row)
    _assert_component_matches(client, db, row)


def test_never_mind_clears_pending_request_before_a_later_duration(chat_client):
    client, db = chat_client
    original = _saved_rows(db)
    conv_id, meta, reply = send(client, "remind me to call grandpa")
    _assert_clarification(meta, reply, timing=True)

    _, meta, reply = send(client, "Never mind", conv_id)
    assert meta["actions"] == []
    assert reply.strip()
    assert _saved_rows(db) == original

    _, meta, reply = send(client, "in twenty minutes", conv_id)
    _assert_clarification(meta, reply)
    assert _saved_rows(db) == original


def test_pending_reminder_labels_and_answers_are_conversation_scoped(chat_client):
    client, db = chat_client
    first, meta, reply = send(client, "remind me to call grandpa")
    _assert_clarification(meta, reply, timing=True)
    second, meta, reply = send(client, "remind me to water the plants")
    _assert_clarification(meta, reply, timing=True)
    _assert_counts(db)

    _, meta, reply = send(client, "in 10 minutes", second)
    _assert_counts(db, reminders=1)
    plants = db.query(ReminderDB).one()
    assert (plants.label, plants.conversation_id, plants.remaining_seconds) == ("Water the plants", second, 600)
    _assert_reminder_response(meta, reply, plants)
    plants_before = _saved_rows(db, ReminderDB)["reminders"]

    _, meta, reply = send(client, "in twenty minutes", first)
    _assert_counts(db, reminders=2)
    grandpa = db.query(ReminderDB).filter_by(conversation_id=first).one()
    assert (grandpa.label, grandpa.remaining_seconds) == ("Call grandpa", 1200)
    _assert_reminder_response(meta, reply, grandpa)
    rows = _saved_rows(db, ReminderDB)["reminders"]
    assert [row for row in rows if row["conversation_id"] == second] == plants_before


def test_correction_uses_own_conversation_even_when_global_latest_has_same_label(chat_client):
    client, db = chat_client
    first, row, _ = _create_reminder(client, db)
    reminder_id, component_id = row.id, row.component_id
    second, other, _ = _create_reminder(client, db, seconds=300)
    other_id = other.id
    original = _saved_rows(db, ReminderDB)["reminders"]
    other_before = [saved for saved in original if saved["id"] == other_id]

    before = utcnow()
    _, meta, reply = send(client, "Actually, make that thirty minutes", first)
    after = utcnow()
    _assert_counts(db, reminders=2)
    row = db.get(ReminderDB, reminder_id)
    assert (row.component_id, row.conversation_id) == (component_id, first)
    _assert_active_deadline(row, before, after, 1800)
    _assert_reminder_response(meta, reply, row)
    _assert_component_matches(client, db, row)
    current = _saved_rows(db, ReminderDB)["reminders"]
    assert [saved for saved in current if saved["conversation_id"] == second] == other_before


def test_ambiguous_completion_after_listing_tasks_does_not_complete_any(chat_client):
    client, db = chat_client
    conv_id, _, _ = send(client, "add task: call grandpa")
    send(client, "add task: water the plants", conv_id)
    original = _saved_rows(db)
    _, meta, reply = send(client, "Show my tasks", conv_id)
    assert meta["actions"] == []
    assert "call grandpa" in reply.lower() and "water the plants" in reply.lower()
    assert _saved_rows(db) == original

    _, meta, reply = send(client, "mark that done", conv_id)
    _assert_clarification(meta, reply)
    assert _saved_rows(db) == original
    assert db.query(TaskDB).filter_by(status="pending").count() == 2


@pytest.mark.parametrize("context", ["empty", "task"])
def test_correction_without_recent_reminder_does_not_use_global_latest(chat_client, context):
    client, db = chat_client
    _create_reminder(client, db)
    conv_id = None
    if context == "task":
        conv_id, _, _ = send(client, "add task: call grandpa")
    original = _saved_rows(db)

    _, meta, reply = send(client, "Actually, make that thirty minutes", conv_id)
    _assert_clarification(meta, reply)
    assert _saved_rows(db) == original


@pytest.mark.parametrize("duration", ["0 minutes", "-5 minutes", "999999999 hours"])
def test_invalid_duration_preserves_reminder_and_valid_answer_updates_it(chat_client, duration):
    client, db = chat_client
    conv_id, row, _ = _create_reminder(client, db)
    reminder_id, component_id = row.id, row.component_id
    original = _saved_rows(db)

    _, meta, reply = send(client, f"Actually, make that {duration}", conv_id)
    _assert_clarification(meta, reply, timing=True)
    assert _saved_rows(db) == original
    _assert_component_matches(client, db, db.get(ReminderDB, reminder_id))

    before = utcnow()
    _, meta, reply = send(client, "in thirty minutes", conv_id)
    after = utcnow()
    _assert_counts(db, reminders=1)
    row = db.query(ReminderDB).one()
    assert (row.id, row.component_id, row.label) == (reminder_id, component_id, "Call grandpa")
    _assert_active_deadline(row, before, after, 1800)
    _assert_reminder_response(meta, reply, row)
    _assert_component_matches(client, db, row)


def test_negated_duration_correction_is_not_routed_to_a_mutating_action(chat_client):
    client, db = chat_client
    _, _, reply = _create_reminder(client, db)
    original = _saved_rows(db)
    history = [
        {"role": "user", "content": "remind me to call grandpa in 1200 seconds"},
        {"role": "assistant", "content": reply},
    ]

    # A negation may be ordinary chat. Inspect routing without invoking a chat model.
    route = route_message("Don't change that to thirty minutes", history)
    assert route.tool in {"chat", "clarify"}
    assert _saved_rows(db) == original


@pytest.mark.parametrize("suffix", [
    "thirty minutes to delete all tasks", "thirty minutes if it rains",
    "thirty minutes and delete my tasks", "thirty or forty minutes",
])
def test_correction_does_not_accept_partial_or_conditional_duration(chat_client, suffix):
    client, db = chat_client
    conv, _, _ = _create_reminder(client, db)
    original = _saved_rows(db)
    _, meta, reply = send(client, f"Actually, make that {suffix}", conv)
    _assert_clarification(meta, reply, timing=True)
    assert _saved_rows(db) == original


def test_actual_negated_correction_and_cancellation_leave_running_reminder_unchanged(chat_client):
    client, db = chat_client
    conv, _, _ = _create_reminder(client, db)
    original = _saved_rows(db)
    for message in ("Don't change that to thirty minutes", "Never mind", "in thirty minutes"):
        _, meta, _ = send(client, message, conv)
        assert meta["actions"] == []
        assert _saved_rows(db) == original


def test_topic_change_invalidates_the_previous_reminder_reference(chat_client):
    client, db = chat_client
    conv, _, _ = _create_reminder(client, db)
    send(client, "Show my tasks", conv)
    original = _saved_rows(db)
    _, meta, reply = send(client, "Actually, make that thirty minutes", conv)
    _assert_clarification(meta, reply)
    assert _saved_rows(db) == original


def test_correction_then_done_uses_the_same_reminder(chat_client):
    client, db = chat_client
    conv, row, _ = _create_reminder(client, db)
    send(client, "Actually, make that thirty minutes", conv)
    _, meta, _ = send(client, "mark that done", conv)
    assert meta["actions"][0]["item_id"] == row.id
    db.refresh(row)
    assert row.status == "completed"
    _assert_counts(db, reminders=1)


def test_elapsed_deadline_not_yet_claimed_by_scheduler_cannot_be_rescheduled(chat_client):
    client, db = chat_client
    conv, row, _ = _create_reminder(client, db)
    row.due_at = utcnow() - timedelta(seconds=1)
    db.commit()
    original = _saved_rows(db)
    _, meta, reply = send(client, "Actually, make that thirty minutes", conv)
    assert meta["actions"] == []
    assert "due" in reply.lower()
    assert _saved_rows(db) == original


def test_deleted_reminder_reference_is_not_replaced_with_another(chat_client):
    client, db = chat_client
    conv, row, _ = _create_reminder(client, db)
    db.delete(row)
    db.commit()
    original = _saved_rows(db)
    _, meta, reply = send(client, "Actually, make that thirty minutes", conv)
    _assert_clarification(meta, reply)
    assert _saved_rows(db) == original


def test_rescheduling_records_one_auditable_event_and_preserves_creation_time(chat_client):
    import json
    from database import WorkspaceEventDB

    client, db = chat_client
    conv, row, _ = _create_reminder(client, db)
    created_at, original_due = row.created_at, row.due_at
    send(client, "Actually, make that thirty minutes", conv)
    event = db.query(WorkspaceEventDB).filter_by(type="reminder.rescheduled").one()
    assert event.reminder_id == row.id
    payload = json.loads(event.payload)
    assert payload["duration_seconds"] == 1800
    assert payload["previous_due_at"] == original_due.isoformat(timespec="milliseconds") + "Z"
    assert payload["conversation_id"] == conv
    assert db.get(ReminderDB, row.id).created_at == created_at


@pytest.mark.parametrize("original", [
    "Create a task to call grandpa and remind me tomorrow",
    "Add task", "Email Alice",
])
def test_cancellation_does_not_revive_other_pending_tool_requests(chat_client, original):
    client, db = chat_client
    conv, _, _ = send(client, original)
    original_rows = _saved_rows(db)
    send(client, "Never mind", conv)
    _, meta, reply = send(client, "in twenty minutes", conv)
    _assert_clarification(meta, reply)
    assert _saved_rows(db) == original_rows


def test_no_reference_compact_duration_correction_stays_local(chat_client):
    client, db = chat_client
    original = _saved_rows(db)
    _, meta, reply = send(client, "Actually, make that 30m")
    _assert_clarification(meta, reply)
    assert _saved_rows(db) == original


def test_conversion_cancel_does_not_delete_task_or_create_reminder(chat_client):
    client, db = chat_client
    conv, _, _ = send(client, "add task: call grandpa")
    original = _saved_rows(db)
    send(client, "No, I meant a reminder, not a task", conv)
    send(client, "Never mind", conv)
    _, meta, reply = send(client, "in twenty minutes", conv)
    _assert_clarification(meta, reply)
    assert _saved_rows(db) == original


@pytest.mark.parametrize("answer", ["yes", "go ahead", "tomorrow", "in twenty minutes"])
def test_cancelled_workflow_cannot_be_revived_by_a_contextual_answer(chat_client, answer):
    client, db = chat_client
    conv, _, _ = send(client, "Create a task to call grandpa and remind me tomorrow")
    send(client, "Never mind", conv)
    original = _saved_rows(db)
    _, meta, reply = send(client, answer, conv)
    _assert_clarification(meta, reply)
    assert _saved_rows(db) == original
