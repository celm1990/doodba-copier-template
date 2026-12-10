---
description:
  Create a commit for the current changes following the OCA commit conventions
argument-hint: [extra instructions]
---

Create a git commit for the current changes following the team's OCA commit conventions.

1. Run `git status` and `git diff` (staged and unstaged). If nothing is staged, propose
   which files belong together and stage only those; never stage secrets or unrelated
   files.
2. If the changes mix several logical changes, propose splitting them into several
   commits.
3. Run `pre-commit run --files <staged files>`; if hooks modify files, review and stage
   the fixes. If hooks fail, fix the cause and do not bypass them.
4. Write the message: `[TAG] scope: summary` (max 72 chars), optional body with the
   problem and the fix, one line per paragraph, no AI attribution.
5. Show the message and create the commit. Do not push.

Extra instructions from the user, if any, take precedence.

$ARGUMENTS
