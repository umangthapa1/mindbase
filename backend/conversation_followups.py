"""Bounded conversation state for local clarifications and reminder corrections.

Only validated local tool results establish references. A topic change or a
cancellation discards them; we never search other conversations for an entity.
"""
from dataclasses import dataclass, field
import json
import re

from fastapi import HTTPException

from database import TaskDB
from intent_routing import ToolRoute, route_message, TASK_DETAILS_QUESTION, TASK_OR_MAIL_QUESTION
from workspace_planner import (ReminderInputs, reminder_plan, looks_like_duration,
                               TIME_QUESTION, REMINDER_QUESTION, BOUNDS_QUESTION)
from workflow_planner import WORKFLOW_TIME_QUESTION
from workspace_runtime import create_reminder, reschedule_reminder

_CANCEL = re.compile(r"(?:never\s*mind|forget it|no thanks|cancel|stop|no)[.!?]*", re.I)
_NEGATED = re.compile(r"^(?:don't|do not|never)\b", re.I)
_CORRECTION = re.compile(
    r"^(?:actually[\s,]+)?(?:please\s+)?(?:make|change|set)\s+(?:that|it|this)"
    r"(?:\s+(?:to|for))?(?:\s+(.+))?$", re.I,
)
_TASK_TO_REMINDER = re.compile(
    r"(?:(?:no|actually)[\s,]+)?i meant (?:a )?reminder(?:,?\s+not (?:a )?task)?[.!?]*", re.I,
)
_ACK = re.compile(r"(?:yes|yeah|sure|ok(?:ay)?|do it|go ahead)[.!?]*", re.I)
_QUESTIONS = {TIME_QUESTION, REMINDER_QUESTION, BOUNDS_QUESTION,
              WORKFLOW_TIME_QUESTION, TASK_DETAILS_QUESTION, TASK_OR_MAIL_QUESTION}


@dataclass
class Followup:
    route: ToolRoute
    response: str = ""
    actions: list[dict] = field(default_factory=list)


def _save(conversation, state):
    conversation.followup_state = json.dumps(state)


def _load(conversation):
    try:
        state = json.loads(conversation.followup_state or "{}")
        return state if isinstance(state, dict) else {}
    except (TypeError, ValueError):
        return {}


def _clarify(message, response):
    return Followup(ToolRoute("clarify", message, question=response), response)


def _duration_candidate(text):
    # Also catch invalid numeric timing so it cannot fall through to an action model.
    return looks_like_duration(text) or bool(
        re.match(r"^(?:in\b|after\b|for\b|[-+\d]|minus\b|negative\b|half\b)", text, re.I)
        and re.search(r"\b(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?)\b|\d\s*(?:s|m|h)\b", text, re.I)
    )


def _delay_plan(text):
    delay = re.sub(r"^(?:in|after|for)\s+", "", text.strip(), flags=re.I)
    # Unlike a timer request this must not accept an optional trailing label.
    return reminder_plan(f"remind me to adjust in {delay}")


def _adjust(db, conversation, state, message, delay):
    plan, question = _delay_plan(delay)
    if question:
        _save(conversation, {"kind": "adjust", "item_id": state["item_id"], "question": question})
        return _clarify(message, question)
    try:
        row = reschedule_reminder(db, state["item_id"], plan["inputs"]["duration_seconds"],
                                  conversation.id, commit=False)
    except HTTPException as exc:
        _save(conversation, {})
        return _clarify(message, str(exc.detail))
    _save(conversation, {"kind": "reference", "item_type": "reminder", "item_id": row.id})
    timing = (f"{int(row.remaining_seconds)} seconds remaining; still paused" if row.status == "paused"
              else f"in {int(row.remaining_seconds)} seconds from now")
    response = f"Updated reminder: **{row.label}** — {timing}."
    action = {"action": "reschedule_reminder", "success": True, "item_type": "reminder",
              "item_id": row.id, "message": response}
    return Followup(ToolRoute("reminder", message), response, [action])


