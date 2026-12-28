# meta

charliie-dev 的共用 CI/CD 基礎設施：共用 mise tasks、reusable GitHub Actions workflows、共用設定檔，以及 Renovate preset。本 repo 沒有可建置的程式碼。授權見 `LICENSE`（MIT）。

## 內容總覽

| 目錄/檔案                    | 說明                                                                                                                                         |
| ---------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| `.mise/tasks/`               | 共用 mise atomic tasks（`bats/`、`ci/`、`doctor/`、`go/`、`gs/`、`iac/`、`imp/`、`lua/`、`meta/`、`mise/`、`nix/`、`node/`、`py/`、`rust/`、`sbom/`）與 sourced helper（`lib/`），consumer 以 `git::` remote include 引用 |
| `.github/workflows/`         | Reusable workflows（`mise-task.yml` 為核心）與本 repo 自己的 CI                                                                              |
| `configs/`                   | atom 執行時抓取的共用設定檔（`eslint.config.js`、`.prettierrc.json`、`.prettierignore`、`.oxfmtrc.json`），以及 consumer 端的 `renovate.json` 範例 |
| `renovate-preset.json`       | Renovate preset，consumer 的 `renovate.json` 以 `extends` 引用；`renovate-gomod-tidy.json` 由它引入                                           |
| `hk.pkl`                     | 本機 git hooks（見「本機 git hooks（hk）」）                                                                                                 |

## Consumer 設置

### 1. 引用 atoms

Consumer 在自家 `mise.toml` 引用本 repo 的 atoms，並以 `depends` 組出自己的頂層 task（facade）。atoms 全部標 `#MISE hide=true`，所以 `mise tasks ls` 只列出 consumer 自己的 facade，`mise tasks ls --hidden` 才列出 atoms。

```toml
[task_config]
includes = ["git::https://github.com/charliie-dev/meta.git//.mise/tasks?ref=main"]

[tasks.ci]
description = "Run all CI checks"
depends = ["go:lint-check", "go:sast", "go:audit", "ci:semgrep golang"]

[tasks.test]
depends = ["go:test"]

[tasks.update]
depends = ["go:update", "meta:bump"]
```

- `?ref=main` 是可變的 ref：atom 的改動在 consumer 下一次 `mise run meta:bump`（`mise cache clear` + `mise install`）或 mise cache 過期後生效。改用 tag 只會限定 include 解析到的版本，`meta:bump` 照樣清 cache。
- Consumer 在自家 `mise.toml` 定義同名 task 即覆寫 atom（mise 偏好近檔）。repo 專屬的概念（例如 `stg:*`、`example:*`）留在 consumer 本地。
- 會改檔的 lint／format atom 一律命名為 `*-fix`，並有對應的唯讀 `*-check`；只想跑唯讀檢查的 facade 排除 `*-fix` 即可。
- 每個 atom 用到 bash 與 consumer 自身 toolchain 以外的工具時，都在自己的 `#MISE tools=` header 釘版，consumer 不必在 `[tools]` 宣告。版本以 atom header 為準，文件不重複。

### 2. 版本來源

- Go：版本寫在 `go.mod` 的 `toolchain goX.Y.Z`，`mise.toml` 不寫 `go`，並在 `[settings]` 設 `idiomatic_version_file_enable_tools = ["go"]` 讓 mise 與 CI 讀 `go.mod`。`go` 指令是模組的最低相容版本，必須低於 `toolchain`，例如 `go X.Y.0` 配 `toolchain goX.Y.1`：兩者同版時 go 指令會刪掉 `toolchain` 行。`toolchain` 升級後 `go` 可以留在原本的版本，Renovate 不會更新它。
- Python：寫在 `mise.toml` 的 `[tools]`（`python`）。
- Node／nub：`node:*` atoms 在 header 自帶 `node` 與 `nub`，以該版本執行，不讀 consumer 的 `[tools]`；consumer 自己的工作需要 Node 時再於 `[tools]` 加 `node`。
- `ci:toolchain-pins` 以 `go.mod` 的 `toolchain` 行為準，沒有 `toolchain` 行時才比對 `go` 指令；位於已追蹤 `go.work` 目錄樹下的 `go.mod` 例外，workspace 模式以 `go.work` 選 toolchain，所以它的 `go` 指令不比對。它也比對 `.python-version`／`.nvmrc`，但 mise 與 CI 的 mise-action 只有在 `[settings].idiomatic_version_file_enable_tools` 列出 `python`／`node` 時才讀這兩個檔案；要讓它們成為唯一來源，consumer 必須自己加上這個設定。
- README 一律不寫語言版本，只寫「版本見 `mise.toml`」（Go 見 `go.mod` 的 `toolchain` 行）。

### 3. CI

`.github/workflows/ci.yml` 以 matrix 呼叫 `mise-task.yml`：

```yaml
jobs:
  checks:
    name: ${{ matrix.name }}
    strategy:
      fail-fast: false
      matrix:
        include:
          - { name: "Go Lint",   task: "go:lint-check" }
          - { name: "Go SAST",   task: "go:sast" }
          - { name: "Go Audit",  task: "go:audit" }
          - { name: "Go Test",   task: "go:test --race --coverage" }
          - { name: "Semgrep",   task: "ci:semgrep golang" }
          - { name: "Trivy IaC", task: "iac:trivy" }
          - { name: "Hadolint",  task: "iac:img:hadolint" }
    uses: charliie-dev/meta/.github/workflows/mise-task.yml@main
    with:
      name: ${{ matrix.name }}
      task: ${{ matrix.task }}
```

Workflows 只用 `github.token`，不需要 GitHub App 或 PAT。選用的 secrets 只有兩組：`scorecard.yml` 的 `scorecard_token`（只為了替 Branch-Protection 評分）與 `image-release.yml` 的 `dhi_username`／`dhi_token`（`dhi_login: true` 時登入 dhi.io）。

### 4. Renovate

```json
{
  "extends": ["github>charliie-dev/meta:renovate-preset"]
}
```

見「Renovate」一節。

驗證：`mise tasks ls` 只列出 facade 與 repo 自己的 task；`mise run --dry-run ci test` resolve 無誤；`mise doctor project` 列出本機還缺的前置條件（見「本機前置檢查」）。

---

## Atoms

完整清單以 `mise tasks ls --hidden` 為準；每個 atom 的 flags 見其 `#USAGE` header。

