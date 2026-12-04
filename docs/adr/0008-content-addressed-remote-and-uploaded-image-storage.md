---
id: 8
title: Content-Addressed Remote and Uploaded Image Storage
status: accepted
date: 2026-12-02
deciders:
  - decision-engine-team
supersedes: []
---

## Context

Accepting local filesystem paths or relative `media_root` paths in `DecisionRequest.images` creates security risks (path traversal, arbitrary file reads) and breaks portability between HTTP clients, PostgreSQL job records, and distributed GPU workers.

## Decision

Forbid all local filesystem paths, absolute paths, and path traversals in `DecisionRequest.images`:

1. **Allowed Inputs:** Only remote `http(s)://` image URIs (fetched with strict byte-size, timeout, and redirect limits) or base64 `data:image/` URIs / HTTP multipart uploads.
2. **Content-Addressed Persistence:** Compute the SHA-256 content hash of each validated image, store metadata in PostgreSQL keyed by content hash, and transparently cache/store decoded bytes on disk by hash.
3. **Deduplication:** Identical images across requests reuse the cached content-addressed artifact without re-fetching.

## Consequences

- **Positive:** Eliminates path-traversal and local-file-disclosure vulnerabilities; guarantees workers can deterministically resolve images for async jobs; deduplicates repeated images automatically.
- **Negative:** Requires outbound HTTP fetching safeguards (SSRF protection, size/timeout caps) and disk cache eviction policy for long-running deployments.
