# services/storage

Unified `AbstractStore` interface implemented by `TigrisStore` (S3-compatible) and `LocalHMACStore` (degraded on-demand fallback with HMAC-SHA256 time-limited download URLs), plus provenance and report builders.
