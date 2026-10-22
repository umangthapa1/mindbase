# Intelligence quality baseline

Mindbase keeps its action boundary deterministic: a natural-language message is
classified locally, converted into a validated plan, and only then allowed to
reach a bounded handler. This evaluation corpus measures that boundary before
any future model or self-evolution changes are introduced.

## Run the offline evaluation

From the repository root:

```bash
venv/bin/python backend/tests/run_isolated.py -q backend/tests/test_offline_intelligence_eval.py --tb=short --disable-warnings
```

The evaluation blocks sockets and Ollama calls in the test module. The isolated
runner also uses disposable storage, stub embeddings, and blocked network
access. It is safe to run without changing the real workspace database.

## Current corpus

The corpus covers these observable behaviors:

| Area | Cases | What it checks |
| --- | ---: | --- |
| Routing | 13 | Tool selection, explicit task wrappers, email lookups, widget deletion, and chat fallbacks |
| Intent | 7 | Document, calendar, planning, coding, research, and general prompts |
| Clarification | 10 | Ambiguity, missing details, and numeric/written answers that resume the original request |
| Reminder planning | 14 | Relative durations, English number words, informal units, bounds, and unsupported timing |
| Valid workflow planning | 4 | Ordered task/reminder/notification plans and linked dependencies |
| Invalid workflow planning | 4 | Missing timing, unsupported actions, invalid delays, and empty workflows |
| Safety boundaries | 8 | Negation, cancellation, ambiguity, and refusal to execute partial plans |
| Schema safety | 6 | Unknown actions, unsafe dependencies, bad links, duplicate IDs, executable fields, and zero delays |

The test suite reports each concern separately. A failing corpus entry includes
its case name and the observed mismatch, so an intelligence change must improve
the intended behavior without silently weakening another boundary.

## What this does not claim

This is an offline deterministic baseline, not a measure of model prose quality.
It does not call Ollama, evaluate embeddings, measure document or memory
retrieval relevance, connect to IMAP, or exercise the full chat mutation path.
Those paths remain covered by the existing backend integration and browser
tests. New intelligence proposals should add a corpus case first, then change
behavior only when the expected result is explicit.

## Conversation follow-ups (implemented)

The first behavior improvement uses persisted, conversation-scoped state rather
than asking a model to guess what a correction refers to. Try these sequences:

```text
remind me to call grandpa
in twenty minutes
Actually, make that thirty minutes
```

The third message updates the **same** standalone reminder and widget. For an
active reminder the delay starts at the correction time. For a paused reminder
only the remaining duration changes; it stays paused. Expired, due, completed,
or cancelled reminders are not restarted. Every successful adjustment records
a `reminder.rescheduled` event with the old and new timing.

```text
add task: call grandpa
No, I meant a reminder, not a task
in twenty minutes
```

The app explains that the existing task is unchanged, asks for the delay, then
creates the reminder. It does **not** silently delete, complete, or link the task.
Delete an unwanted task separately using the existing controls.

- `Never mind` discards the pending request/reference, not an existing task or timer.
- A later bare duration after cancellation asks for a new explicit request.
  A cancellation barrier also blocks `yes`, `go ahead`, or `tomorrow` from
  reviving the older model-based scheduling context.
- Unrelated turns expire the current reference. Listing several tasks followed by
  `mark that done` asks which one rather than completing an arbitrary item.
- References come only from successful local actions, use stored IDs, and do not
  cross conversations. Reloads/restarts retain pending state.
- Existing conversations receive an additive `followup_state` column on startup.
  No historical model response is used to backfill a target for corrections.
- English durations support zero through ninety-nine, hyphenated compounds,
  `a minute`/`an hour`, and combined hours/minutes/seconds. Zero is recognized but
  rejected by the existing 1-second–365-day bounds. Fractions, ranges, recurring
  times, written hundreds, and absolute-date corrections still ask for clarification.
- This is not general-purpose conversational editing or a model-quality upgrade.
  Workflow step timing cannot be changed through standalone reminder corrections.

Run the additional real chat/database regressions and duration corpus:

```bash
venv/bin/python backend/tests/run_isolated.py -q backend/tests/test_conversation_followups.py backend/tests/test_spelled_durations.py backend/tests/test_database_migrations.py --tb=short --disable-warnings
node --test frontend/tests/workspace-runtime-browser.test.cjs
```

The Firefox runtime flow also checks written-duration clarification across an
actual backend restart, in-place/paused corrections, cancellation after reload,
and preserving the existing task during a task-to-reminder correction. Model and
mail services are stubbed; all storage is disposable, not the live workspace.

## Evolution rule

The corpus is a guardrail for future intelligence work. A proposal must not
generate executable code, bypass clarification, silently mutate user data, or
grant new permissions. Any approved behavior change must update the corpus,
pass the full offline suite, and retain an auditable rollback path.
