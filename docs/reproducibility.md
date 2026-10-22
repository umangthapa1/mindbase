# Reproducible setup and checks

Run the commands below from the repository root. The frontend is vanilla
JavaScript: there is no npm install or frontend build step.

## Pinned inputs

- Python **3.12.12**: `.python-version` and the Docker base image. This preserves
  the Python 3.12 major/minor selected by `mise.toml`; that file still selects
  only a minor version, so using mise alone does not guarantee this patch.
- Node **22.23.3**: `.nvmrc` and the Docker Node image. Only its executable is
  copied into the application image; no JavaScript package dependencies exist.
- `backend/requirements.lock`: all **95** distributions installed in the
  existing project venv, including pytest and transitive dependencies. Every
  entry is an exact `name==version` pin, with no editable, URL, or path entries.

The lock was generated from the existing test environment's installed
distribution metadata, without upgrading dependencies. To reproduce that
snapshot from a validated project environment:

```sh
venv/bin/python -c 'from importlib.metadata import distributions; print("\n".join(sorted((d.metadata["Name"] + "==" + d.version for d in distributions()), key=str.lower)))'
```

Installed metadata satisfies the Python 3.12.12 `Requires-Python` constraints
and dependency requirements, including requested extras. This is a metadata
check, not proof of a successful fresh Python 3.12 installation.

## Local setup (preinstalled system tools)

Use a fresh checkout without an existing `venv/`. Supply Python 3.12.12 with
venv support, Node 22.23.3, GNU make, and a recent Firefox with WebDriver BiDi
support on `PATH`. The Docker setup below installs its own system tools.

```sh
python3.12 -c 'import sys; assert sys.version_info[:3] == (3, 12, 12), sys.version'
node -e 'if (process.versions.node !== "22.23.3") process.exit(1)'
make --version
firefox --version
python3.12 -m venv venv
venv/bin/python -m pip install --no-deps -r backend/requirements.lock
venv/bin/python -m pip check
make test
```

Install the lock directly, rather than the unpinned requirements files or the
dependency-installing startup scripts. `--no-deps` installs exactly the
snapshot; `pip check` fails if a platform needs a dependency absent from it.
Package installation needs index access or a separately prepared local package
cache. All Python application/test packages are installed into `venv/`.

Run the application with your existing Ollama service and models:

```sh
OLLAMA_HOST=http://127.0.0.1:11434 venv/bin/python -m uvicorn main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Open <http://localhost:8000>. This does not override the application's model
selection: the existing `DEFAULT_MODEL` fallback remains `mistral`, and memory
and documents use `nomic-embed-text`. Model provisioning remains separate from
this setup; the build and tests do not download models.

## Offline tests

After dependencies and system tools are installed, the single test command is:

```sh
make test
```

The prerequisite check fails explicitly if Python, Node, or Firefox cannot
execute, and requires Node's built-in `WebSocket`. It creates `/tmp/omnirush`,
which the browser fixture requires. The target runs, sequentially:

1. `venv/bin/python backend/tests/run_isolated.py`: disposable source/storage,
   blocked external socket connections, and deterministic embedding stubs.
2. `node --test frontend/tests/*.test.cjs`: VM checks and real headless Firefox
   layout/runtime checks, using temporary data and local HTTP/WebSocket servers.

The Makefile converts `PYTHON` to an absolute path and passes that exact path
as `MINDBASE_TEST_PYTHON` to the frontend process. Override executables if needed
(`PYTHON` must be a filesystem path, not a bare command resolved via `PATH`):

```sh
make test PYTHON=./venv/bin/python NODE=node FIREFOX_BIN=firefox-esr
```

No installer runs during `make test`. Ollama and IMAP are stubbed; browser
fixtures remove external assets and proxy external requests to an unused
loopback port. Offline testing still requires loopback networking. These are
regression tests, not live model/mail integration tests, and they do not prove
the production frontend's external assets are available offline.

## Docker build, test, and deploy

Prerequisite: Docker Engine with a running daemon. The image uses Debian
Bookworm, Python 3.12.12, Node 22.23.3, Firefox ESR, fonts, make, CA certificates,
and native runtime libraries. Its Python environment lives at `/app/venv`.
The build context excludes live data, uploads, `.env` files, Git metadata,
venvs, credentials, and caches. No host venv or model cache is copied in.

Build (requires access to image registries, Debian repositories, and the Python
package index), then run all tests with external networking disabled:

```sh
docker build --tag mindbase:local .
docker run --rm --network none --shm-size=1g mindbase:local make test
```

Deploy with persistent named volumes and a host Ollama service:

```sh
docker volume create mindbase-data
docker volume create mindbase-uploads
docker run -d --name mindbase --restart unless-stopped \
  -p 127.0.0.1:8000:8000 \
  --add-host host.docker.internal:host-gateway \
  -e OLLAMA_HOST=http://host.docker.internal:11434 \
  --mount type=volume,source=mindbase-data,target=/app/data \
  --mount type=volume,source=mindbase-uploads,target=/app/uploads \
  mindbase:local
docker logs mindbase
```

On Linux, Ollama must listen on an address reachable from the Docker bridge;
a host service bound only to `127.0.0.1` cannot be reached via
`host.docker.internal`. For a separately started host service, its listening
address can be set with `OLLAMA_HOST=0.0.0.0:11434 ollama serve`. Alternatively,
set the container's `OLLAMA_HOST` to an already reachable Ollama server URL.
Inside the container, `localhost` refers to the container itself.
If binding Ollama beyond loopback, restrict access to the Docker bridge/private
network with your firewall; do not expose the unauthenticated service publicly.

The application listens on port 8000 inside the container and the command above
publishes it at <http://localhost:8000>. `/app/data` contains SQLite, Chroma, and
workspace configuration; `/app/uploads` contains uploaded files and saved
attachments. Keep both volumes across container replacements. Ollama's models
remain with the separate Ollama service. Supply environment variables at run
time; `.env` files are not baked into the image.

## Verification limits

- **Docker build/run/test is unverified.** No Docker or Podman executable or
  usable Docker daemon was available in the implementation environment. The
  commands above are the required checks to run on a Docker-equipped machine;
  they are not reported as passing here.
- Local regression checks use the existing Python 3.11.2 venv, Node 22.23.3,
  and Firefox 153.5.1esr. They do not validate a fresh install on pinned Python
  3.12.12 or the Firefox version supplied by Debian.
- The lock is a complete installed-environment snapshot, not a cross-platform
  resolver output or hash-verified artifact lock. Availability of all pinned
  packages/wheels for a fresh Python 3.12 build has not been verified.
- Docker image tags pin runtime patch versions but not image digests. Debian
  system packages (including Firefox), pip bundled with Python, and any isolated
  source-build tooling are not independently pinned. Builds need external
  repositories and are not guaranteed byte-for-byte identical. Offline
  operation is required of the test command after installation, not of the
  initial image build or package installation.
