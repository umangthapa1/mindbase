# Frontend

This directory contains the frontend (client-side) code for the Mindbase AI application.

## Structure

- `index.html` - Main HTML file
- `assets/` - Static assets (images, icons, etc.)
- `css/` - Cascading Style Sheets
- `js/` - JavaScript files
- `js/service-status.js` - Main-shell availability polling and degraded-state strip
- `pages/` - Individual HTML pages for different views

The Automations page stores and manages email rules through the backend API. Its Done section displays completed runs and links to locally saved attachment downloads.

In Chat, a message sent without a selected conversation starts a new conversation
automatically. A failed conversation creation leaves the message draft in place.

The main chat shell polls `/api/status` every 15 seconds. The status strip stays
hidden when backend, Ollama, and email are healthy; when degraded, it identifies
the unavailable service and shows the last known successful email sync time.
The last timestamp is also cached in browser storage so a server restart does not
erase the visible context.

## Technologies

- Vanilla JavaScript (no frameworks)
- CSS with design tokens defined in `css/globals.css`
- No build step - served as static files

## Development

To develop the frontend, simply edit the HTML, CSS, and JavaScript files and refresh the browser.