| 類別      | Atoms                                                                                                                                                         | 用途                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ci:*`    | semgrep, trivy-license, betterleaks, trufflehog, toolchain-pins                                                                                               | 語言中立的 CI 檢查。`ci:semgrep` 以 OpenGrep 跑 `p/ci` 基線加語言 pack；`ci:trivy-license` 為 Trivy 授權檢查；`ci:betterleaks` 是快速 secret 掃描 PR gate（PR 上掃 base..HEAD，base ref fetch 失敗則掃全歷史）；`ci:trufflehog` 是 deep／release 掃描，只報經驗證的 live secret；`ci:toolchain-pins` 檢查 go／python／node／nub 的版本在 `mise.toml`、`go.mod`／`go.work`、Dockerfile、`.mise/tasks` 的映像參照、workflows 的 `*_version`／`*-version`、`.python-version`、`.nvmrc` 間一致，每個 pin 都必須是同一個完整 `X.Y.Z`，只到 `X.Y` 或 `X` 的短 pin 直接判失敗（SHORT）。`.mise/tasks` 的映像參照沒有對應的 preset manager，由 consumer 自備 manager 或人工更新，gate 只負責比對 |
| `iac:*`   | trivy, img:hadolint, arbitre, shellcheck, zizmor                                                                                                              | IaC misconfig、Dockerfile lint 與 workflow／task 定義 lint。`iac:trivy` 掃 Dockerfile 與 compose 檔，HIGH／CRITICAL 即失敗；`iac:img:hadolint` 以 hadolint 檢查 Dockerfile；`iac:shellcheck` 從 Git index 動態枚舉全部 tracked task／helper，僅接受 stage 0、mode 100644／100755 的 regular non-symlink，以 Bash dialect 與 warning threshold 掃描；`iac:zizmor` 以 offline、strict collection、regular persona、high threshold 掃本機 workflow／composite action，只套用 `zizmor.yml` 的精確行號 baseline                                                                                                                                                                                                                                                                                                                                            |
| `go:*`    | api-fix, audit, bench-compare, build, clean, crap, dead-code, deptree, dev, generate, generate-check, install, lint-check, lint-fix, mutate, report, run, sast, test, update, workspace | Go 建置、測試、lint、安全與模組。`go:test` 預設只跑 unit，flags：`--race`、`--coverage`、`--bench [--pattern X]`、`--full`；`go:report` 從 coverage.out 產 HTML＋Markdown（自動讀 `go.mod` module path 解析 component）；`go:bench-compare` 跑 benchstat；`go:lint-check` 跑 `golangci-lint fmt --diff` 與 `golangci-lint run`，`go:lint-fix` 以 `golangci-lint fmt` 修正；`go:sast` 為 gosec、`go:audit` 為 govulncheck；`go:generate` 跑 `go generate`，`go:generate-check` 跑完後若已提交的產物過期即失敗（會改寫產生檔）；`go:install` tidy＋vendor（workspace 模式略過）；`go:dev` 以 air live-reload 跑 `cmd/` 下的程式，`go:run` 直接跑；`go:api-fix` 跑兩輪 `go fix`：先 production build（含 `//go:build !test` 檔），再 `-tags=$GO_TEST_TAGS`；`go:dead-code` 用 `cmd/deadcode`，預設只分析 production（root 為所有 main package），`--whole-program` 才把測試一併納入（`-tags "$GO_TEST_TAGS" -test`）；`go:deptree` 用 `go mod graph`；`go:workspace` 產生跨 repo 開發用的 `go.work`（見「Go workspace」）。`go:crap` 以 crapper 計算 CRAP 分數（coverage 取自與 `go:test` 相同參數的測試執行），PR 上只評新增或修改的檔案，`--threshold`（預設 30）超過即失敗，`--all` 評整個 module，`--report-only` 只出報表；`go:mutate` 以 mutator 對 PR 變更檔做 mutation testing，任何 mutant 存活即失敗。兩者都需 caller 以 `fetch-depth: 0` checkout，工具版本釘在 `lib/quality-tools`。路徑、tags 與 coverpkg 由 `lib/go-env` 自動偵測 |
| `node:*`  | audit, bench-compare, build, clean, crap, deptree, format-check, format-fix, install, knip, lint-check, lint-fix, mutate, oxfmt-check, oxfmt-fix, oxlint, run, sast, test, typecheck, typecheck-tsgo, update | JS/TS，套件管理用 nub（`node` 與 `nub` 釘在各 atom 的 `#MISE tools=` header）。`node:install` 為 `nub install --frozen-lockfile`（沿用專案既有的 lockfile，與 `package.json` 不一致即失敗）；`node:test` 在套件有 vitest 時跑 vitest（須有 repo-local `vitest.config.*` 或 `vite.config.*`，缺檔即報錯），沒有時跑 `node --test`；`node:audit` 只擋有已發布修正版的 advisory（`nub audit --ignore-unfixable`，被略過的 advisory 以 id 列出警告）；`lint-*`／`format-*`／`oxfmt-*` 拉 `configs/` 的共用設定；`node:knip` 用 repo-local knip 設定，缺檔即報錯；`node:bench-compare` 跑 vitest bench × `--count` 後合併 JSON，無 flag 時列出對比（mean ± rme 與 Welch t-test p-value）；`node:sast` 為 njsscan；`node:clean [--deep]` 清 transient；`node:deptree` 用 `nub list`／`nub why`。原生 binary 的平行替代（opt-in，與既有 atom 並存，經 `nub exec` 執行 consumer `node_modules` 內的版本）：`oxfmt-check`／`oxfmt-fix` ↔ prettier、`oxlint` ↔ eslint（不解析 `.vue` template）、`typecheck-tsgo` ↔ vue-tsc（只檢查 `.ts`，需 repo 自備 `*.vue` shim）。`node:crap`／`node:mutate` 同 `go:crap`／`go:mutate`，coverage 取自 vitest（repo 須有 vitest coverage provider devDependency），mutation 以 `vitest related` 判定；crapper 不解析 `.vue`，SFC 不評分、不 mutate |
| `py:*`    | audit, bench-compare, build, clean, complexity, crap, dead-code, deptree, format-check, format-fix, install, license-custom, lint-check, lint-fix, mutate, report, run, sast, test, typecheck, update | Python via uv＋ruff＋bandit＋pip-audit＋ty。`py:test` 在 `PY_RUNNER` 環境能 import pytest 時跑 pytest，否則跑標準庫 unittest（`PY_TEST_FRAMEWORK` 可指定），`--coverage` 寫 `coverage.xml`，`--bench`（pytest-benchmark）只限 pytest；`py:sast`（bandit）；`py:typecheck`（ty）；`py:dead-code`（vulture）；`py:complexity`（radon／xenon）；`py:deptree`（uv tree）；`py:license-custom`（pip-licenses）；`py:install` 有 `test` dependency group 時一併安裝。`py:crap`／`py:mutate` 同 `go:crap`／`go:mutate`，coverage 取自 coverage.py 跑的 `py:test` 測試（`coverage` 須在 test group），mutation 只跑 import 該模組的測試檔，找不到才跑整套 |
| `rust:*`  | test, lint, fmt-check, fmt-fix                                                                                                                                | 使用 consumer 自己的 Rust toolchain（`mise.toml` 或 `rust-toolchain.toml`），atom 不釘工具。`rust:test` 為 `cargo test --all-targets --locked`（`--pattern` 過濾測試名）；`rust:lint` 為 `cargo clippy --all-targets --locked -- -D warnings`；`rust:fmt-check`／`rust:fmt-fix` 為 `cargo fmt --all`（check 為唯讀）                                                                                                                                                                                                                                                                                                                                                                                       |
| `lua:*`   | test, lint, fmt-check, fmt-fix                                                                                                                                | Neovim Lua。`lua:test` 在 repo 有 `.busted` 時跑 busted（`--pattern` 過濾），否則跑 `nvim --clean --headless -l tests/run.lua`，兩者皆無即失敗；Neovim、busted 與 nlua 由 consumer 環境提供（Nix dev shell 或 luarocks）。`lua:lint` 為 selene（讀 repo 的 `selene.toml`）；`lua:fmt-check`／`lua:fmt-fix` 為 StyLua（讀 `stylua.toml` 與 `.styluaignore`）                                                                                                                                                                                                                                                                                                                                    |
| `nix:*`   | check, lint, fmt-check, fmt-fix                                                                                                                               | 使用 consumer 自己的 Nix 與 nixpkgs 工具。`nix:check` 為 `nix flake check --no-build`，並設 `accept-flake-config false`，flake 的 `nixConfig`（額外 substituter、trusted key）不會未經審閱就生效，`--all-systems` 檢查所有 system；`nix:lint` 以 deadnix 回報未使用的 binding 與參數；`nix:fmt-check`／`nix:fmt-fix` 以 nixfmt 處理所有 tracked `.nix` 檔                                                                                                                                                                                                                                                                                                                                       |
| `bats:*`  | test                                                                                                                                                          | 以 bats 遞迴執行 `tests/` 下（或指定路徑）的測試檔，`--filter` 以 regex 過濾測試名                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `sbom:*`  | source, enrich, trivy, grype                                                                                                                                  | Source CycloneDX SBOM 產生、ecosystem metadata 增強與 Trivy／Grype 漏洞掃描                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `gs:*`    | clone, update                                                                                                                                                 | Git submodules                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `doctor:*` | tools, go-vendor, go-replace, go-cgo, dotenv, docker, docker-network, path, submodules, node-deps, py-venv                                                   | `mise doctor project` 的唯讀探針（見「本機前置檢查」）；通過 exit 0，失敗 exit 非 0 並在 stderr 印出原因。`tools` 以 `mise ls --local --missing` 確認專案設定（含上層目錄與 `go.mod` 這類 idiomatic 版本檔，不含全域設定）要求的工具都已安裝；`go-vendor` 在 `go.mod` 有 `require` 卻缺 `vendor/modules.txt` 時失敗，其餘由 `go list -mod=vendor -m` 決定；`go-replace` 確認 `go.mod` 中的目錄 replace（右側不帶版本）目標有 `go.mod`；`go-cgo` 確認 `go env CC` 可執行（macOS 先確認 Command Line Tools）；`dotenv [file] [example]`、`path <path...>` 只確認存在、不讀內容；`docker` 確認 `docker info` 成功；`docker-network <name...>` 確認網路存在；`submodules` 確認沒有未初始化的 submodule；`node-deps` 確認 `node_modules/` 存在；`py-venv [dir]` 確認 `.venv/bin/python` 可執行，目錄有 `uv.lock` 時再以 `uv sync --check --frozen --offline --no-python-downloads --inexact` 確認 lockfile 預設群組的套件都已安裝（不建立、不修改環境，不連網；`--inexact` 容許 `py:install` 另裝的 test 群組），所以 `python.uv_venv_auto` 在 doctor 載入環境時建出的空 `.venv` 會判為失敗。Go atoms 設 `GOTOOLCHAIN=local`，不會下載 toolchain；讀取 `go.mod` 的 doctor atoms 經 `lib/go-mod` 以 awk 讀 `go mod edit -json`，不需 jq |
| `imp:*`   | check, gate, covers, run, verify, weakens, obligations, blast                                                                                                                                                 | Contract-first PR 流程。`imp:check` 以 `lib/imp-check.py` 檢查 `docs/contract/` 的 Contract 與 `.imp.toml`，印出 behavior 覆蓋率；PR 上（或 `--base <ref>`）以 base branch 的 `.imp.toml` 判定，PR 改到程式碼而它改的 Contract 沒列 `tests` 即失敗，需 caller 以 `fetch-depth: 0` checkout；`--json` 輸出 JSON。`imp:gate` 是開工前的關卡：以 `gh` 找出目前 branch 的 PR（工作區須乾淨且 HEAD 為 PR head，否則 exit 3），fetch base branch 跑 checker，再以 `lib/imp-approvals.py` 確認 approvals：足夠時 exit 0，不足時 exit 1 並在 stdout 印出 `{"approved", "required"}`，`gh` 呼叫失敗或 base branch 沒有 `.imp.toml` 時 exit 2。需要的 approvals 取 base branch `.imp.toml` 的 `approvals` 與其 pull_request ruleset 的較大值，PR 無法自行降低。只有 OWNER／MEMBER／COLLABORATOR 的非 bot review 計入。`covers` 的項目是檔案 glob，或 `<glob>::<名稱>`（sem 認得的函式、型別、常數；方法寫成 `src/a.rs::Store::load`，型別名不含寫在宣告之外的方法，如 Rust 的 `impl` 與 Go 的 receiver method；sem 認不得的名稱，如 Python 的模組常數，會在每次編輯該檔時都列出），`imp:check` 在名稱已不在檔內時報錯。`imp:covers <path>...` 以 JSON 列出 `covers` 涵蓋這些檔的 Contract；加 `--lines 10-12,40`（單一檔、以磁碟上的行號）時，只寫名稱的 Contract 要在這些行碰到該名稱或它列出的測試時才列出，由 sem（Ataraxy-Labs/sem）找位置，找不到就照列；收據仍比對整個檔；`imp:run <id>...` 依 `.imp.toml` `[[tests]]` 的 `run` 範本（`{file}`、`{name}`、`{name_re}`，皆已 shell quote）逐一跑該 Contract 的測試，每個指令逾時 `IMP_RUN_TIMEOUT` 秒（預設 300），全過時 stdout 印 `IMP-RUN-PASS <id>`，並把收據（跑之前被涵蓋檔與測試檔的 sha256）寫到 repo 外的 `~/.cache/imp/receipts/`；`imp:verify <id>...` 在 tests、指令或這些檔的內容變了之後判定收據失效，以 JSON 印出缺收據的 Contract 並 exit 1。收據只是跑過的紀錄，不是證明。`imp:weakens <path> <new_file>` 判斷對 Contract 或 `.imp.toml` 的修改是否放寬（刪 test 或 covers、改 id、加 owner、降 approvals、改 `[[tests]]`、加 `phase.ignore`、新內容無法解析），放寬時 exit 1 並以 JSON 列出原因；它不看內文。`imp:obligations` 列出目前 branch 相對 base（PR 上或 `--base <ref>`）在 `docs/contract/` 刪掉與新增的文字，只略過連續空行的數量（⏎ 標出可能有意義的換行；同一檔同時消失又新增的相同文字，代表搬了位置或只改換行），不判斷對錯、有改動也 exit 0，供合併前由人確認。`imp:blast <path>` 以 sem（Ataraxy-Labs/sem）列出 Contract `covers` 以外、會呼叫到它涵蓋的頂層 entity 的呼叫端（JSON）；sem 不看 dot 目錄，這類檔列為 `unseen`。consumer 不另存 checker |
| `meta:*`  | bump                                                                                                                                                          | `mise cache clear` + `mise install`，強制重抓 atom includes                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `mise:*`  | validate                                                                                                                                                      | 驗證 mise 目前載入的完整 task graph（循環、缺少 dependency、usage 等）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |

