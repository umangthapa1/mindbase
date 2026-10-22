"""Conservative English durations. Run through tests/run_isolated.py only."""
import pytest

from database import ReminderDB, TaskDB, WorkflowDB
from intent_routing import route_message
from workspace_planner import (
    BOUNDS_QUESTION, MAX_DURATION, REMINDER_QUESTION, TIME_QUESTION,
    looks_like_duration, reminder_followup, reminder_plan,
)
from workflow_planner import (
    WORKFLOW_QUESTION, WORKFLOW_TIME_QUESTION, workflow_followup, workflow_plan,
)
from test_chat_tool_routing import chat_client, send


@pytest.mark.parametrize("duration,seconds", [
    ("twenty minutes", 1200),
    ("thirty minutes", 1800),
    ("one hour and twenty minutes", 4800),
    ("ninety seconds", 90),
    ("thirty seconds", 30),
    ("twenty-one minutes", 1260),
    ("ninety nine seconds", 99),
    ("ninety-nine seconds", 99),
    ("eleven minutes", 660),
    ("nineteen seconds", 19),
    ("forty minutes", 2400),
    ("a minute", 60),
    ("an hour", 3600),
    ("a second", 1),
    ("an hour and a minute", 3660),
    ("two hours, twenty minutes, and five seconds", 8405),
    ("one hour twenty minutes", 4800),
    ("one hour and 20 mins", 4800),
    ("1h and twenty minutes", 4800),
    ("twenty mins", 1200),
    ("NINETY SECONDS!", 90),
    ("twenty   one minutes", 1260),
    ("like twenty minutes", 1200),
    ("about thirty minutes", 1800),
    ("around an hour", 3600),
])
def test_spelled_duration_plans_keep_the_existing_schema(duration, seconds):
    plan, question = reminder_plan(f"remind me to stretch in {duration}")
    assert question == ""
    assert plan == {
        "intent": "create_reminder", "capability_id": "timer",
        "inputs": {"label": "Stretch", "duration_seconds": seconds},
        "confidence": 1.0,
        "explanation": "Explicit reminder request with a validated relative duration.",
    }
    assert type(plan["inputs"]["duration_seconds"]) is int
    assert looks_like_duration(duration)


@pytest.mark.parametrize("message,label,seconds", [
    ("set a timer for twenty minutes", "Timer", 1200),
    ("start a timer for an hour to read Twenty-One", "Read Twenty-One", 3600),
    ("create a timer for a minute for chapter one", "Chapter one", 60),
    ("Please create a reminder to read Twenty-One in thirty minutes", "Read Twenty-One", 1800),
    ("remind me to read one hour and twenty minutes in ninety seconds", "Read one hour and twenty minutes", 90),
    ("remind me to review twenty minutes in 30s", "Review twenty minutes", 30),
])
def test_timer_and_reminder_labels_are_not_number_normalized(message, label, seconds):
    plan, question = reminder_plan(message)
    assert question == ""
    assert plan["inputs"] == {"label": label, "duration_seconds": seconds}


INVALID_DURATIONS = [
    "maybe twenty minutes", "perhaps thirty minutes", "roughly an hour",
    "twenty or thirty minutes", "twenty to thirty minutes", "twenty-thirty minutes",
    "a few minutes", "a couple of minutes", "several minutes",
    "minus twenty minutes", "negative one hour", "-twenty minutes", "-20 minutes",
    "half an hour", "one and a half hours", "one point five hours", "1.5 hours",
    "1/2 hour", "twenty minutes and half an hour",
    "every twenty minutes", "twenty minutes every day", "twenty minutes daily",
    "twenty minutes tomorrow", "twenty minutes from now", "twenty minutes please",
    "twenty minutes then delete my tasks", "20 minutes then delete my tasks",
    "twenty minutes to stretch", "twenty minutes and notify me", "twenty minutes or never",
    "I have twenty minutes", "one two minutes", "twenty zero minutes",
    "twenty--one minutes", "twenty-and-one minutes", "twentyminutes",
    "one hundred minutes", "a hundred seconds", "one thousand seconds",
    "twenty days", "an hours", "a minutes", "one hour and", "and twenty minutes",
    "twenty", "minutes", "", "1h30m", "twenty minutes " * 20,
]


