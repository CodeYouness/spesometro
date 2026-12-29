# Issue tracker: Local Markdown

Issues and specs for this repo live as markdown files in `.scratch/`.

`.scratch/` is gitignored on purpose (SPEC §10): tickets are working notes, not part of the delivered repo. What must survive in git goes to `BACKLOG.md`, `docs/adr/` and `GLOSSARY.md`. One feature is published as a worked example in `docs/esempio-feature/` (15/12): it is a copy, not a second tracker.

## Conventions

- One feature per directory: `.scratch/<feature-slug>/`
- The spec is `.scratch/<feature-slug>/spec.md`
- Implementation issues are one file per ticket at `.scratch/<feature-slug>/issues/<NN>-<slug>.md`, numbered from `01`, never a single combined tickets file
- Triage state is recorded as a `Status:` line near the top of each issue file (see `triage-labels.md` for the role strings)
- Comments and conversation history append to the bottom of the file under a `## Comments` heading

## Sessions without a persistent checkout

A session that runs in the cloud loses `.scratch/` when its container goes away. It keeps the same layout (`<feature-slug>/grill.md`, `<feature-slug>/spec.md`, `<feature-slug>/issues/<NN>-<slug>.md`) in the project's shared folder, outside the repo, and copies the format of the most recent feature there. Wherever this file says `.scratch/`, such a session reads and writes that folder instead.

## When a skill says "publish to the issue tracker"

Create a new file under `.scratch/<feature-slug>/` (creating the directory if needed).

## When a skill says "fetch the relevant ticket"

Read the file at the referenced path. The user will normally pass the path or the issue number directly.