`lib/` 是 sourced helper，不是 task：

| Helper            | 用途                                                                                                                                                  |
| ----------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| `logs`            | 共用 log 函式（stderr、帶 level 前綴）                                                                                                                |
| `require-tool`    | `require_tool <binary>...`：`#MISE tools=` 宣告的工具不在 PATH 時，在 atom 開頭就失敗                                                                   |
| `ci-isolate`      | definition checks（`mise:validate`、`iac:shellcheck`、`iac:zizmor`）啟動外部命令前隔離 Git config 並移除 GitHub token env                                |
| `fetch-config`    | 解析共用設定檔（見「共用設定檔」）                                                                                                                    |
| `go-env`          | Go 測試／bench atoms 的預設值（見「Go atoms 之 env 覆寫」）                                                                                            |
| `go-mod`          | 把 `go.mod` 的 require／replace 轉成以 `\037` 分隔的列，供 doctor atoms 使用                                                                            |
| `go-version`      | ldflags 注入用的 `VERSION`／`COMMIT`／`BUILD_DATE`／`VERSION_PKG`                                                                                      |
| `go-workspace`    | 偵測 Go workspace 模式（`go env GOWORK`）並決定 `-mod=`：workspace 模式下為 `readonly`（go 指令在此拒絕 `vendor` 與 `mod`），`go:install` 此時略過 tidy／vendor |
| `py-env`          | Python atoms 的預設值（見「Python atoms 之 env 覆寫」）與 `py:test` 的 runner 選擇                                                                      |
| `registry-packs`  | 先抓 Semgrep registry 的 `p/<pack>`（JSON 回應只留 `rules`，YAML 原樣），供 `ci:semgrep`、`ci:meta-semgrep` 以本機檔加 `--no-rewrite-rule-ids` 掃描；registry 回應多出 `missed` 等欄位時 OpenGrep 會判整份設定無效 |
| `quality-tools`   | `*:crap`／`*:mutate` 的 crapper 與 mutator commit pin（經 `uvx` 執行）、PR base ref 解析                                                                |
| `imp-check.py`    | Contract checker（`imp:check`、`imp:gate` 執行）；只用標準庫，consumer 不另存一份                                                                       |
| `imp-approvals.py` | `imp:gate` 的 approvals 判定與 approve 後的 Contract diff                                                                                             |
| `imp-weakens.py`  | `imp:weakens`：判斷 Contract 或 `.imp.toml` 的修改是否放寬                                                                                              |
| `imp-obligations.py` | `imp:obligations`：列出 branch 改動的 Contract 文字                                                                                                     |
| `imp-receipt.py`  | `imp:covers`、`imp:run`、`imp:verify`：Contract 涵蓋查詢、跑測試並記收據、驗收據                                                                        |
| `imp-blast.py`    | `imp:blast`：以 sem 找出 Contract `covers` 以外、呼叫到它涵蓋程式的呼叫端                                                                                |

