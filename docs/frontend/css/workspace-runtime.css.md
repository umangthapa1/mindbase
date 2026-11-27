# Mindbase Frontend - css/workspace-runtime.css

## Overview

Styles for persistent workspace widgets and the degraded service-status strip
shown by the main chat shell.

## Workspace widgets

The stylesheet defines the responsive grid and card layout for reminders,
workflows, declarative panels, closed widgets, countdowns, workflow steps, and
component actions. It uses shared theme tokens from `globals.css` and keeps the
widget rail independently scrollable on shorter screens.

## Service status strip

The `.service-status` styles support the hidden-by-default status element from
`frontend/index.html`. When `js/service-status.js` detects a backend, Ollama, or
email-sync problem, the strip uses the active theme's danger and surface tokens
to show the affected service and the last successful email sync time.

At mobile widths the strip stacks its summary and detail text so the status never
pushes the chat controls outside the viewport.
