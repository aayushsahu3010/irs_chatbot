# Disaster chatbot user and administrator guide

## Citizen guide

Choose a language, optionally select a hazard or two documents to compare,
and ask a question. Open numbered citations to inspect the source.
The app returns a checked localized summary when available, or approved
excerpts with localized framing. Saved chats are scoped to the current browser
session. Use **New conversation** to clear context or **Delete conversation**
to remove a saved chat. For immediate danger use the
department's approved emergency channels.

## Administrator guide

Open `/admin` through the authorized route. Enter the admin token, select
public-release files and enter their issuer, hazard, and dates. You can also
stage a directory recursively with:

```text
python -m disaster_app ingest --path disaster-data/incoming --hazard flood --authority "Approved issuing authority"
```

For a mixed directory, omit `--hazard` to classify recognized filenames.
The upload step queues drafts. A reviewer's approval is still required.
To prepare a local inventory and review questions without inference:

```text
python -m disaster_app audit-corpus --path disaster-data/incoming --output disaster-data/evaluation/review-candidates.json
```

Run the worker, refresh the dashboard, inspect indexed passages against
the original, and approve only eligible documents. A replacement must supply
the document ID. Its previous approved version remains searchable until the
new version is approved. Withdraw stale material and retry recoverable jobs
after correcting the problem. Sources requiring correction should be
replaced with an approved version.
