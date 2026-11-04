(() => {
    const root = document.getElementById("serviceStatus");
    if (!root) return;

    const storageKey = "mindbase:last-email-sync";
    let timer;

    function formatTime(value) {
        if (!value) return "never";
        const date = new Date(value);
        if (Number.isNaN(date.getTime())) return "unknown";
        return date.toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
    }

    function render(status) {
        const backend = status.backend?.available;
        const ollama = status.ollama?.available;
        const emailConnected = status.email?.connected;
        const lastSync = status.email?.last_sync || localStorage.getItem(storageKey);
        const unavailable = [];
        if (!backend) unavailable.push("Mindbase server");
        if (!ollama) unavailable.push("Ollama");
        if (!emailConnected) unavailable.push("Email not connected");
        else if (!status.email?.available) unavailable.push("Email sync");
        const degraded = unavailable.length > 0;
        root.hidden = !degraded;
        root.dataset.state = degraded ? "degraded" : "healthy";
        root.replaceChildren();

        const summary = document.createElement("span");
        summary.className = "service-status-summary";
        summary.textContent = `Service issue · ${unavailable.join(" · ")}`;
        root.append(summary);

        const detail = document.createElement("span");
        detail.className = "service-status-detail";
        detail.textContent = `Last email sync: ${formatTime(lastSync)}`;
        root.append(detail);
    }

    async function refresh() {
        try {
            const response = await fetch("/api/status", { cache: "no-store" });
            if (!response.ok) throw new Error(`Status failed: ${response.status}`);
            const status = await response.json();
            if (status.email?.last_sync) localStorage.setItem(storageKey, status.email.last_sync);
            render(status);
        } catch (_) {
            render({ backend: { available: false }, email: {} });
        }
    }

    refresh();
    timer = setInterval(refresh, 15000);
    window.addEventListener("beforeunload", () => clearInterval(timer), { once: true });
})();