@pytest.mark.parametrize("duration", INVALID_DURATIONS)
def test_invalid_duration_does_not_create_a_partial_plan_or_resume(duration):
    plan, question = reminder_plan(f"remind me to stretch in {duration}")
    assert question == TIME_QUESTION
    assert plan["inputs"] == {}
    assert plan["confidence"] == 0.0
    assert not looks_like_duration(duration)
    assert reminder_followup(duration, history("remind me to stretch tomorrow", TIME_QUESTION)) is None
    assert workflow_followup(duration, history(
        "create a task to stretch and remind me tomorrow", WORKFLOW_TIME_QUESTION,
    )) is None


@pytest.mark.parametrize("duration,seconds", [
    ("3sec", 3), ("4 secs", 4), ("5s", 5), ("2min", 120), ("2m", 120),
    ("1h 30m", 5400), ("1 hr and 2 mins", 3720), ("1 hour, 2 minutes", 3720),
    ("about 15 mins", 900), ("8760 hours", MAX_DURATION),
    ("8759 hours and fifty-nine minutes and sixty seconds", MAX_DURATION),
])
def test_digit_parsing_and_maximum_are_preserved(duration, seconds):
    plan, question = reminder_plan(f"set a timer for {duration}")
    assert question == ""
    assert plan["inputs"]["duration_seconds"] == seconds
    assert looks_like_duration(duration)


@pytest.mark.parametrize("duration", [
    "zero seconds", "zero hours and zero minutes", "0 minutes", "8761 hours",
    "8760 hours and one second", "999999999 hours", "9" * 190 + " seconds",
])
def test_followup_candidates_still_need_integer_bounds_validation(duration):
    assert looks_like_duration(duration)
    resumed, question = reminder_followup(duration, history("remind me to stretch tomorrow", TIME_QUESTION))
    assert question == ""
    plan, question = reminder_plan(resumed)
    assert plan["inputs"] == {}
    assert question == BOUNDS_QUESTION


def history(original, question):
    return [{"role": "user", "content": original}, {"role": "assistant", "content": question}]


@pytest.mark.parametrize("answer,seconds", [
    ("twenty minutes", 1200), ("in thirty minutes", 1800),
    ("after one hour and twenty minutes", 4800), ("for ninety seconds", 90),
    ("about twenty-one minutes", 1260), ("around an hour", 3600),
    ("like a minute", 60), ("in about twenty minutes", 1200),
    ("after around thirty minutes", 1800), ("for like ninety seconds", 90),
    ("  IN TWENTY MINUTES!  ", 1200), ("after 30s", 30),
])
def test_duration_only_answers_resume_the_original_reminder(answer, seconds):
    assert looks_like_duration(answer)
    prior = history("remind me to read Twenty-One tomorrow", TIME_QUESTION)
    resumed, question = reminder_followup(answer, prior)
    assert question == ""
    plan, question = reminder_plan(resumed)
    assert question == ""
    assert plan["inputs"] == {"label": "Read Twenty-One", "duration_seconds": seconds}
    route = route_message(answer, prior)
    assert route.tool == "reminder"
    assert route.query == resumed


@pytest.mark.parametrize("question", [TIME_QUESTION, REMINDER_QUESTION, BOUNDS_QUESTION])
def test_timer_followup_preserves_its_title(question):
    resumed, clarification = reminder_followup("for an hour", history("set a timer to read Twenty-One", question))
    assert clarification == ""
    plan, clarification = reminder_plan(resumed)
    assert clarification == ""
    assert plan["inputs"] == {"label": "Read Twenty-One", "duration_seconds": 3600}


