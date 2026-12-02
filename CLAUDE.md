# Project: meta (charliie-dev shared CI/CD configuration)

The shared CI/CD repository of `charliie-dev`. There is no buildable code here,
only what other repositories consume: mise task atoms (`.mise/tasks/`),
reusable GitHub Actions workflows (`.github/workflows/`, called via
`workflow_call`), shared tool configs fetched at atom runtime (`configs/`), the
Renovate preset (`renovate-preset.json`), and a Claude Code plugin marketplace
(`.claude-plugin/`, `plugins/`). Stack: bash atoms under mise · GitHub Actions
YAML · Renovate JSON · Python stdlib helpers and tests.

This file is an index, not a description. The code is the source of truth; each
entry below says where to look and which invariants are intentional. GitHub
Copilot code review reads this file too. Long-form rationale lives in
`docs/design-notes/`; `README.md` (zh-TW) carries the per-atom and per-workflow
tables and the consumer setup steps. Because this repository is upstream of its
consumers, an entry here is a contract, and how a change reaches them depends on
the contract: an atom on the consumer's next `mise run` after `meta:bump` or a
cache expiry, a `configs/` file on the next atom run unless the consumer keeps a
repo-local copy, a reusable workflow on its own callers' next run, the Renovate
preset on Renovate's next evaluation, a plugin on the user's next
`claude plugin` update.

## Where things are

- `.mise/tasks/<category>/<name>` — one executable bash file per atom under
  `bats/`, `ci/`, `doctor/`, `go/`, `gs/`, `iac/` (with `iac/img/`), `imp/`,
  `lua/`, `meta/`, `mise/`, `nix/`, `node/`, `py/`, `rust/`, `sbom/`. Each is
  hidden (`#MISE hide=true`); an atom that needs a tool beyond bash and the
  consumer's own toolchain declares it inline in `#MISE tools=`. `lib/` holds
  sourced bash helpers, not tasks (`ci-isolate`, `fetch-config`, `go-env`,
  `go-mod`, `go-version`, `go-workspace`, `logs`, `py-env`, `quality-tools`,
  `registry-packs`, `require-tool`), plus the Python files `imp-check.py` (the Contract checker),
  `imp-approvals.py` (the approval gate `imp:gate` runs), `imp-receipt.py`
  (`imp:covers`, `imp:run`, `imp:verify`), `imp-weakens.py` (`imp:weakens`) and
  `imp-blast.py` (`imp:blast`).
- `.github/workflows/` — the reusable workflows: `mise-task.yml` (the runner
  every consumer CI matrix calls), `go-release.yml`, `image-release.yml`,
  `sbom-source.yml`, `sbom-image.yml`, `codeql-reusable.yml`,
  `security-sarif.yml`, `dependency-review.yml`, `scorecard.yml`,
  `go-dependency-submission.yml`, `node-dependency-submission.yml`. Meta's own:
  `ci.yml`, `codeql.yml`, the callers that dogfood the reusables
  (`self-supply-chain.yml` for `scorecard.yml`, `self-dependency-review.yml`
  for `dependency-review.yml`),
  `mise-tools-image.yml` (manual build of the public
  `ghcr.io/charliie-dev/mise-tools` image from the atoms' tool pins, whose
  `[tools]` `.github/scripts/mise-tools-toml.py` generates),
  `license-inventory.yml` (weekly license check of the owner's public
  repositories' dependency-graph SBOMs with `.github/scripts/license-inventory.py`;
  policy in the `deny_licenses` default of `dependency-review.yml`) and
  `lib-dead-code.yml` (weekly report of library functions no consumer reaches,
  with `.github/scripts/lib-dead-code.py`). Inputs, secrets, outputs and
  defaults are the `workflow_call` declarations at the top of each file.
- `.github/scripts/github-actions-scanner.sh` — the wrapper `ci.yml`'s scanner
  job execs.