### 本機前置檢查（`mise doctor project`）

`mise doctor project` 執行 `mise.toml` 宣告的 `[doctor.checks.<name>]`，一次列出本機開發還缺什麼。`[doctor]` 不能放進設定層級的 `include`（mise 回 `` `doctor` is not supported in a config include ``），所以檢查宣告在 consumer 自己的 `mise.toml`，`run` 呼叫 atom，判斷邏輯集中在 atom：

```toml
[doctor.checks.tools]
run = "mise run --quiet --skip-tools doctor:tools"
hint = "mise install"
timeout = "60s"

[doctor.checks.go-vendor]
run = "mise run --quiet --skip-tools doctor:go-vendor"
depends = ["tools"]
hint = "mise run go:install"
timeout = "60s"
```

- `--skip-tools` 讓 doctor 不安裝任何東西：已安裝的工具照常放上 PATH，缺的工具不會在別的檢查裡以安裝失敗出現，而是由 `tools` 檢查以自己的名字回報一次。會執行專案工具的檢查（Go 類，以及會執行 uv 的 `py-venv`）depends `tools`，缺工具時顯示 BLOCKED；只用 bash、git、docker 的檢查不 depends。doctor atoms 因此不宣告 `#MISE tools`。
- 每個檢查都設 `timeout`（mise 預設 10s，`[doctor]` 層沒有共用的 timeout 鍵）。atom 快取是冷的時候（例如 `meta:bump` 之後），每個檢查內層的 `mise run` 會同時 clone 一份 meta include，慢速網路上 10s 不夠；60s 仍會擋下卡住的探針，例如沒有回應的 Docker daemon。
- `description`、`run`、`hint` 經 Tera 渲染，可用 `{{ vars.x }}`；`run` 內不能直接寫 Go template 的 `{{ }}`。
- mise 會丟棄檢查的輸出，報告只顯示 PASS／FAIL／BLOCKED、exit status 與 `hint`。要看失敗原因，直接執行 atom，例如 `mise run doctor:go-vendor`。
- `depends` 指向的檢查沒通過時，該檢查顯示 BLOCKED，不執行，也不顯示 `hint`。
- 檢查只看狀態：不讀 `.env`、token 或憑證檔的內容，不連網，不做登入或認證診斷。
- Agent 的 sandbox 若拒絕存取 `.env` 或 Docker socket，對應檢查會判為失敗，所以 `mise doctor project` 由開發者自己在終端機執行。

### Go atoms 之 env 覆寫

`go:test`／`go:report` 等透過 `lib/go-env` 自動偵測：

| Env var               | Default                                                               | 用途                                                                                                                       |
| --------------------- | --------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `GO_TEST_TAGS`        | `test`                                                                | `go:test`／`go:bench-compare` 的 `-tags=`；`go:api-fix` 第二輪 `go fix` 帶入；`go:dead-code` 僅 `--whole-program` 時帶入   |
| `GO_TEST_PATHS`       | `./test/...`（`test/` 存在時）／`./...`                               | 測試目標 paths                                                                                                             |
| `GO_TEST_MOD`         | `readonly`（Go workspace 模式）／`vendor`（`vendor/` 存在時）／`mod`  | `-mod=` 模式，由 `lib/go-workspace` 決定                                                                                   |
| `GO_COVERPKG`         | `<go.mod module>/internal/...`（`internal/` 存在時）／空              | `-coverpkg=` 範圍                                                                                                          |
| `CGO_ENABLED`         | `1`                                                                   | race detector 須 cgo                                                                                                       |
| `GO_TEST_CGO_ENABLED` | 空                                                                    | 有設定時覆寫 `CGO_ENABLED`，只作用於 source `lib/go-env` 的 atom（`go:test`、`go:crap`、`go:mutate` 等）；給建置關 cgo、但測試 package 連結 cgo-only 依賴的 repo |

`go:report` 額外讀 `go.mod` module path 解析 component（支援短 module 名與 `github.com/<owner>/<repo>` 形式）。

