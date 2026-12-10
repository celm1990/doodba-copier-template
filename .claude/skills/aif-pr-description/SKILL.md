<!-- START doctoc generated TOC please keep comment here to allow auto update -->
<!-- DON'T EDIT THIS SECTION, INSTEAD RE-RUN doctoc TO UPDATE -->
<summary>Table of contents</summary>

- [Pull request description](#pull-request-description)

<!-- END doctoc generated TOC please keep comment here to allow auto update -->

---

name: aif-pr-description description: Draft a concise pull request title and description
(problem, solution, how to test) from the branch commits and diff. Use whenever opening
or updating a pull request.

---

# Pull request description

1. Find the base branch (version branch or `main`) and collect
   `git log <base>..HEAD --format='%s%n%b'` and `git diff <base>...HEAD --stat`.
2. Title: the main commit subject (`[TAG] scope: summary`). If there are several commits
   with different intents, use the dominant one and mention the rest in the description.
3. Description, in this order and short:
   - **Problem**: what was wrong or missing, from the user's or business point of view.
   - **Solution**: the approach and any decision a reviewer should know. Not a
     file-by-file list.
   - **How to test**: concrete steps or the test command, plus data needed.
   - Dependencies, migrations or follow-ups, only if any.
4. Write in the language the repository uses for PRs (English by default). No AI
   attribution lines.
5. Show the draft; do not create or push the PR without confirmation.