def test_duration_is_not_permission_without_our_clarification_and_an_original_request():
    for prior in ([], [{"role": "user", "content": TIME_QUESTION}],
                  history("remind me to stretch tomorrow", "Anything else?")):
        assert reminder_followup("twenty minutes", prior) is None
        assert workflow_followup("twenty minutes", prior) is None
    assert reminder_followup("twenty minutes", history("hello", TIME_QUESTION)) == ("", REMINDER_QUESTION)
    assert workflow_followup("twenty minutes", history("hello", WORKFLOW_TIME_QUESTION)) == ("", WORKFLOW_QUESTION)
    assert reminder_followup("yes", history("remind me to stretch", TIME_QUESTION)) == ("", TIME_QUESTION)
    assert workflow_followup("yes", history("create a task to stretch and remind me", WORKFLOW_TIME_QUESTION)) == ("", WORKFLOW_TIME_QUESTION)


@pytest.mark.parametrize("clause,label", [
    ("remind me tomorrow", "Read Twenty-One"),
    ("remind me to do it tomorrow", "Read Twenty-One"),
    ("remind me to stretch tomorrow", "Stretch"),
    ("set a timer to stretch", "Stretch"),
])
def test_written_workflow_followup_preserves_the_whole_plan(clause, label):
    original = f"Create a task to read Twenty-One tomorrow and {clause}"
    assert workflow_plan(original)[1] == WORKFLOW_TIME_QUESTION
    prior = history(original, WORKFLOW_TIME_QUESTION)
    resumed, question = workflow_followup(" after about one hour and twenty minutes ", prior)
    assert question == ""
    plan, question = workflow_plan(resumed)
    assert question == ""
    task, reminder = plan.steps[:2]
    assert task.inputs.title == "Read Twenty-One"
    assert task.inputs.due_date is not None
    assert reminder.inputs.label == label
    assert reminder.inputs.duration_seconds == 4800
    assert reminder.depends_on == [task.id]
    assert reminder.inputs.task_step_id == (task.id if label == task.inputs.title else None)
    assert route_message("one hour and twenty minutes", prior).tool == "workflow"


def test_written_followup_does_not_choose_between_two_missing_workflow_delays():
    original = "set a timer to stretch and remind me to read tomorrow"
    assert workflow_followup("twenty minutes", history(original, WORKFLOW_TIME_QUESTION)) == ("", WORKFLOW_QUESTION)


@pytest.mark.parametrize("original,answer,tool,label,seconds", [
    ("remind me to stretch in twenty minutes", None, "reminder", "Stretch", 1200),
    ("set a timer for thirty seconds", None, "reminder", "Timer", 30),
    ("remind me to read Twenty-One tomorrow", "in thirty minutes", "reminder", "Read Twenty-One", 1800),
    ("set a timer to stretch", "after an hour", "reminder", "Stretch", 3600),
    ("Create a task to call grandpa and remind me in one hour and twenty minutes", None, "workflow", "Call grandpa", 4800),
    ("Create a task to call grandpa and remind me tomorrow", "for ninety seconds", "workflow", "Call grandpa", 90),
    ("Create a task to call grandpa and remind me to stretch tomorrow", "around twenty-one minutes", "workflow", "Stretch", 1260),
])
def test_chat_persists_spelled_reminders_and_workflows_without_a_model(chat_client, original, answer, tool, label, seconds):
    client, db = chat_client
    conversation, meta, _ = send(client, original)
    if answer:
        assert meta["actions"] == []
        assert db.query(ReminderDB).count() == db.query(TaskDB).count() == db.query(WorkflowDB).count() == 0
        _, meta, _ = send(client, answer, conversation)
    assert meta["tool"] == tool
    row = db.query(ReminderDB).one()
    assert row.label == label
    assert (row.due_at - row.created_at).total_seconds() == seconds
    assert db.query(TaskDB).count() == db.query(WorkflowDB).count() == (1 if tool == "workflow" else 0)


@pytest.mark.parametrize("duration", [
    "maybe twenty minutes", "minus twenty minutes", "one and a half hours",
    "every twenty minutes", "twenty minutes then delete my tasks", "zero minutes",
])
def test_rejected_spelled_chat_request_has_no_side_effects(chat_client, duration):
    client, db = chat_client
    _, meta, _ = send(client, f"remind me to stretch in {duration}")
    assert meta["actions"] == []
    assert meta["intent"] == "clarification"
    assert db.query(ReminderDB).count() == db.query(TaskDB).count() == db.query(WorkflowDB).count() == 0
