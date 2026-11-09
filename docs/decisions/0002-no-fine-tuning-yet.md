# 0002: No fine-tuning in the product yet

**Status:** accepted

## Context

Fine-tuning a model is tempting, but we have no rated real-world examples, and the hard problem is giving the model the right context from the graph.

## Decision

- Use a frontier LLM through an API with tool use.
- Log every agent run and every user reaction from day one; that becomes training data.
- Fine-tuning is an optional learning experiment (label cell blocks with a small open model on Fake Capital data), not a product dependency.

## Revisit when

We have a few thousand rated real reviews, need lower cost or latency on a narrow high-volume task, or a client requires a model running inside its own cloud.