- `.github/tests/` — regression suites (`test_*.py`); `.github/tests/imp/` holds
  the checker, gate, receipt, weakening and blast-radius suites for
  `lib/imp-check.py`, `lib/imp-approvals.py`, `lib/imp-receipt.py`,
  `lib/imp-weakens.py`, `lib/imp-blast.py` and `imp:gate`.
- `configs/` — `eslint.config.js`, `.prettierrc.json`, `.prettierignore`,
  `.oxfmtrc.json`, and `renovate.json` (the consumer-side stub that extends the
  preset).
- `renovate-preset.json` — the preset consumers extend; it extends
  `renovate-gomod-tidy.json`. `renovate.json` — meta's own config: extends the
  preset and adds the custom managers for pins that exist only in this
  repository's workflows and atoms.
- `zizmor.yml` — Zizmor dispositions keyed by `file:line`.
- `mise.toml` — meta's own tasks (`ci`, `all`, `sbom`, `ci:meta-semgrep`) over
  the local `.mise/tasks`; `[tools]` holds only project-level tools (`act`, and
  the `betterleaks` binary `hk.pkl` invokes) because atoms declare theirs inline.
- `hk.pkl` — local git hooks (pre-commit secret scan on staged files,
  Conventional Commits on commit-msg, `mise run all` on pre-push), installed
  once per developer with `hk install --global --mise`; nothing here runs in
  CI. → the README's "本機 git hooks" section.
- `.claude-plugin/marketplace.json` — the plugin marketplace manifest; each
  entry's `source` is `./plugins/<name>`, whose own manifest is
  `plugins/<name>/.claude-plugin/plugin.json`. Each plugin's `README.md` holds
  its usage; `plugins/copilot-tools/README.md` also holds how to run its bats
  suite.
- `docs/design-notes/` — rationale moved out of this file.

## Commands

`mise tasks` lists meta's own tasks; `mise tasks ls --hidden` lists the atoms.

- `mise run all` is the whole validation gate and what the pre-push hook runs:
  `mise:validate`, `iac:actionlint`, `iac:shellcheck`, `iac:zizmor` and `ci`
  (`iac:trivy` + `ci:meta-semgrep`), all read-only and in parallel. There is no
  build task. → the `[tasks.all]` comment in `mise.toml`.
- `mise run ci` is `iac:trivy` + `ci:meta-semgrep` alone. The meta-local scanner
  keeps `p/ci` except its Renovate age rule, replaced by `.opengrep/renovate.yml`;
  the shared `ci:semgrep` atom keeps its consumer defaults. `iac:trivy` fails the
  gate on HIGH or CRITICAL misconfigurations and on a Trivy operational error
  (bad config, scan or DB failure); lower severities are not reported.
- Single workflow file: `mise exec -- actionlint <file>`; then `mise run all`
  before committing a workflow change.
- Regression suites: `python3 -B -m unittest discover -s .github/tests -p 'test_*.py'`
  and `python3 -B -m unittest discover -s .github/tests/imp` (the imp suites
  live in a directory without `__init__.py`, so the first command does not
  reach them). `ci.yml` runs only `test_node_dependency_submission.py`; run the
  rest locally when a change touches what they cover.
- Secret scans are not in `all`: `ci.yml` runs `ci:betterleaks` on every run and
  `ci:trufflehog` only on pull requests whose base is `main` or `release/**`.
- Consumers refresh `?ref=main` atoms with `mise run meta:bump`
  (`mise cache clear` + `mise install`).

## Intentional conventions — do not "fix"

Rule, why it is intentional, where it is pinned. Read the named file or comment
before changing any of these; the mechanism is in the code, the history in git.

**Atoms**

- Every atom is hidden (`#MISE hide=true`) and declares inline any tool it
  needs beyond bash and the consumer's own toolchain (`#MISE tools={…}`), so a
  consumer's `mise tasks ls` shows only its own tasks and tool pins travel with
  the atom. Consumer vocabulary (`ci`, `test`, `all`, …) never goes into an
  atom. → any file under `.mise/tasks/`.
