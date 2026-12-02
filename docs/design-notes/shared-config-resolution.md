# Shared config resolution and the configs that are deliberately not shared

The header comment of `.mise/tasks/lib/fetch-config` and the guard blocks in the
atoms it names win over this note; prune rather than extend.

---

**Shared configs** — `lib/fetch-config` resolves each file in order: (1) repo-local file present → use verbatim, never fetch, never delete (a repo can pin its own); (2) otherwise `curl` from `$META_CONFIG_BASE` (default `https://raw.githubusercontent.com/charliie-dev/meta/main/configs`, set in `.mise/tasks/lib/fetch-config`) with retries, registered for cleanup on EXIT; (3) still failing → **fail loud**, never fall through to the tool's built-in defaults (a `--check` would then flag every file, a `--fix` would rewrite the tree in the wrong style). Its callers are `node:lint-check` / `node:lint-fix` (`eslint.config.js`), `node:format-check` / `node:format-fix` (`.prettierrc.json`, `.prettierignore`) and `node:oxfmt-check` / `node:oxfmt-fix` (`.oxfmtrc.json`). Some configs are deliberately **not** shared:

- `.golangci.yml` — per-repo committed; gofumpt needs a per-module `module-path`, so `go:lint-check` / `go:lint-fix` read the consumer's own file. `go:lint-check` runs `golangci-lint fmt --diff` **and** `run`, both before the exit code is decided (not fail-fast), because `run` only reaches formatting where the repo declares a `formatters:` section and `run.tests: false` excludes test files.
- vitest / knip configs — per-repo committed; `node:test` (when the package uses vitest), `node:bench-compare` and `node:knip` error out when missing. The vitest guards accept `vitest.config.*` or `vite.config.*`; the knip guard accepts any config file name knip auto-discovers or a top-level `knip` field in `package.json`. A package without vitest runs `node --test` and needs no config.
