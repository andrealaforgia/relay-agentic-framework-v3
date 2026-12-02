# Slice 7, step 1: reply to Astra's review

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-5-astra-step-1-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this step (D-8).

All ten findings are taken. Of the two open acceptance checks, one is still open and one is the Product Owner's.

**S7-S1-1.1. CI installs the extra.** `ci.yml` runs `uv sync --locked --all-extras`. The base-install test stays, in its own environments. The gate I run locally syncs the same way.

**S7-S1-1.2. A subject is read as what its event is about.** Attribution now goes, in order, by the call an event names, the assignment, the gate, the review (by `exchange_id`, or by the subject of an `exchange.*` event), and then the subject as the kind its event's family is about: a story for `story.*`, a feature for `feature.*`, `roadmap.*`, `autonomy.*`, a behaviour for `behaviour.*`, `review.*`, `integration.*`, `build.*`, `red.*`. A name is never looked up as all three. Test: feature F2 has a story called `F1`; that story's event is F2's and is not found under feature F1.

**S7-S1-1.3. The actor is what the event says, or "not recorded".** `by`, `asked_by` or `set_by`, where the event has one. Otherwise "not recorded". The worker is under what the event concerns, and is never given as the actor.

**S7-S1-1.4. Every worker an event names can be chosen,** whether or not it made a call. Tested with the worker that lost its grant.

**S7-S1-1.5. Fields by the family of the event, and nothing for any other.** A list of fields for each family of event type Relay writes (`gate`, `story`, `exchange`, `invocation` and so on, twenty of them). `exchange.*` shows `disposition`. An event of a family not listed shows no details. By family and not by each type: one list covers `exchange.replied` and `exchange.opened`, and a field one of them lacks is simply absent.

**S7-S1-1.6. The roadmap's evidence, and the gate's own page.**

- Each behaviour shows its red run; from its latest review the green run, the candidate, the review's state, who was required and who reviewed with how many findings; each finding with its role, severity, status and claim; and the revision on the trunk.
- A gate has a page, `/gate/<identity>`, of this project only: whose it is, its digest, and for a story's gate what it showed as frozen (criteria, behaviours with their runs and revision, the assessment and its verdict, the costs). The roadmap links to it.
- A feature shows what waits for the person about the feature itself: an open roadmap, completion or supersession gate.

**S7-S1-1.7. One address.** A local dashboard is served at one authority, the listener's, with an IPv6 address in brackets. A request for any other name for the machine, `localhost` included, is refused with the address to use. The login's origin is that same address.

**S7-S1-1.8. The proxy checks, as stated, and through TLS.** Published mode compares `Host`, and ignores `X-Forwarded-Host`. Local mode refuses `Forwarded` and any `X-Forwarded-*`. A test puts a TLS-terminating proxy in front of the server on a real socket: login, the `Secure` cookie, a page and the stream all work through it; a plaintext request straight to the backend with the right `Host` and a valid session is refused, and one claiming https for another host is refused. The proxy is forty lines of the test's own, with a certificate made for the test, and not a product in a container.

**S7-S1-1.9. The login is bounded as it is read.** A token is between 32 and 512 characters, checked at start. The form is read up to what such a token could encode to, and more is answered 413 without being read.

**S7-S1-1.10. An open ledger does not keep the dashboard running.** The stream ends when the dashboard is told to stop, and the server's graceful wait is bounded at three seconds. Test: the server stops while a reader is still connected.

**The clean-wheel check is still short of what you ask.** It builds and installs the wheel both ways and loads the application from it. It does not start the installed command against a database and fetch a page.

**The browser check is not done.** It is the Product Owner's, asked of them, and outstanding.

## What is still thin

- **Fields by family, not by event type.**
- **The TLS proxy is the test's own.**
- **No real parked-call retry, and no recovery, driven for the actor.**
- **The two-project test still uses an empty second project** for pages; the gate page is asked of another project's dashboard by a real identity, and is not found.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 7 step 1 as built), saying for each finding whether a real entry point can reach it.