- Toolchain-bound atoms pin nothing: `rust:*` use the consumer's cargo,
  rustfmt and clippy; `nix:*` the consumer's nix, nixfmt and deadnix; `lua:test`
  the consumer's Neovim and busted, because the Neovim version is part of what a
  plugin tests against. `lua:lint` / `lua:fmt-*` and `bats:test` pin their
  linters and runner. `nix:check` passes `accept-flake-config false` so a flake's
  `nixConfig` never takes effect unreviewed. → the header comment of each atom.
- `node:*` atoms pin `node` and `nub` together in their headers (nub needs node
  at run time) and run on those versions, not the consumer's `[tools]`.
  `node:test` runs vitest when the package has it, else `node --test`;
  `py:test` runs pytest when `PY_RUNNER`'s environment imports it, else
  unittest (`PY_TEST_FRAMEWORK` overrides). → `.mise/tasks/node/test`,
  `py_test_framework` in `.mise/tasks/lib/py-env`.
- Atoms and helpers are tracked as stage-0 regular files with mode `100644` or
  `100755`; `iac:shellcheck` enumerates them from the git index and fails
  closed on anything else (symlink, empty file, unexpected path). Python helpers
  get the same index checks and are only left out of the ShellCheck input.
  Plugin scripts under `plugins/` are outside its scope.
  → `.mise/tasks/iac/shellcheck`.
- The definition checks `mise:validate`, `iac:shellcheck` and `iac:zizmor`
  source `lib/ci-isolate` first: it points `GIT_CONFIG_GLOBAL` at an empty
  mode-0600 file, sets `GIT_CONFIG_NOSYSTEM`, and unsets the GitHub token
  variables (`GH_TOKEN`, `GITHUB_TOKEN`, `ZIZMOR_GITHUB_TOKEN`,
  `MISE_GITHUB_TOKEN`, `APP_TOKEN`) so an external tool cannot read the
  runner's credentials. → `.mise/tasks/lib/ci-isolate`.
- `go:lint-check` runs `golangci-lint fmt --diff` and `golangci-lint run`, both
  before the exit code is decided (not fail-fast): `run` reaches formatting only
  where a repo declares `formatters:`, with test scope controlled by `run.tests`.
  → the header comment in `.mise/tasks/go/lint-check`.
- `go:sast` and `security-sarif.yml` each run the gosec release binary that
  mise installs from a `github:securego/gosec` pin: the atom's `#MISE tools=`
  header, and in the workflow a one-tool `mise.toml` in a job-private mise root
  that never reads the caller's mise configuration. The "synchronized gosec
  pins" custom manager in `renovate.json` moves both pins together; do not bump
  one alone. The release binary type-checks with the `go/types` of the Go its
  release was built with, so on a module that declares a newer Go language
  version every package errors until a gosec release built with that Go ships.
  `go:sast` runs `-terse`, not `-quiet` (which exits 0 on zero findings before
  load errors count), and blocking `security-sarif.yml` runs without
  `-no-fail`, so that case fails instead of passing green. → the comments above
  the install in both files.
