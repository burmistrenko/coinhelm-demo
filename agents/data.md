# Data and database

## Reading

- Inspect the database in read-only sessions:
  `PGOPTIONS='-c default_transaction_read_only=on' psql ...`. An investigation does not need
  write access; if it seems to, stop and ask.
- Query only what the question needs. Do not dump whole tables into the conversation, and
  never print columns that hold ciphertext, password hashes or refresh-token hashes.

## Changing the schema

- Schema changes are new files in `backend/migrations/`, numbered after the last one.
  An applied migration is never edited or renumbered; a mistake is fixed by a new migration.
- A migration must be safe on a live database with running Grids: additive first, backfill
  in a separate step, constraints last.

## Demo data

- `deploy/demo/closed_grids.jsonl.gz` is built from real demo-account history with every
  exchange id, account name and owner id replaced, and all text in English. Before
  committing a rebuilt file, check: no Cyrillic, no e-mail addresses, no original account
  names, no credentials (`backend/tests/test_demo_seed.py` enforces this).
- Demo figures must add up the way an exchange would report them
  (`backend/tests/test_demo_consistency.py`). Fix the data, not the test.

## Personal data

- The repository holds no personal data of real users. Test fixtures use invented names and
  the `demo@coinhelm.app` guest only.
- Logs carry identifiers, not contents: no request bodies, query strings with signatures, or
  balances of real accounts.
