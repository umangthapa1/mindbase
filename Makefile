.DEFAULT_GOAL := test

# PYTHON is a filesystem path, relative to the repository root or absolute.
PYTHON ?= venv/bin/python
NODE ?= node
FIREFOX_BIN ?= firefox
TEST_PYTHON := $(abspath $(PYTHON))

.PHONY: test check-test-deps

check-test-deps:
	@"$(TEST_PYTHON)" --version >/dev/null 2>&1 || { echo "ERROR: Python unavailable at $(TEST_PYTHON); install the project venv first." >&2; exit 1; }
	@"$(NODE)" --version >/dev/null 2>&1 || { echo "ERROR: Node unavailable: $(NODE); install the version in .nvmrc." >&2; exit 1; }
	@"$(NODE)" -e 'if (typeof WebSocket !== "function") { console.error("ERROR: Node must provide WebSocket; use the version in .nvmrc."); process.exit(1); }'
	@"$(FIREFOX_BIN)" --version >/dev/null 2>&1 || { echo "ERROR: Firefox unavailable: $(FIREFOX_BIN); browser tests must not skip." >&2; exit 1; }
	@mkdir -p /tmp/omnirush

# No installers or downloads: dependencies must already be present.
# Keep the backend in its disposable source copy, never the live workspace.
test: check-test-deps
	"$(TEST_PYTHON)" backend/tests/run_isolated.py
	MINDBASE_TEST_PYTHON="$(TEST_PYTHON)" FIREFOX_BIN="$(FIREFOX_BIN)" "$(NODE)" --test frontend/tests/*.test.cjs