- Go atoms take their `-mod` value from `lib/go-workspace`: `readonly` under an
  active `go.work` (the go command rejects `vendor` and `mod` there and never
  reads a module's `vendor/`), else `vendor` when `vendor/` exists, else `mod`.
  In workspace mode `go:install` skips `go mod tidy` / `go mod vendor` so its
  dependents still run, and `doctor:go-vendor` checks with `GOWORK=off`.
  → `.mise/tasks/lib/go-workspace`; regression suite
  `.github/tests/test_go_workspace.py`.
- `go:workspace` writes a `go.work` outside every module's parent chain
  (default `<root>/.go-workspace/go.work`) and refuses an `--out` the go
  command would find by walking up from a joined module; it takes effect only
  through `GOWORK`. It joins modules that require another module under the root
  and runs under macOS's bash 3.2 (no associative arrays or `mapfile`).
  → `.mise/tasks/go/workspace`; regression suite
  `.github/tests/test_go_workspace_atom.py`.
- `go:crap` / `go:mutate`, `py:crap` / `py:mutate` and `node:crap` /
  `node:mutate` run crapper and mutator through `uvx` at the commit pins in
  `lib/quality-tools` (neither project publishes releases). Each reads coverage
  its own atom writes from the language's test run: Go from go:test's run with
  the -coverpkg rows folded per block (crapper's default `go test ./...` builds
  without the test tags, and an unfolded -coverpkg profile undercounts), Python
  from coverage.py over py:test's suite, TypeScript from vitest. Stale reports
  crapper would also read are set aside for the run. A missing coverage package
  fails the atom rather than scoring everything as uncovered. On a pull request
  they take only the files added or modified since the base ref, which needs a
  `fetch-depth: 0` checkout. → `.mise/tasks/lib/quality-tools`, the atom
  headers.
- `lib/imp-check.py` is the canonical Contract checker: consumer repositories
  keep `.imp.toml` and `docs/contract/` but no checker of their own, so a pull
  request cannot edit the code that judges it. `imp:check` runs it; on a pull
  request it takes the base ref from `quality_base_ref` and judges with the
  base branch's `.imp.toml`. → `.mise/tasks/imp/check`; suites in
  `.github/tests/imp/`.
- A Contract's `covers` globs name the files it governs; a `[[tests]]` entry's
  `run` template (`{file}`, `{name}`, `{name_re}`, each shell-quoted) runs one
  test. The checker requires every `covers` glob to match a file and every test
  of a covered Contract to have a `run`. `imp:run` appends a receipt to
  `~/.cache/imp/receipts/` (outside the repository, so a sandboxed agent can
  write it and it is never committed) with the sha256 of the covered and test
  files taken before the run; `imp:verify` accepts it only while the tests, the
  commands and those digests are unchanged. Receipts record a run, they do not
  prove one: the agent hooks that read them are reminders. →
  `.mise/tasks/lib/imp-receipt.py`.
- `imp:weakens <path> <new_file>` says whether a proposed Contract or
  `.imp.toml` change loosens it (a test or covers glob removed, id changed,
  owner added, approvals lowered, a `[[tests]]` entry changed, a
  `phase.ignore` pattern added, or new content that does not parse); exit 1
  lists the reasons. home-manager's `imp-permit-gate` hook denies such an edit
  without a permit the user issues, so the loosening rules live here only. →
  `.mise/tasks/lib/imp-weakens.py`.
- `imp:blast <path>` lists, as JSON, the callers outside a Contract's covers
  that reach the top-level entities it covers, using sem (Ataraxy-Labs/sem,
  pinned in the atom). sem's graph leaves out dot directories, so covered files
  under one come back as `unseen`, never as having no callers; tests are not
  judged. home-manager's `imp-blast-radius` hook shows the result after a
  Contract is written. → `.mise/tasks/lib/imp-blast.py`.
- `imp:gate` requires a clean tree whose HEAD is the pull request head (the
  checker reads the working tree), and takes the required approvals as the
  larger of the base branch's `.imp.toml` `approvals` and its `pull_request`
  ruleset, so a pull request cannot lower its own bar. Only non-bot reviews from
  OWNER / MEMBER / COLLABORATOR count, the latest non-COMMENTED review per
  author decides, and stdout carries only the gate's JSON. Exit codes: 0 pass,
  1 checker failure or too few approvals, 2 a `gh` failure or no `.imp.toml` on
  the base, 3 pre-check failure. → the header of `.mise/tasks/imp/gate`,
  `.mise/tasks/lib/imp-approvals.py`.
- `meta:bump` is `mise cache clear` + `mise install` and nothing else; it is
  unconditional — pinning a tag instead of `?ref=main` bounds which revision
  the include resolves to, it does not make the task a no-op.
  → `.mise/tasks/meta/bump`.
- `node:audit` gates only advisories with a published fix, at every severity:
  the gate is `nub audit --ignore-unfixable`, which keeps an advisory whose
  packument cannot be fetched, so a fix blocked by a dependent's range still
  gates. The ids it drops are warned (the ids of a `--json` report minus those
  of a `--json --ignore-unfixable` one); an unreadable report prints none and
  never changes the gate. → the header comment in `.mise/tasks/node/audit`;
  regression suite `.github/tests/test_node_audit.py`.
- File-mutating lint / format atoms are named `*-fix` and paired with a
  `*-check`, so a consumer's read-only gate can be its `ci` minus the `*-fix`
  atoms. → the atom names under `.mise/tasks/`.
- `doctor:*` atoms are the probes behind `mise doctor project`. mise rejects
  `[doctor]` in a config include, so each consumer's `mise.toml` declares its
  `[doctor.checks.<name>]` and the check's `run` is
  `mise run --quiet --skip-tools doctor:<atom> …`; the logic stays in the atom.
  `--skip-tools` keeps a doctor run from installing anything, so a missing tool
  is reported once by the `tools` check (`doctor:tools`, which runs
  `mise ls --local --missing`) and the checks whose atom runs a project tool
  depend on it; without it the nested run's install failure shows under
  another check's hint. It also never installs a missing task-level tool, so
  doctor atoms declare no `#MISE tools` (`lib/go-mod` reads `go mod edit -json`
  with awk instead of jq). Atoms only inspect state: they stat secret-bearing
  paths without opening them, fetch nothing over the network, open no
  credential store, and never log in or diagnose auth. Each check needs a
  `timeout`: mise's 10s default leaves no room for a cold atom cache, when every
  check's nested `mise run` clones the meta include at once. mise renders
  `run`, `description` and `hint` through Tera, so a literal Go-template `{{ }}`
  in `run` breaks the check, and it discards check output, so the reason an atom
  prints shows only on a direct `mise run doctor:<atom>`. An agent sandbox that
  denies `.env` or the Docker socket fails those probes; developers run
  `mise doctor project` themselves. → `.mise/tasks/doctor/`, the README's
  "本機前置檢查" section.

**Shared configs** → `docs/design-notes/shared-config-resolution.md`

- `lib/fetch-config` resolves each file as repo-local first (used verbatim,
  never fetched, never deleted), else fetched from `META_CONFIG_BASE` with
  retries and removed on EXIT, else fail loud. It never falls back to the tool's
  built-in defaults and never logs the expanded base URL (it may carry a
  credential). Detection is by file presence, not git status. → the header
  comment of `.mise/tasks/lib/fetch-config`; callers are the `node:lint-*`,
  `node:format-*` and `node:oxfmt-*` atoms.
- Deliberately not shared: `.golangci.yml` (gofumpt needs a per-module
  `module-path`; `go:lint-check` / `go:lint-fix` read the consumer's file) and
  the vitest / knip configs (`node:test` when it runs vitest,
  `node:bench-compare` and `node:knip` fail when the repo-local file is missing
  instead of running on tool defaults). → the guard blocks in those atoms.

**`mise-task.yml`** → `docs/design-notes/mise-task-invariants.md`

- `MISE_MINIMUM_RELEASE_AGE: "0"` stays; `jdx/mise-action` pins an exact mise
  version, not `latest`; `MISE_USE_VERSIONS_HOST` is left at the mise default.
  The same mise version is carried in `mise-task.yml`, `mise-tools-image.yml`,
  `security-sarif.yml`'s gosec install, `node-dependency-submission.yml` and
  `ci.yml`'s node-submission tests, and the "synchronized mise pins" custom
  manager in `renovate.json` bumps them together. → the `env:` comment on the
  `run` job.
- `inputs.task` reaches the shell through an env variable and `read -ra`, never
  an inline `${{ }}` (semgrep run-shell-injection). → the "Run" step comment.
- Every step reads an empty job-local Git config (`GIT_CONFIG_GLOBAL` under
  `RUNNER_TEMP`, mode 0600), never the runner's user-global one; "Remove
  job-local git config" deletes it under `always()` and its failure fails the
  job. The remote Go cache is used only with a root `go.sum`, holds only public
  module source and leaves out `mod/cache/vcs`, because fork pull requests can
  read base-branch caches. → "Configure job-local git", "Resolve Go cache",
  "Restore Go cache".
- The step summary reads only the job-local output file the "Run" step created
  (`output_ready`), never runner leftovers. → "Job summary".

**Reusable workflows** → `docs/design-notes/security-and-supply-chain-workflows.md`

- `security-sarif.yml` is informational by default; fail-closed enforcement
  exists only under `run_go && run_gosec && gosec_blocking`
  (`EFFECTIVE_BLOCKING`); `gosec_on_pull_request: false` drops gosec and that
  mode on `pull_request` events. Caller-configuration checks such as
  `scan_path` validation fail independently of either. The Go scanners run on
  the toolchain of the repository root `go.mod` unless `go_version` is set.
  → the input descriptions and the "Set up Go" step.
- `GO-2026-5932` (`golang.org/x/crypto/openpgp`, unmaintained, no fix) is
  filtered per scanner with the narrowest scope each SARIF can express:
  govulncheck drops it at `note` level only, the Trivy SARIF in
  `sbom-source.yml` / `sbom-image.yml` drops it by rule id, `scorecard.yml`
  drops a `VulnerabilitiesID` finding whose sole vuln is that id; Grype needs no
  filter because `only-fixed: true` already excludes it. Each filter keeps the
  original SARIF on error. → the filter steps naming that id.
- `scorecard.yml` never publishes to the public OpenSSF API:
  `publish_results: false` is hardcoded and the `publish` input is kept only for
  caller compatibility. The posture-noise filter writes `results.filtered.sarif`
  and uploads under `category: scorecard`. → the header comment and the filter
  step.
- `dependency-review.yml` must be called from a `pull_request`- or
  `pull_request_target`-triggered workflow (the action needs the PR base/head
  refs). `node-dependency-submission.yml` exists apart from the Go one because
  GitHub's dependency graph does not read `nub.lock`; it accepts a project with
  exactly one of `nub.lock` / `pnpm-lock.yaml` and refuses npm, Yarn and Bun
  lockfiles, and admits only `push` / `schedule` / `workflow_dispatch` callers:
  any other trigger fails before checkout, so its `contents: write` job never
  checks out pull-request code. → the header comments, `SNAPSHOT_EVENTS`.
- `image-release.yml` publishes to `ghcr.io/charliie-dev` only; the
  `dhi_username` / `dhi_token` secrets serve only the opt-in dhi.io login for
  `dhi.io/*` base images. → the `dhi_login` input.

**Tokens and secrets** → `docs/design-notes/github-apps-and-secrets.md`

- Workflows reach GitHub with `github.token` only: no GitHub App, no
  private-module handling, no PAT except the optional `scorecard_token`. The
  other secrets are not GitHub credentials (`dhi_username` / `dhi_token` for
  dhi.io, the `quill_*` signing secrets of `go-release.yml`).
  Submodules (`codeql-reusable.yml`, `image-release.yml`) are fetched with
  `github.token`, so they must be public or in the calling repository.
  `license-inventory.yml` and `lib-dead-code.yml` scan the owner's public,
  non-archived, non-fork repositories; `lib-dead-code.yml` takes its library
  list from the `libs` dispatch input or the `LIB_DEAD_CODE_LIBS` repository
  variable and does nothing when both are empty. → each workflow's `secrets:`
  declaration and header comment.

**Renovate**

- The preset leaves `github-actions` unpinned by digest on purpose so the
  mutable `charliie-dev/meta/...@main` reusables keep working; Dockerfile and
  compose images do get `pinDigests`. Its `minimumReleaseAge` is 7 days, and
  `.opengrep/renovate.yml` (run by `ci:meta-semgrep`) fails a Renovate config
  that waits fewer than three days. → the `description` fields of those
  `packageRules` in `renovate-preset.json`.
- Renovate coverage of this repository's pins is split: the preset's mise
  task-header managers see `aqua:`/`github:`/`nub`/`node` pins in the atoms and
  its `hk.pkl` manager the hk `package://` pins (the `Config.pkl` amends and the
  `Builtins.pkl` import, one dependency that must stay on one version —
  consumers copy that file, which is why it is not meta-only); meta's own
  `renovate.json` carries custom managers for everything else (core tools such
  as shellcheck, zizmor, trivy and grype, `go:` module tools, `go install`
  lines and marked workflow inputs, the mise version, the node / nub defaults of
  `node-dependency-submission.yml`). Its package rules decide review versus
  automerge per group. → `renovate.json`, `renovate-preset.json`.

**Meta's own CI** → `docs/design-notes/meta-self-ci.md`

- The check names in `ci.yml` (`Actionlint`, `Mise Tasks`, `ShellCheck`,
  `Zizmor Action`, `Grype Path (high, fixed)`,
  `GitHub Actions Scanner (experimental)`, `Secret Scan`, `Deep Secret Scan`,
  `Node Submission Tests`) are what a ruleset's required-check policy
  references; rename a job together with the ruleset, not before.
- `Zizmor Action` passes `token: "offline-placeholder"`: the action requires a
  value even with online audits disabled, and it is deliberately not
  `github.token` or a secret. → the comment above that input in `ci.yml`.
- `GitHub Actions Scanner (experimental)` is informational: findings and
  failures are reported as `findings` / `incomplete`, never as a false `clean`,
  and the repo token reaches the scanner only on trusted triggers.
  → the `GITHUB_TOKEN` expression and "Classify scanner result" in `ci.yml`.
- `Grype Path (high, fixed)` blocks fixed High/Critical findings only
  (`only-fixed: true`, `severity-cutoff: high`) and fails on any cleanup
  failure; Medium and unfixed findings are outside its policy. → the
  `grype-path` job in `ci.yml`.

**Plugin marketplace**

- A plugin's `version` lives in two places, its
  `plugins/<name>/.claude-plugin/plugin.json` and its entry in
  `.claude-plugin/marketplace.json`; bump both in the same commit. The
  marketplace `name` is the suffix of every install command
  (`claude plugin install <plugin>@<marketplace name>`) and the plugin READMEs
  quote it, so a rename changes how every user installs and updates.
- A plugin is self-contained under `plugins/<name>/`: its scripts, agents,
  hooks and tests stay inside it, because an installed plugin sees only its own
  directory (`${CLAUDE_PLUGIN_ROOT}`). → each plugin's `README.md`.

## Gotchas the code does not show

- `?ref=main` is mutable: an atom change is live for every consumer on its next
  `mise run` after `meta:bump` or a cache expiry, and a `configs/` change is
  live immediately (raw URL fetched at runtime) except where a consumer commits
  a repo-local copy. There is no sync workflow.
- An atom signature change is a breaking API change for every consumer. No
  consumer list is kept here; search GitHub for `charliie-dev/meta` before
  judging blast radius. The intended escape is a tag (`git tag -a v1 …`) and
  moving consumers from `?ref=main` to `?ref=v1`.
- Inserting or removing workflow lines shifts `zizmor.yml`'s `file:line`
  dispositions; a finding that reappears after an unrelated edit is usually an
  offset, so re-point the entry.
- `lib/fetch-config` detects a repo-local config by file presence, so a fetched
  file left behind by a hard-killed run is treated as repo-local until removed.
- `mise-task.yml` and the definition-check atoms assume a bash-capable runner
  and a `RUNNER_TEMP` that is absolute and single-line; the steps refuse to run
  otherwise rather than fall back.
- `security-sarif.yml`'s `scan_path` scopes only trivy config and semgrep; the
  Go scanners always build the root module.

## Testing and style

- There is no build task. Validation is `mise run all`; run it (and
  `mise exec -- actionlint <file>` for a single workflow) before committing.
  Regression suites live under `.github/tests/` (commands under "Commands"); a
  change to the semgrep suppression filter in `security-sarif.yml` must run
  `test_semgrep_suppression.py`, and a change to `lib/imp-check.py`,
  `lib/imp-approvals.py`, `lib/imp-receipt.py`, `lib/imp-weakens.py`,
  `lib/imp-blast.py` or the `imp:*` atoms the `.github/tests/imp/` suites.
- New atom: `.mise/tasks/<category>/<name>`, first lines `#!/usr/bin/env bash`,
  `#MISE description=…`, `#MISE hide=true`, tools in `#MISE tools={…}` when
  the atom needs any (and `require_tool` from `lib/require-tool` for them), mode
  `100755`. Bash only; ShellCheck runs at `--shell=bash --severity=warning`.
  Atoms run under whatever `bash` the `#!/usr/bin/env bash` shebang resolves to,
  which on macOS is the system bash 3.2, and ShellCheck does not flag what
  breaks there: under `set -u` expand a possibly-empty array as
  `${a[@]+"${a[@]}"}`, and use no bash 4+ builtins or expansions
  (`declare -A`, `mapfile`, `${v,,}`).
- Workflows: every `uses:` of an external action is SHA-pinned with a version
  comment. Reusable workflows are the deliberate exception: `ci.yml` calls
  `mise-task.yml` by local path and the `self-*.yml` callers use `@main`, the
  same mutable ref every consumer uses. Workflow inputs cross into `run:`
  through `env:`, not inline expressions. Private job state — job-local
  gitconfigs, `security-sarif.yml`'s `GOBIN` and gosec mise root,
  `mise-task.yml`'s job-local Go cache roots, the node / nub mise roots — lives
  under `RUNNER_TEMP` and is removed under `always()`; scanner outputs meant for
  upload (`results.filtered.sarif`, `semgrep.sarif`) stay in the workspace.
  → each workflow's cleanup steps.
- No hard-coded counts, line numbers or duplicated version literals in
  `CLAUDE.md` / `docs/design-notes/`; point at the file that holds the pin.

## Design notes

`docs/design-notes/` holds the long-form rationale moved out of this file. Code
and workflow files win over them; prune rather than extend.

## Comments are present tense

Code is the source of truth. Every comment, docstring or doc line you add or rewrite states
what the code does now and why it must stay that way. Documents that exist to hold history
(runbook incident records, the changelog) are exempt; everything else points at them instead
of repeating them.

- No issue, PR or review references (`#123`, `fix #2`, `round 3`, `Task 4`) in the comments,
  docstrings or docs you add or rewrite. Exceptions: a CLAUDE.md rule may cite the issue that
  is its rationale, and spec, ADR and design-note pointers, RFCs and third-party bug links stay.
- No dates, dated rulings or phase anchors (`since P2`, `v0.2 之前`, `第一階段`).
- No before/after narrative: `previously`, `used to`, `no longer`, `is now`, `the old X`,
  `before the fix`, `this change`, `一度`, `修正之前`. Keep a guard's rationale, drop its
  origin story; a regression test names the failure it rejects, not the commit that caused it.
- No counts of things the code enumerates (how many handlers, channels or packages exist);
  name the class.
- No repeated toolchain pins: a version lives where the tool reads it (`mise.toml`, `go.mod`,
  lockfiles, the Dockerfile base image, an atom's `#MISE tools=` header) and prose points
  there. Contract versions such as `/api/v1` are not pins.
- A rewrite must be true of the code as it is. Dropping the number and keeping the sentence
  leaves stale claims (a renamed test, an exemption absent from the code, a guarantee that
  holds only while a file is being written). Check the pointer before shipping.
- Docstrings are comments. Identifiers and string literals are not, and a test that reads
  source files must not locate code by a comment's wording. A guard whose subject is a doc's
  own text reads that text, and fails loudly when the anchor is reworded.