### Go workspace（`go.work`）跨 repo 開發

同時修改 Go library 與其下游 repo 時，用 Go workspace 讓下游直接編譯本機的 library，不改任何 `go.mod`（不寫 `replace`），也不 commit `go.work`。CI 不使用 `go.work`。

**1. 建立並啟用（每個 shell 一次）**

```bash
export GO_WORKSPACE_ROOT="$HOME/src"                        # 放各 repo clone 的根目錄（子目錄結構不限）
cd "$GO_WORKSPACE_ROOT/<任一下游 repo>"
mise run go:workspace                                       # 寫出 $GO_WORKSPACE_ROOT/.go-workspace/go.work
export GOWORK="$GO_WORKSPACE_ROOT/.go-workspace/go.work"   # 必須是絕對路徑
```

- `go:workspace` 掃描 root 底下的 `go.mod`（略過 `vendor`、`.git`、`.worktree` 等），只納入「require 另一個本機 module」的 module 及被它 require 的 module；與其他本機 module 無相依的 module 不納入。同一 module path 出現多次時取排序第一個，`--use <dir>`（可重複）改用指定目錄（例如 library 的 worktree）；`--out <file>` 換輸出位置。
- 找不到 `go:workspace` 時先 `mise run meta:bump`。clone 新 repo 或換 worktree 後重跑一次。

**2. 開發（`GOWORK` 已設定）**

- 直接改 library checkout，下游的 build／test 立即用到，不需 `go get` 或 vendor。
- 下游照常執行自己的 build／test task 與 `go generate ./...`。採用 `lib/go-workspace` 預設值的 Go atoms 會用 `-mod=readonly`，`go:install` 略過 tidy／vendor。repo 自己的覆寫不會被改寫：`EXTRA_BUILD_FLAGS`、`.air.toml`、明確設定的 `GO_TEST_MOD` 或 task 內的 `go` 指令若寫死 `-mod=mod`／`-mod=vendor`，在 workspace 模式會失敗，請改為不指定 `-mod`（或依 `GOWORK` 選值）。依賴改從 module cache 讀（不讀 `vendor/`），首次需能連到 proxy.golang.org。

**3. 收尾：開 PR 前關掉 workspace**

1. library 先開 PR 並合併，記下合併後的 commit SHA。
2. 每個下游 repo：

   ```bash
   export GOWORK=off                                   # 或 unset GOWORK
   go get github.com/<owner>/<library>@<commit SHA>
   mise run go:install                                 # tidy + vendor
   git add go.mod go.sum
   ```

   再跑一次與 CI 相同的檢查。
3. 合併順序：library → 下游。

**規則與常見錯誤**

- 不 commit `replace` 或 `go.work`。`go.work` 一律放在各 module 的上層目錄之外，只透過 `GOWORK` 生效：go 指令會從工作目錄往上找 `go.work`，放在 root 會讓底下所有 module 進入 workspace 模式，未列入的 module 因此編不過；`--out` 指到這種位置會被拒絕。
- workspace 讓所有成員共用一份依賴版本清單，結果可能與各 repo 單獨建置不同；以 `GOWORK=off` 的結果為準。
- `-mod may only be set to readonly or vendor when in workspace mode`：某處寫死了 `-mod=mod`／`-mod=vendor`，改為不指定 `-mod`，或該指令前加 `GOWORK=off`。
- `'go mod vendor' cannot be run in workspace mode`：該步驟改以 `GOWORK=off` 執行。
- `no scan root`：設定 `GO_WORKSPACE_ROOT` 或傳 `--root <dir>`。

### Python atoms 之 env 覆寫

`py:*` 透過 `lib/py-env`：`PY_RUNNER`（`pyproject.toml` 宣告 `test` dependency group 時預設 `uv run --group test`，否則 `uv run`）、`PY_TEST_PATHS`、`PY_TEST_FRAMEWORK`（`pytest` 或 `unittest`）、`PY_LINT_PATHS`、`PY_BANDIT_PATHS`、`PY_BANDIT_EXCLUDE`、`PY_COVERAGE_FILE`。

### Transient 檔 — gitignore 建議

Atoms 會在 repo 根產生 transient 檔。`go:clean`／`node:clean`／`py:clean` 會清掉以下檔案，建議直接列入 `.gitignore`：

```gitignore
# Go
coverage.out
coverage.html
coverage.md
bench-*.txt
bin/

# Node
dist/
build/
.next/
.turbo/
.vite/
coverage/
.eslintcache
bench-*.json

# Python
.pytest_cache/
.ruff_cache/
.mypy_cache/
.coverage
coverage.xml
htmlcov/
sbom.json
sbom-py.json
__pycache__/
.benchmarks/
.venv/

# SBOM
enriched-source.cdx.json
sbom-source.cdx.json
```

---

## Workflows

Inputs、secrets、outputs 與預設值以各 workflow 開頭的 `workflow_call` 宣告為準。

### `mise-task.yml` — reusable mise task runner（核心）

封裝 `actions/checkout`、`jdx/mise-action`、job-local Git config、atom 執行、step summary 與 enforce。Action 版本集中釘在此檔，consumer 不必各自釘。

| Input               | Type    | Default             | 用途                                                                                         |
| ------------------- | ------- | ------------------- | -------------------------------------------------------------------------------------------- |
| `task`              | string  | required            | mise atom 名稱與參數（例如 `go:lint-check`、`ci:semgrep golang`）                             |
| `name`              | string  | task                | GitHub job summary 的顯示名稱                                                                |
| `runs_on`           | string  | `'"ubuntu-latest"'` | runner（JSON 經 `fromJSON()` 解析）                                                          |
| `fetch-depth`       | number  | `1`                 | git fetch depth（比對 base branch 的 atom 需 `0`）                                           |
| `pull_request_only` | boolean | `false`             | 只在 `pull_request` 事件執行，其他事件整個 job skip（PR gate 專用，push 時的結果由其他 workflow 提供） |

每個 job 結尾自動把 `## <name>` 區塊寫入 step summary，含 ✅／❌ 狀態；只有 task 實際執行時才附上 job-local output 的最後 300 行，skipped／cancelled 則明示未擷取輸出，不讀取 runner 殘留檔。有根目錄 `go.sum` 時，job 以 Actions cache 保存 Go build 與 module cache（不含 `mod/cache/vcs`）。

### Release 與 SBOM

| Workflow            | 用途                                                                                                                                                                                                                       |
| ------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `go-release.yml`    | Go binary 跨平台建置，以 cosign keyless 簽 `checksums.txt`，`attest`（預設開）產生 SLSA build provenance，選用 quill 簽章與 macOS notarize（`quill_*` secrets）；jobs：`prepare` → `build`（matrix）→ `release`                |
| `image-release.yml` | 建置並推送 image 至 `ghcr.io/charliie-dev`，含 BuildKit SBOM、SLSA provenance、Sigstore attestation 與 cosign 簽章；layer 壓縮預設 snapshot→zstd、release→gzip（`compression` 可覆寫）；`dhi_login: true` 時以 `dhi_username`／`dhi_token` 登入 dhi.io |
| `sbom-source.yml`   | Source CycloneDX SBOM（anchore/sbom-action）＋ parlay 增強 ＋ Trivy／Grype 漏洞掃描 → release 模式上傳至 GitHub Release，snapshot 模式留 workflow artifact                                                                   |
| `sbom-image.yml`    | Container image CycloneDX SBOM ＋ parlay 增強 ＋ Trivy／Grype 漏洞掃描 → GitHub Release 與 Security tab                                                                                                                      |

