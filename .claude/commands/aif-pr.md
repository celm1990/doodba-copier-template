---
description: Prepare the current branch for a pull request
argument-hint: [extra instructions]
---

Prepare the current branch for a pull request.

1. Check the branch name follows `<base>-<tag>-<scope>[-description]` and that it is not
   a base branch.
2. Check that the working tree is clean and that `pre-commit run --all-files` passes (or
   only on changed files if the repository is large).
3. Run the tests that cover the changed code and report the result.
4. Review commit subjects against the OCA conventions; suggest fixups or squashes if
   needed (do not rewrite history without confirmation).
5. Draft the PR title (like the main commit subject) and a concise description: problem,
   solution, how to test. Use the `aif-pr-description` skill if available.
6. Ask before pushing or creating the PR.

$ARGUMENTS
