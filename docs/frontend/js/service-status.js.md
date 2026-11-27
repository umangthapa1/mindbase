# Mindbase Frontend - js/service-status.js

## Overview

The service-status module gives the main chat shell a small, low-noise view of
runtime availability. It does not block chat initialization and does not replace
the detailed Email page or workspace offline state.

## Behavior

- Polls `GET /api/status` on page load and every 15 seconds.
- Keeps the status strip hidden while backend, Ollama, and email are healthy.
- Identifies unavailable backend, Ollama, disconnected email, or failed email sync.
- Shows the last successful email sync timestamp when one exists.
- Stores that timestamp in `localStorage` as a fallback across backend restarts.
- Treats a failed status request as a backend outage and preserves the last known
  email timestamp.

## Markup and styling

The shell provides `<section id="serviceStatus">` in `frontend/index.html`.
Styles live in `frontend/css/workspace-runtime.css` and use the active theme's
danger and surface tokens. The module creates text nodes rather than inserting
server-provided HTML.

## Backend contract

`GET /api/status` returns:

```json
{
  "backend": {"available": true},
  "ollama": {"available": true, "model": "mistral"},
  "email": {
    "connected": true,
    "available": true,
    "account": "user@example.com",
    "last_sync": "2026-11-04T18:30:00Z"
  }
}
```

The email timestamp is written only after the complete sync and automation pass
succeeds. A failed later sync leaves that timestamp intact and marks email
availability as degraded.