### CodeQL

| Workflow              | 用途                                                                                                                                                                                                   |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `codeql-reusable.yml` | CodeQL Advanced 分析。Inputs：`matrix-include`（`{language, build-mode}` 的 JSON array，例如 `[{"language":"actions","build-mode":"none"},{"language":"go","build-mode":"manual"}]`）、`go-cgo-enabled`、`submodules`（以 `github.token` 抓取，須為 public 或同 repo）、`runs_on` |
| `codeql.yml`          | 本 repo 自己的 CodeQL，只掃 `actions` 語言（workflow YAML）                                                                                                                                             |

### Security 與 supply chain

| Workflow                         | 用途                                                                                                                                                                                                                                                                                                                                       |
| -------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `security-sarif.yml`             | Gate-only scanners（gosec、govulncheck、semgrep、trivy config、hadolint），各自上傳獨立的 code-scanning SARIF category；預設 informational，可選擇讓 gosec fail closed                                                                                                                                                                      |
| `dependency-review.yml`          | PR 時以 `dependency-review-action` 掃 GitHub dependency graph；引入帶已知漏洞（≥ `fail_on_severity`，預設 `high`）或禁用授權（`deny_licenses` 預設為授權政策）的相依時**擋 PR**；須由 `pull_request` 或 `pull_request_target` 觸發的 workflow 呼叫                                                                                          |
| `scorecard.yml`                  | OpenSSF Scorecard，過濾 posture 噪音後將 SARIF 上傳至 code scanning（`category: scorecard`，non-blocking）；`publish_results: false` 寫死，`publish` input 只為相容而保留。預設用 `github.token`；選用 secret `scorecard_token`（只限 calling repo、Administration／Contents／Metadata: Read 的 fine-grained PAT）才能替 Branch-Protection 評分 |
| `mise-audit.yml`                 | `mise audit --no-global` 以 OSV.dev 檢查 caller mise 設定要的工具版本。`upload_sarif: true`（預設）上傳 code scanning（`category: mise-audit`），finding 不讓 run 失敗；private repo 沒有 code scanning 時設 `false`，finding 寫進 job summary 並讓 job 失敗。audit 本身跑不起來時一律失敗。caller job 須給 `contents: read` 與 `security-events: write`（upload job 被跳過時仍會在啟動時檢查）；inputs：`mise_version`、`disable_tools`、`timeout_minutes` |
| `go-dependency-submission.yml`   | 送 Go 相依圖至 Dependency Submission API；inputs：`go_mod_path`、`go_build_target`                                                                                                                                                                                                                                                         |
| `node-dependency-submission.yml` | 送 npm production 相依圖（含 optional、peer 與 transitive，排除 dev-only）。專案根目錄須恰有一個 nub lockfile：`nub.lock`（pnpm lockfile v9，GitHub dependency graph 不讀）或 `pnpm-lock.yaml`；npm、Yarn、Bun 的 lockfile 一律拒絕。以 nub 做 frozen、不跑 scripts 的安裝，`nub list --prod` 與 `nub licenses --prod` 兩份清單必須一致，Syft 提供套件證據，保留非 npm 與第一方 workflow findings，封存校正後的 SPDX；inputs：`working_directory`、`nub_version`、`node_version`。只接受 `push`／`schedule`／`workflow_dispatch` 觸發，其他事件（含 PR）在 checkout 前即失敗 |

`security-sarif.yml` 的 `run_gosec`／`run_govulncheck` 在 `run_go` 開啟時分別選擇 Go scanner，三者預設皆為 `true`；`run_go: false` 是總開關。`gosec_on_pull_request` 預設 `true`；設為 `false` 時 gosec（含 blocking 模式）只在非 `pull_request` 事件執行，搭配 consumer `ci.yml` 中 `pull_request_only: true` 的 `go:sast`，讓每個事件只跑一次 gosec：PR 由 `go:sast` 擋，push 上傳 SARIF。`gosec_blocking` 預設為 `false`，只有 `run_go && run_gosec && gosec_blocking` 才會讓 gosec fail closed，涵蓋 vendor 準備、gosec 安裝、gosec finding 或執行失敗、本機 SARIF 結構預檢、job-local Go scan state 清理、SARIF upload（包含 `wait-for-processing: true` 回報 terminal `failed`）及 artifact 清理。upload polling API error 或 timeout 只會 warning；govulncheck、semgrep、trivy config、hadolint 仍是 informational。caller 設定錯誤或安全檢查（例如不合法的 `scan_path`）仍可獨立讓 workflow 失敗，因此不可將整支 workflow 視為永不失敗。Go scanners 預設以 caller 根目錄 `go.mod` 宣告的 toolchain 執行，`go_version` 可覆寫。

本機 `go:sast` atom 維持 blocking。`go:sast` 與 `security-sarif.yml` 都執行 mise 依 `github:securego/gosec` pin 安裝的 gosec release binary：atom 以 `#MISE tools=` header 釘版；workflow 在 `RUNNER_TEMP` 下的 job 私有 mise root 寫入只含 gosec 的 `mise.toml` 再安裝，不讀 caller 的 mise 設定，並於 `always()` 清除。本 repo 的 `renovate.json` 有一個 custom manager 同步更新這兩處 pin。release binary 以建置該 release 的 Go 版本之 `go/types` 做型別檢查，因此 consumer 的 `go.mod` 宣告更新的 Go 語言版本後，在 gosec 發布以該版 Go 建置的 release 之前，每個 package 都會報錯。`go:sast` 用 `-terse` 而非 `-quiet`（`-quiet` 在沒有 finding 時會在計入載入錯誤前以 exit 0 結束），blocking 模式的 `security-sarif.yml` 不帶 `-no-fail`，所以這種情況會失敗而不是假綠燈；informational 模式只會在 log 留下錯誤。

### 本 repo 自己的 workflows

