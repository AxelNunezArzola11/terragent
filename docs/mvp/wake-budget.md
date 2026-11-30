# Wake Budget & Cold-Start Latency (`OB-5` / `OB-11`)

Date: 2026-11-27 UTC
Target Window (OB-2): **p95 <= 60 s trigger-to-first-log, zero silent misses**

| Metric | Official Doc Baseline | Observed Live Measurement |
|---|---|---|
| Warm Sprite resume | 100–500 ms (`lifecycle.md`) | BLOCKED — awaiting Sprite CLI auth |
| Cold Sprite wake | 1–2 s (`lifecycle.md`) | BLOCKED — awaiting Sprite CLI auth |
| Trigger-to-first-log p95 | <= 60 s target | BLOCKED — awaiting live Sprite HTTPS URL |
| Missed-window handling | Skip + notice + manual catch-up | PASS (unit/HTTP test in `tests/test_scheduler.py`) |
