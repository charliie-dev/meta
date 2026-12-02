# Tokens and secrets used by the workflows

Each workflow's `workflow_call` `secrets:` declaration and the token expressions
inside it win over this note; prune rather than extend.

**Rule:** workflows reach GitHub with `github.token` only. No GitHub App is
minted, no PAT is required, and there is no private-module handling (no
`GOPRIVATE`, no `insteadOf` rewrite, no private submodules): every module and
submodule a workflow fetches is public or in the calling repository. A change
that needs more than `github.token` adds an optional, caller-passed secret
scoped to the one workflow that uses it, and the workflow keeps working without
it.

**Optional secrets:**

- `scorecard_token` — `scorecard.yml` only. A fine-grained PAT limited to the
  calling repository (Administration: Read, Contents: Read, Metadata: Read),
  used as Scorecard's `repo_token` so the Branch-Protection check can read the
  repository's rules, which `github.token` never can. Without it the run uses
  `github.token`, Branch-Protection goes unscored, and the job stays
  non-blocking. Meta passes its own repository secret `SCORECARD_TOKEN` from
  `self-supply-chain.yml`.
- `dhi_username` / `dhi_token` — `image-release.yml` only, and only with
  `dhi_login: true`: a Docker Hub account name and read-only access token for
  logging in to dhi.io before building from a `dhi.io/*` base image. Images are
  pushed to `ghcr.io/charliie-dev` with `github.token`.

The `quill_*` secrets of `go-release.yml` are Apple signing and notarization
credentials for `notarize: true`, not GitHub credentials.

**Repository variable:** `LIB_DEAD_CODE_LIBS` (comma-separated Go module paths)
gives `lib-dead-code.yml` its library list on the schedule; the `libs` dispatch
input overrides it on a manual run.
