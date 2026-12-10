<!-- START doctoc generated TOC please keep comment here to allow auto update -->
<!-- DON'T EDIT THIS SECTION, INSTEAD RE-RUN doctoc TO UPDATE -->
<summary>Table of contents</summary>

- [OCA commit message](#oca-commit-message)
  - [Git, branches and commits](#git-branches-and-commits)
    - [Commit messages (OCA style)](#commit-messages-oca-style)
    - [Branches](#branches)
    - [Pull requests](#pull-requests)

<!-- END doctoc generated TOC please keep comment here to allow auto update -->

---

name: aif-commit-message description: OCA-style commit message rules ([ADD], [FIX],
[IMP], [REF], [MIG]...). Use whenever writing, amending or reviewing a git commit
message.

---

# OCA commit message

1. Read the staged diff (`git diff --cached`); if nothing is staged, read `git diff` and
   say which files you assume will be committed.
2. Pick the tag that describes the main intent (table below). If the diff contains
   several intents, recommend splitting the commit instead of combining tags.
3. Scope: the module/package/component touched (Odoo: technical module name, e.g.
   `sale_custom`). Several: `mod_a, mod_b`. Repository-wide: omit the scope.
4. Summary: imperative mood, what the change achieves, at most 72 characters for the
   whole subject, no trailing period.
5. Body only when it adds value: the problem and the fix or final result, one line per
   paragraph (no hard wrap). Reference issues/tickets if the project uses them. No list
   of every changed file, no AI attribution.

## Git, branches and commits

### Commit messages (OCA style)

Format of the subject line: `[TAG] scope: short summary in imperative mood`

- `scope` is the module, package or component touched (for Odoo, the technical module
  name). Use a comma-separated list for several, or omit it for repository-wide changes.
- Subject line at most 72 characters, no trailing period.
- Body (optional): explain the problem and the fix or final result, not a list of every
  change. Write each paragraph as a single line (do not hard-wrap).
- Never add AI attribution lines (`Co-Authored-By` an AI, "Generated with ...").
- One logical change per commit. Do not mix refactors or formatting with functional
  changes.

| Tag       | Use for                                                            |
| --------- | ------------------------------------------------------------------ |
| `[ADD]`   | New module, package, component or feature from zero                |
| `[IMP]`   | Improvement of existing functionality                              |
| `[FIX]`   | Bug fix                                                            |
| `[REF]`   | Refactor without functional change                                 |
| `[REM]`   | Removal of code, features or modules                               |
| `[MIG]`   | Migration of a module to a new version                             |
| `[UPD]`   | Update of generated or external files (translations, dependencies) |
| `[MOV]`   | Moving files or code without changing them                         |
| `[REV]`   | Revert of a previous commit                                        |
| `[I18N]`  | Translation changes                                                |
| `[MERGE]` | Merge or forward-port commits                                      |
| `[DOC]`   | Documentation only                                                 |

Examples:

```text
[FIX] sale_custom: avoid duplicated lines when confirming from portal
[ADD] billing-api: endpoint to download invoices as PDF
[IMP] sync_script: retry on HTTP 429 with exponential backoff
```

### Branches

- Base branches follow the project's version line (for Odoo: the series, e.g. `17.0`;
  elsewhere usually `main`).
- Work branches: `<base>-<tag>-<scope>[-short-description]`, lowercase, e.g.
  `17.0-fix-sale_custom-portal-lines`, `main-add-billing-api-pdf`.
- One work branch per task; when finished, open a pull request. It reaches the base
  branch only after approval.
- Never commit directly to a base branch. Never force-push shared branches.

### Pull requests

- Title like the main commit subject. Description: problem, solution, how to test.
  Concise.
- Pre-commit and CI must be green before asking for review.
