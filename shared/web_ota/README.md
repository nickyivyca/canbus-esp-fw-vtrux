# web_ota/

The shared HTTP server, OTA upload, reboot endpoint, Wi-Fi bring-up and
boot health gate, as one ESP-IDF component, `vtrux/web_ota`, to `SPEC.md`
(N1-N14). It holds no protocol code and no CAN call. `vtrux/wican` uses it
for the WiCAN; any ESP project may use it directly.

Its code moves in from `shared/wican` on the gen-inhibit implementor's
topic branch, after this spec merges.

| File | What | Owner |
|---|---|---|
| `SPEC.md`, `VALIDATION.md` | the component's spec, N1 to N14, and why each requirement is written as it is | the reviewers: the reviewer whose project needs a change drafts it, the user rules, the other reviewer reads it before merge |
| `README.md` | this file | the reviewers for the ownership rows, the implementors for the rest |
| the component's code and its unit tests (to come) | N1 to N11 | the implementor of the project that needs the change (N12) |
