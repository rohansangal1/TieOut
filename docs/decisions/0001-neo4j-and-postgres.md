# 0001: Neo4j for the knowledge graph, Postgres for app data

**Status:** accepted

## Context

The product is a graph: cells depend on cells, models justify decisions, positions count against limits. We need deep path queries ("everything downstream of this input") and graph algorithms.

## Decision

- Neo4j holds the knowledge graph. Cypher variable-length paths, Graph Data Science (community detection to group cells into concepts, centrality for critical assumptions and key-person risk) and a built-in vector index.
- Postgres holds ordinary app data: users, tenants, file version records, review comments, run logs.

## Consequences

- Two databases to run; Docker Compose keeps that simple locally.
- Neo4j Community lacks fine-grained access control. Production for finance clients will need Enterprise or the managed Aura service, or strict tenant separation per database instance.
