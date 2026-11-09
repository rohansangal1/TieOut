# 0003: Synthetic firm with an answer key

**Status:** accepted

## Context

No fund publishes its internal models, trades and emails. We need realistic data to build on and a way to measure the parser and agent.

## Decision

- Generate a fictional fund (Fake Capital) using real public company data where available and fictional seed companies offline.
- Build the ground-truth graph from declarations in the generator, never by parsing its own output.
- Plant bugs and deliberate mess, each recorded in the answer key.
- Test robustness on real messy corpora (Enron, Fuse) and validate realism with finance practitioners.

## Consequences

- Every change to the parser or agent can be scored automatically.
- Risk that synthetic files are cleaner than reality; mitigated by deliberate mess and real-corpus testing.
