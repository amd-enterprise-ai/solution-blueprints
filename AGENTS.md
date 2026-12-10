<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Agent Instructions

Instructions for AI coding agents (Copilot, Claude Code, Codex, Cursor, ...) working in this repository. This is the
single source of truth for the repository's rules; humans should read [CONTRIBUTING.md](CONTRIBUTING.md), which has
the detail behind these rules. Copilot code review applies these rules too, plus the review-only checks in
[.github/copilot-instructions.md](.github/copilot-instructions.md#pr-review-guidelines). Don't repeat rules from this
file there.

## Repository Layout

- `aimcharts/` — reusable AIM Helm subcharts (`aimchart-llm`, `aimchart-embedding`, ...).
- `solution-blueprints/` — complete applications, one Helm chart each (`aimsb-<name>`). `_scaffold/` is the template.
- `platform-blueprints/` — single-machine, non-Helm deployments. The Helm rules and skills below do not apply.
- `infra-blueprints/` — Ansible deployments that prepare a cluster for Solution Blueprints. The Helm rules and skills
  below do not apply.
- `utils/` — generators, CI checks and their tests (`utils/tests/`).
- `tests/` — Robot Framework integration tests, one folder per blueprint.

## Skills

Use the skills in [.github/skills/](.github/skills/) instead of improvising these workflows. Add and edit skills only
there. `.claude/skills` is a symlink to it; never create files in `.claude/skills` directly.

- `solution-blueprints-create` — scaffold a new blueprint (`utils/new-blueprint.py`). Never hand-copy a blueprint.
- `solution-blueprints-test` — write or review helm-unittest suites.
- `solution-blueprints-review` — review a blueprint or PR.
- `solution-blueprints-update-models` — change bundled LLM/VLM defaults.
- `solution-blueprints-deploy-beacon` — deploy and test a chart on a Beacon GPU lease.

## Commands

Run the smallest check that covers your change.

| Purpose | Command |
|---|---|
| Lint, format, copyright, licenses | `pre-commit run --files <changed files>` (hooks fix files in place; review and re-stage them) |
| Vendor chart dependencies | `utils/build-chart-dependencies.sh solution-blueprints/<name>` |
| Render a chart | `helm template <release> solution-blueprints/<name>` |
| Chart unit tests | `utils/helm-unittest.sh solution-blueprints/<name>` |
| Container requests/limits | `python3 utils/check-container-resources.py solution-blueprints/<name>` |
| `utils/` tests | `python3 -m unittest discover -s utils/tests` |
| Integration tests (needs a cluster) | `tests/run-blueprint-startup-tests.sh <name>` |

The integration-test runner deploys the latest **published** chart (release candidate by default; `--version-strategy`
or `--chart-version` pick another), not your local changes, and needs a registry login (see CONTRIBUTING.md). To test a
local chart on a GPU cluster, use the `solution-blueprints-deploy-beacon` skill.

## Rules

- **Never `helm install`** — in commands or docs. Deploy with `helm template <name> <chart> | kubectl apply -f -`.
- **No hard-coded secrets.** Supply credentials via Kubernetes Secret references (`existingSecret`,
  `apiKeySecretRef`) and `fail` in templates when a required secret is empty.
- **Copyright header** (AMD + `SPDX-License-Identifier: MIT`) on every new source and docs file. The `copyright-check`
  pre-commit hook adds it automatically.
- **Reuse `aimcharts/`** (e.g. `aimchart-llm` with its URL helper) instead of writing LLM/embedding deployments.
- **Support `existingService`** so users can point a blueprint at an already deployed AIM.
- **UI:** Solution Blueprint web UIs must be React (see `solution-blueprints/agentic-rag`)
  and reuse colors/styles from `solution-blueprints/_scaffold/branding/`.
- **Resource names** use `{{ include "release.fullname" . }}-<resource-type>`. When the slug is too long to fit
  Kubernetes' 63-character name limit, the full name may use a short form of it that keeps the `aimsb-` prefix and the
  release name (e.g. `aimsb-cda-<release>`).
- **Every container and init container** sets `cpu` and `memory` `requests` and `limits`, configurable in `values.yaml`;
  namespaces with a ResourceQuota reject the pod otherwise. Never add entries to `pending_remediation` in
  `utils/container-resources.yaml`; when you fix a listed container, delete its entry.
- **Pin dependencies:** Python packages with `==` in a `requirements.txt` (Dockerfiles use `pip install -r`), and
  base images to an immutable tag or digest, never `latest`.
- **Licenses:** keep the blueprint's `licenses.yaml` in sync with the Third-Party Components table in its docs.
- **`Chart.yaml`:** semver `major.minor.patch` version (validated by `utils/helm-semver.py`); bump it on every chart
  change, or CI's version check fails. Required annotations:

  ```yaml
  annotations:
    org.opencontainers.image.vendor: AMD
    com.amd.aim.title: "..."
    com.amd.aim.description.full: "..."
    com.amd.aim.description.short: "..."
    com.amd.aim.hfToken.required: "true|false|not-applicable"
    com.amd.aim.tags: "<tag>, <tag>, <tag>"
    com.amd.aim.verticals: "<vertical>"
  ```

  `com.amd.aim.tags` and `com.amd.aim.verticals` follow the rules in
  [.github/copilot-instructions.md](.github/copilot-instructions.md#chart-tags-and-verticals).

- **OCI registry:** `oci://registry-1.docker.io/amdenterpriseai` for development, `registry-1.docker.io/amdenterpriseai`
  for public releases. Charts are named `aimsb-<name>`.
- **Python:** Black and isort with line length 120; flake8 and mypy must pass.
- **Generated files:** do not hand-edit a blueprint's root `README.md` or the top-level `docs/` folder. Edit the
  blueprint's own `docs/` instead.
- **Pull requests:** use the matching template from
  [.github/PULL_REQUEST_TEMPLATE/](.github/PULL_REQUEST_TEMPLATE/) and keep its structure.

## Git Workflow

`main` requires signed commits.

**Keep commits and pull requests atomic:** each commit is one self-contained logical change, and each PR addresses a
single concern. Split unrelated changes (e.g. a fix and a refactor, or two blueprints) into separate commits and PRs.

Treat a session as **non-interactive** only when the `CI` or `GITHUB_ACTIONS` environment variable is set, or the task
explicitly says it runs unattended. Otherwise it is interactive. If unsure, assume interactive: do not commit; stage the
changes and ask.

**Interactive sessions (a developer is present):**

- **Never run `git commit` or `git push`.** Signing is done manually by the developer.
- Staging changes with `git add` is allowed.
- When work is ready, stage it and give the exact `git commit` command for the developer to run.

**Non-interactive CI sessions (e.g. `gh copilot` runs with no one to sign):**

- Create commits through the GitHub API (GraphQL `createCommitOnBranch`, or the contents/`push_files` APIs); GitHub
  signs these as verified. Do not `git push` locally made commits. For a new branch, create the ref first
  (`POST /repos/{owner}/{repo}/git/refs` at the base commit). Afterwards, `git fetch` and reset the local branch to the
  new remote head.
- If an unsigned commit was already pushed to a PR branch, recreate it: force-update the branch ref to the parent, then
  re-commit the same files with `createCommitOnBranch`. If the parent is the base commit, the PR briefly has no diff and
  GitHub closes it automatically; reopen it after re-committing.

## Commit Messages

- Use [Conventional Commits](https://www.conventionalcommits.org/): `<type>(<optional scope>): <description>`
  - Types: `feat`, `fix`, `docs`, `chore`, `ci`, `refactor`, `test`, `perf`, `build`, `style`, `revert`
  - Scope is usually the blueprint, aimchart, or tool name, e.g. `fix(video-search-and-summarization): ...`
- The message is a **single line** — no body or bullet lists.
- The only allowed addition is trailers (e.g. `Co-authored-by:`), separated from the subject line by a blank line.
- PR titles follow the same Conventional Commits format, since a squash merge uses the PR title as the commit subject on
  `main`. Older history predates this convention and is not checked by CI; follow it for new commits and PRs anyway.

Example (use your own agent's name and email in the trailer):

```bash
git commit -m "fix(license-gate): handle missing license classifiers" \
  -m "Co-authored-by: <agent name> <agent email>"
```