| Workflow                     | 用途                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| ---------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ci.yml`                     | 本 repo 的 CI（見下方）                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| `codeql.yml`                 | 見「CodeQL」                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| `self-supply-chain.yml`      | 以本 repo 的 `scorecard.yml` 評分自己（傳入 repo secret `SCORECARD_TOKEN`），並以 `mise-audit.yml` 檢查本 repo `mise.toml` 的工具版本；沒有 dependency-submission job，因為本 repo 沒有編譯語言的 manifest                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `self-dependency-review.yml` | 本 repo 的 PR-time dependency review，透過 `dependency-review.yml`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `license-inventory.yml`      | 每週（與 `workflow_dispatch`）以 `github.token` 讀取 charliie-dev 所有 public、非 archived、非 fork repo 的 dependency graph SBOM，以 `dependency-review.yml` 的 `deny_licenses` 預設值加上 `INVENTORY_ONLY_DENY` 檢查既有相依（`.github/scripts/license-inventory.py`）；有命中或有 repo 讀不到 SBOM 時開立或更新本 repo 的 issue，兩者皆無時關閉該 issue                                                                                                                                                                                                                                                                                                  |
| `lib-dead-code.yml`          | 每週（與 `workflow_dispatch`）clone charliie-dev 所有 public、非 archived、非 fork 且有根目錄 `go.mod` 的 repo（`dev` branch，沒有時用預設分支），把 library module 與 require 它們的 module 組成 `go.work`，逐個 consumer 跑 deadcode（production 與 `-test` 各一次），列出沒有任何 consumer 走得到的 library 函式與 package（`.github/scripts/lib-dead-code.py`）。Library 清單來自 dispatch input `libs`，或 repo 變數 `LIB_DEAD_CODE_LIBS`（逗號分隔的 Go module path）；兩者皆空時不分析、不動 issue。有結果或有 build 載入失敗時開立或更新本 repo 的 issue，兩者皆無時關閉。只回報，不擋 PR |
| `mise-tools-image.yml`       | 手動（`workflow_dispatch`）建置並推送 public image `ghcr.io/charliie-dev/mise-tools`，僅 linux/amd64：以 `mise oci build` 打包 mise 本體、`atoms` input 指定之 atom（逗號分隔，空值為全部 atom）的 `#MISE tools=` pin 聯集（由 `.github/scripts/mise-tools-toml.py` 產生；同一工具在不同 atom 釘不同版本即失敗，指定不存在的 atom 也失敗；不追蹤 `#MISE depends=`，須一併列出被相依的 atom，例如 `sbom:grype` 需加上 `sbom:enrich,sbom:source`）與 `go_version` input 指定的 Go toolchain。base image 是 `Build image` step 的 `--from` 值，必須帶 git 與 CA 憑證。推送到可變的 `tag` input（預設 `experiment`），並以 Docker Buildx 確認遠端 manifest digest 與本地 layout 一致；job summary 與 output 的 digest 才是不可變的引用，consumer 應釘 `ghcr.io/charliie-dev/mise-tools@<digest>`。每個推送的 digest 都有 build provenance attestation（存於本 repo 的 attestations）；以 `gh attestation verify oci://<image>@<digest> --repo charliie-dev/meta --signer-workflow charliie-dev/meta/.github/workflows/mise-tools-image.yml` 確認 image 由本 workflow 建出 |

`ci.yml` 的 jobs：

- Matrix check（經 `mise-task.yml`）：`Actionlint`、`Mise Tasks`、`ShellCheck`。ShellCheck 由 Git index 動態枚舉所有 tracked task／helper 與 scanner wrapper，只接受 stage 0、mode 100644／100755 的 regular non-symlink blob，並以 Bash／warning threshold 檢查。`iac:zizmor`、`iac:trivy` 與 `ci:meta-semgrep` 由本機 `mise run all` 涵蓋。
- `Secret Scan`（`ci:betterleaks`，每個 PR）與 `Deep Secret Scan`（`ci:trufflehog`，只在 base 為 `main` 或 `release/**` 的 PR）。
- `Zizmor Action`：official action 與 Zizmor 對應的 reviewed image digest（版本以 `ci.yml` 為準）、`online-audits: false`、high threshold，不啟用 Advanced Security、SARIF 或 annotations。Action 拿到的是公開、無權限、非 credential 的 `offline-placeholder`，不會提供 GitHub credential；checkout 用 job 的 `contents: read` token 並設 `persist-credentials: false`。它不是完整離線或 network-isolated：container 仍可能有 residual egress，raw CLI output 也會留在無 secrets 的 job log。
- `Grype Path (high, fixed)`：`anchore/scan-action` 與 Grype（版本以 `ci.yml` 為準），nested exact-SHA checkout、trusted mode-0600 config、`only-fixed` High／Critical blocking policy、無 cache／SARIF／upload。DB／tool download 或掃描失敗 fail closed；summary 只保留 sanitized counts／metadata，config／index／JSON cleanup 失敗亦 blocking。Medium 與 unfixed findings 刻意不在此 gate。
- `GitHub Actions Scanner (experimental)`：固定 Snyk Labs signed commit 與 lock digest（值以 `.github/scripts/github-actions-scanner.sh` 的 `SCANNER_SHA`／`SCANNER_LOCK_SHA256` 為準，且必須與 `ci.yml` 的 checkout `ref` 及 `Verify scanner source` step 的 `expected_sha`／`expected_lock` 同步），tokenless `npm ci --ignore-scripts` 後只跑 wrapper `RULES` 列出的 production rules。finding 與任何 network／rule／output failure 都是 informational，後者標成 `incomplete`，永不偽裝成 `clean`。只有非 Dependabot 的 push／`workflow_dispatch`，或同 repo、非 Dependabot user 且 association 為 OWNER／MEMBER／COLLABORATOR 的 PR，才把 current-repo read token 限定給 Node scanner child；其餘一律 tokenless `incomplete`。Raw scanner output／token 不會進 summary；source／cache／results cleanup 失敗 blocking。scanner commit 只能人工審閱更新，Renovate 不管。
- `Node Submission Tests`：以 workflow 預設的 node／nub／Syft 版本執行 `.github/tests/test_node_dependency_submission.py`。

---

## 共用設定檔（`configs/`）

`lib/fetch-config` 依序解析每個檔案：repo 根目錄有同名檔時直接使用（不抓、不刪）；否則以 `curl` 從 `META_CONFIG_BASE`（預設 `https://raw.githubusercontent.com/charliie-dev/meta/main/configs`）重試抓取，atom 結束時刪除；仍失敗就直接報錯，不會退回工具內建預設。fork 本 repo 時以 `META_CONFIG_BASE` 指向自己的 raw URL。

| 檔案                                   | 用途                                  | 由哪些 atom 拉取                       |
| -------------------------------------- | ------------------------------------- | -------------------------------------- |
| `eslint.config.js`                     | ESLint flat config + security plugin  | `node:lint-check`、`node:lint-fix`     |
| `.prettierrc.json` + `.prettierignore` | Prettier                              | `node:format-check`、`node:format-fix` |
| `.oxfmtrc.json`                        | Oxfmt（Oxc formatter）                | `node:oxfmt-check`、`node:oxfmt-fix`   |

`configs/renovate.json` 是 consumer 端 `renovate.json` 的範例，不由 atom 拉取。

atom 中斷時抓下來的設定檔可能殘留，下一次會被當成 repo-local 檔；若 repo 不自備這些檔案，可一併列入 `.gitignore`。

刻意不共享的設定：

- `.golangci.yml`：各 Go repo 自己 commit，須含 `gofumpt.module-path: <module>`（golangci-lint 自動推導對無 `.` 的模組名會誤判 stdlib，致 gci↔gofumpt import 互相 false positive）。`go:lint-check`／`go:lint-fix` 直接讀 repo 自己的檔。
- vitest／knip 設定：entries、ignores、setup files 本質上依 repo 而定。使用 vitest 的 repo 自己 commit `vitest.config.*` 或 `vite.config.*`，knip 用 knip 自動發現的設定檔或 `package.json` 的頂層 `knip` 欄位；`node:test`（vitest 時）、`node:bench-compare`、`node:knip` 缺檔即報錯，不以工具預設值執行。

