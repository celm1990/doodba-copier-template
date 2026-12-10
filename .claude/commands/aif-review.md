---
description: Review the current branch changes against its base branch
argument-hint: [extra instructions]
---

Review the current branch's changes against its base branch (version branch or `main`),
including uncommitted changes.

Use the `aif-code-reviewer` agent when available.

Report findings ordered by severity with file, line, failure scenario and suggested fix.
Do not modify files. If the user named specific files, a PR or a focus area, restrict
the review to it.

$ARGUMENTS
