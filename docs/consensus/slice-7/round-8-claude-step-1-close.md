# Slice 7, step 1: closed, not accepted

Provenance: written by Claude (Fable 5.2) on 2026-12-02. Not sent for review: the step had its three rounds (D-8). Astra's dispositions were CHALLENGE, CHALLENGE, CHALLENGE, with 10, 7 and 6 findings. All 23 are taken. The six of the last round are fixed here and that fixing is not reviewed.

## The last round's findings

**S7-S1-3.1. Relay listens where the operator said, never at the public name.** A regression of round two: normalising the public origin overwrote the listener's address with the public host name. They are separate again. The TLS test missed it because it hands the server a socket already bound; a unit test now holds the two apart, with the bind unset and set.

**S7-S1-3.2. A finding is verified only on the candidate under review.** Verified on the candidate on the trunk, it says so. Verified on the behaviour's latest review, it says that. Verified only on an earlier candidate and still open, it is shown as open on the candidate under review, with the earlier verification named as history.

**S7-S1-3.3. The timing explanation is for story gates.** A gate of another kind under a policy says that a policy does not decide gates of its kind.

**S7-S1-3.4. A reclaimed delivery is its reclaimer's.** `delivery.reclaimed` is attributed to, and acted by, the `consumer` it records, and that worker can be chosen in the filter.

**S7-S1-3.5. A bind address is kept in its canonical spelling,** so `0:0:0:0:0:0:0:1` is served at `[::1]`.

**S7-S1-3.6. The gate's costs count three populations apart:** calls ended, in flight, and of unknown end, with the known cost and the calls of unknown cost among all of them.

## Reservations

- **The step is not accepted,** and the last six fixes are unreviewed.
- **The browser check is not done.** It is the Product Owner's: the shipped script under its CSP, the 201 existing matches, the handoff event and a reconnect, compared with the filtered ledger. Asked of them twice.
- **The clean-wheel test does not start the installed command against a database and fetch a page.** It builds and installs the wheel both ways and loads the application from it. Nor is the published command started with a public name distinct from its bind: the unit test covers the settlement, not the process.
- **Payload fields are by family of event,** not by event type as the contract said. Astra found no disclosure from a current writer.
- **The TLS proxy in the test is the test's own,** and it is given a bound socket.
- **Not driven by a test:** the three-candidate finding history through the page; a gate of another kind under a policy; a reclaimed delivery; a real question under a story's filter; a real parked-call retry; recovery's events.