def resolve_followup(db, conversation, message):
    """Return a local reply or a resumed route; None means a fresh normal turn."""
    text = message.strip()
    state = _load(conversation)
    kind = state.get("kind")
    if _CANCEL.fullmatch(text) or (kind and _NEGATED.match(text)):
        # Keep only a cancellation barrier, with no query or entity reference.
        # Legacy scheduling history must not turn a later 'yes' into permission.
        _save(conversation, {"kind": "dismissed"})
        return _clarify(message, "Pending request discarded. Existing tasks and reminders are unchanged.")

    if kind == "dismissed" and (
        _ACK.fullmatch(text) or _duration_candidate(text)
        or re.match(r"^(?:tomorrow|today|tonight|on|at|in|after|for)\b", text, re.I)
    ):
        return _clarify(message, "There is no pending request. What would you like to do? Please give a new explicit request.")

    if _TASK_TO_REMINDER.fullmatch(text):
        if kind == "reference" and state.get("item_type") == "task":
            task = db.get(TaskDB, state.get("item_id"))
            if task:
                _save(conversation, {"kind": "task_reminder", "item_id": task.id})
                return _clarify(message, f"The existing task **{task.title}** is unchanged. {TIME_QUESTION}")
        _save(conversation, {})
        return _clarify(message, "Which activity should the reminder be for, and in how many seconds, minutes, or hours?")

    correction = _CORRECTION.fullmatch(text)
    if correction and not (
        kind in {"adjust", "task_reminder"}
        or (kind == "reference" and state.get("item_type") == "reminder")
        or (kind == "pending" and state.get("tool") in {"reminder", "workflow"})
        or _duration_candidate(correction.group(1) or "")
        or re.search(r"\b(?:seconds?|minutes?|hours?|secs?|mins?|hrs?)\b", correction.group(1) or "", re.I)
    ):
        # Preserve unrelated existing edits such as 'set it to high priority'.
        correction = None
    if correction:
        if kind == "adjust" or (kind == "reference" and state.get("item_type") == "reminder"):
            return _adjust(db, conversation, state, message, correction.group(1) or "")
        if kind == "task_reminder":
            return _create_from_task(db, conversation, state, message=correction.group(1) or "")
        if kind == "pending" and state.get("tool") in {"reminder", "workflow"}:
            text = correction.group(1) or ""
        else:
            _save(conversation, {})
            return _clarify(message, "Which reminder should I adjust? Please restate the reminder request or use its controls.")

    if kind in {"pending", "adjust", "task_reminder"} and _ACK.fullmatch(text):
        return _clarify(message, state.get("question") or TIME_QUESTION)

    if _duration_candidate(text) or correction:
        if kind == "adjust":
            return _adjust(db, conversation, state, message, text)
        if kind == "task_reminder":
            return _create_from_task(db, conversation, state, message=text)
        if kind == "pending" and state.get("tool") in {"reminder", "workflow"}:
            # Reuse the existing validated planner, but only with this pending
            # request, not an arbitrary older user message found in chat history.
            route = route_message(text, [
                {"role": "user", "content": state["query"]},
                {"role": "assistant", "content": state["question"]},
            ])
            if route.tool == state["tool"]:
                return Followup(route)
            return _clarify(message, state["question"])
        _save(conversation, {"kind": "dismissed"})
        return _clarify(message, "What should I remind you about? Please give the activity and delay in one request.")

    # Any unrelated turn expires the reference. Looking at a list must not leave
    # an older singular target active for 'that' on the following turn.
    _save(conversation, {})
    return None


def remember_followup(conversation, route, response, actions):
    """Called for normal local routing only, never from generated model output."""
    successful = [action for action in actions if action.get("success")]
    state = {}
    if len(successful) == 1:
        action = successful[0]
        if action.get("action") in {"create_task", "create_reminder", "complete_reminder"}:
            state = {"kind": "reference", "item_type": action["item_type"], "item_id": action["item_id"]}
    elif not successful and response in _QUESTIONS and len(route.query) <= 4000:
        state = {"kind": "pending", "tool": route.tool, "query": route.query, "question": response}
    _save(conversation, state)


def _create_from_task(db, conversation, state, message):
    task = db.get(TaskDB, state.get("item_id"))
    if not task:
        _save(conversation, {})
        return _clarify(message, "The referenced task no longer exists. What should I remind you about?")
    plan, question = _delay_plan(message)
    if question:
        return _clarify(message, question + " The existing task is unchanged.")
    # A task title is data, not another natural-language command to parse.
    try:
        inputs = ReminderInputs(label=task.title, duration_seconds=plan["inputs"]["duration_seconds"])
        row = create_reminder(db, inputs, conversation.id, commit=False)
    except (ValueError, HTTPException) as exc:
        return _clarify(message, str(exc.detail) if isinstance(exc, HTTPException) else BOUNDS_QUESTION)
    _save(conversation, {"kind": "reference", "item_type": "reminder", "item_id": row.id})
    response = (f"Created reminder: **{row.label}** — in {inputs.duration_seconds} seconds. "
                "The existing task is unchanged; remove it separately if you no longer want it.")
    action = {"action": "create_reminder", "success": True, "item_type": "reminder",
              "item_id": row.id, "message": response}
    return Followup(ToolRoute("reminder", message), response, [action])
