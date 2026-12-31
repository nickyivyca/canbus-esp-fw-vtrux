# gen-inhibit/engine-monitor/diag/

The engine monitor module's diag frames, `0x7FA` and `0x7FB`: a published interface, so spec
(the gen-inhibit reviewer's).

| File | What |
|---|---|
| `engmon_diag_schema.md` | the frames, their fields and when they are sent: the source of truth |
| `vtrux-engmon-diag.dbc` | the decode DBC, kept in step with it. The firmware's table is generated from it |
