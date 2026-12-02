# `mise-task.yml` implementation invariants

The workflow file and the comments inside it win over this note; prune rather
than extend.

**`mise-task.yml`** — Inputs: `task`, `name`, `runs_on` (JSON via `fromJSON()`),
`fetch-depth`, `pull_request_only` (job-level `if`: skip on every
non-`pull_request` event). No secrets. Encapsulates SHA-pinned checkout +
`jdx/mise-action` + an empty job-local Git config + atom run + step summary +
enforce, plus job-local Go build / module cache roots under `RUNNER_TEMP` with
restore, sanitize, save and cleanup steps, and a "Remove job-local git config"
step that runs under `always()`.

Implementation invariants (do **not** "simplify" these away):

1. `MISE_MINIMUM_RELEASE_AGE: "0"` disables mise's supply-chain release-age control. Left enabled it injects a pip-only `--uploaded-prior-to=` flag that the uv-backed pipx installer rejects (breaks semgrep et al.). `"0"` requires mise ≥ 2026.6.3.
2. `jdx/mise-action` pins an **exact** mise version, not `latest`, because a runner's tool cache can hold mise binaries of mixed versions. Read the current value from its `version:` input; `mise-tools-image.yml`, `security-sarif.yml`'s gosec install, `node-dependency-submission.yml` and `ci.yml`'s node-submission tests carry the same version, and the `jdx/mise` custom manager in `renovate.json` bumps these locations together. Builds older than 2026.7.0 embed a Sigstore trust root that predates GitHub's TSA certificate rotation and fail artifact-attestation verification on tool installs (jdx/mise#10680).
3. `MISE_USE_VERSIONS_HOST` stays **enabled** (mise default). `mise-versions.jdx.dev` occasionally 403s, but mise then falls back source-direct — cosmetic noise. Setting it `false` removes that cache/fallback layer, so a transient GitHub 5xx hard-fails `latest` tool installs.
4. Task-level tools in the atoms (`#MISE tools=`) are pinned to **exact** versions, never `latest`, and bumped by Renovate: the preset's mise task-header managers cover `aqua:`/`github:`/`nub`/`node` pins, and `renovate.json`'s custom managers cover what those cannot see (core tools such as trivy and grype, `go:` modules, the workflows' `go install` lines). Resolving `latest` for a Go-backend tool lists every tag from the module proxy inside mise's remote-versions timeout, and on timeout mise only warns and runs the task without the tool (`command not found`); an exact version resolves with no listing. `MISE_FETCH_REMOTE_VERSIONS_TIMEOUT` in `mise-task.yml` covers any remaining `latest`, and `.mise/tasks/lib/require-tool` fails an atom at the top when its tool is missing. Scanner freshness is a run-time property (trivy-db, grype-db, the opengrep registry); the `security scanners` rules in `renovate.json` hold the release-age buffer and the automerge schedule.
5. The remote Go cache (`actions/cache`) is used only when the repository has a non-empty root `go.sum`, and it saves only the build cache and public module source, never `mod/cache/vcs` (raw VCS clones): fork pull requests can restore base-branch caches. Every step reads the empty mode-0600 `GIT_CONFIG_GLOBAL` under `RUNNER_TEMP` instead of the runner's user-global Git config; a failed removal of that file fails the job.