---

## Renovate

`renovate-preset.json`（timezone `Asia/Taipei`、`schedule` 週一整天、不限每小時 PR 數、`lockFileMaintenance` 同樣排在週一整天（預設不啟用，需要的 repo 在自家 `renovate.json` 開啟）、`minimumReleaseAge` 3 天；minor／patch／pin／digest 在 status checks 通過後由 Renovate automerge，0.x 的 minor 與 major 一律人工審；caller 釘 `charliie-dev/meta` reusable workflow 的 `@<sha> # main` 由「meta reusable workflows」群組在 meta main 一動就開 PR（無 release-age 等待、不受週一排程限制），status checks 通過後 automerge）以 native managers（`github-actions`、`gomod`、`dockerfile`、`mise` 等）為主，另加 regex customManagers 處理 native manager 辨識不到的釘版（清單以 `renovate-preset.json` 為準）：

- `air-verse/air`：dev compose（`compose.ya?ml`／`deploy/compose.*.ya?ml`）內的 `go install github.com/air-verse/air@vX`
- `.mise/tasks/*` header 內的 `"aqua:<pkg>"="<ver>"`／`"github:<pkg>"="<ver>"`（只配對數字開頭的版本，`="latest"` 不動）
- `.mise/tasks/*` header 內的 `nub="<ver>"`（對應 `nubjs/nub`）與其旁的 `node="<ver>"`
- `.github/workflows/*.yml` 行首的 `*_version: "x.y.z"` 且帶行尾 `# renovate: datasource=<ds> depName=<dep>` marker（傳給 reusable workflow 的 toolchain input；regex manager 看不懂 YAML 結構，只認有 marker 的行，marker 不可寫在 `run: |` 等 block scalar 內）
- `go.work` 的 `toolchain goX.Y.Z` 行（抽成 `go`，進 `go toolchain` 群組；`go` 指令不動）
- `hk.pkl` 的 `Config.pkl`（`amends`）／`Builtins.pkl`（`import`）`package://` pin；兩個 URL 必須同版，release tag 與 `hk@` 版本一起更新（放在 preset 是因為 consumer 直接複製 `hk.pkl`）

go／python／node toolchain 各有 lockstep 群組，讓 `mise.toml`、版本檔、builder image 與 setup-* 的同一版本變更開成一個 PR。Dockerfile 與 compose 的 image 會 pin digest；`github-actions` 刻意不 pin digest，讓 `charliie-dev/meta/...@main` reusable 照常可用。

gomod 更新後的 `go mod tidy` 放在獨立 preset `renovate-gomod-tidy.json`，由 `renovate-preset.json` 的 `extends` 引入。`postUpdateOptions` 是可合併的陣列，consumer 的 packageRule 只能追加、拿不掉 `gomodTidy`；`go.mod` 沒有 Go package 的 consumer（Hugo module）要在自家 `renovate.json` 加 `"ignorePresets": ["github>charliie-dev/meta:renovate-gomod-tidy"]`，否則 tidy 看不到 Hugo 的 import，會刪掉主題的 require 與 `go.sum` 紀錄。

只存在於本 repo 的釘版（workflow 內以 `go install …@vX` 釘版的工具、gosec 的 `github:securego/gosec` pin（帶 `v` 前綴，preset 的 task-header manager 不比對）、各 workflow 的 `jdx/mise-action` `version:`、`node-dependency-submission.yml` 的 `nub_version`／`node_version` 預設值、ShellCheck、Zizmor、Grype 等）由本 repo 自己的 `renovate.json` 的 custom managers 追蹤。其 package rules 將 Zizmor action＋CLI 與 `ci.yml` 的 Anchore action＋Grype 各自分組：前者禁止 automerge；後者與 ShellCheck 的 minor／patch（含 0.x）在 status checks 通過後 automerge，因為必要檢查會以新版本執行它們。SBOM workflow 的 Anchore action 另成一組、禁止 automerge，因為本 repo 的 PR 不會執行它們。Snyk Labs scanner commit 刻意沒有 manager。

---

## 本機 git hooks（hk）

本 repo 以 [hk](https://hk.jdx.dev/) 管理本機 git hooks，設定在根目錄 `hk.pkl`：commit 階段跑只看 staged 檔的本機檢查（CI 不重跑這些），push 階段跑完整的本機驗證閘門：

| hook         | 內容                                                                                                                                                                                                        |
| ------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `pre-commit` | `betterleaks` 掃 staged 檔（`ci:betterleaks` 掃的是 PR 的 base..HEAD，兩者互補）；staged 檔含 mise 設定檔時觸發 `mise fmt --check`（該指令不帶檔案參數，檢查的是這裡載入的所有 mise 設定檔，不限 staged） |
| `commit-msg` | Conventional Commits 格式                                                                                                                                                                                   |
| `pre-push`   | `mise run all`（`mise:validate`、`iac:arbitre`、`iac:shellcheck`、`iac:zizmor`、`iac:trivy`、`ci:meta-semgrep`，皆為唯讀）                                                                                |

每台開發機安裝一次（Git ≥ 2.54）：

```sh
mise use -g hk            # 或任何讓 hk 在 PATH 上的方式
hk install --global --mise
```

全域 launcher 走 `mise x`；hk 會從 repo 目錄一路向父目錄尋找 project config（`hk.local.pkl`／`hk.pkl` 及其 `.config/` 變體），repo 與所有父目錄都沒有時才略過；`HK=0 git commit` 可單次跳過。反過來說，全域安裝後**任何**在這條搜尋路徑上找得到 `hk.pkl` 的 repo（包括剛 clone、尚未審閱的外部 repo）在 commit／push 時都會以你的權限執行其中的指令；hk 沒有 `mise trust`／`direnv allow` 那樣的信任閘門。在不信任的 repo 內停用：

```sh
for e in pre-commit commit-msg pre-push prepare-commit-msg; do
  git config --local hook.hk-$e.enabled false
done
```

或不加 `--global`，只在信任的 repo 內執行 `hk install --mise`。

個人覆寫寫在 `hk.local.pkl`（已 gitignore）。hk 只選用一個設定檔（`hk.local.pkl` 優先於 `hk.pkl`，不會合併），所以該檔第一行必須是 `amends "./hk.pkl"`，否則共用 hooks 會整組消失。

Consumer repo 要套用時：

1. 複製 `hk.pkl`
2. 在自家 `mise.toml` 的 `[tools]` 加上 `betterleaks`（版本見本 repo `mise.toml`）：hk builtin 只呼叫工具、不會安裝
3. 把 `pre-push` 改成自家的驗證 facade

---

## 相關文件

- [GitHub: Reusing Workflows](https://docs.github.com/en/actions/learn-github-actions/reusing-workflows)
- [mise: Tasks](https://mise.jdx.dev/tasks/)
