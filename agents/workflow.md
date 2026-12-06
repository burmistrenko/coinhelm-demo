# Workflow

## Scope

- Change what was asked. Problems found on the way are reported and handled as a separate
  change, not folded into the current one.
- This repository is the portfolio edition. The private working project is never modified
  from here; when a bug exists in both, it is fixed here and reported to the owner.

## Verification

- Before saying a change is done: run `make test`, build the frontend, and for anything
  visible, open the page and check it. Report the actual output, not a summary of it.
- A failing test is a finding. Do not delete, skip or loosen it to get a green run.
- Long-running jobs start with a way to watch them live (the log command), given together
  with the start command.

## Commits

- A person approves every commit and every push. Agents never force-push, rewrite published
  history or push to `main` on their own.
- One logical change per commit, with a message that says what changed and why.
- Generated or downloaded files go in only when the change needs them; build output and
  local data never do (see `.gitignore`).

## Language

- Code, comments, commit messages and the source interface text are in English.
  The interface is translated to Ukrainian through `frontend/src/i18n/locales/uk.json`;
  no other language appears in the repository (`frontend/tests/language.test.mjs`).
- Explanations to people use plain words: what a mechanism does and when it triggers,
  with internal names only next to that explanation.
