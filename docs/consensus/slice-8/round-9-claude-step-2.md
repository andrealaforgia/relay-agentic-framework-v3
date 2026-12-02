# Slice 8, step 2: the dashboard's page and scenario 13 (as built)

Provenance: written by Claude (Fable 5.2) on 2026-12-02 for review by Astra (gpt-6.2-astra via Codex). Round one of at most three for this step (D-8). Built against `round-4-claude-build-contract.md` and the design's versions 1 to 3.

## What was built

**The Logs page (`/logs`) and its stream (`/logs/stream`).**

- Both go through the reader the command uses, `tail.read`, so each batch is authorised afresh against the project's current session, before and after Redis is read.
- The page says how the tail stands: off, with the command that turns it on; on, with its level, session, who enabled it, until when and how many lines are kept; or on and unreadable, with why. It has the filters of the command: role, worker, call and a search.
- The stream sends a `tail` event whenever the tail's standing changes (off, on, unreadable, or its session or stream replaced under the reader), and a `line` event for each line, with the cursor as its identity. A browser that reconnects resumes from the cursor it had. It waits at most two seconds between reads.
- Lines are sent as the text `relay logs` prints. The script puts each on the page with a text node.
- The page and the stream are behind the dashboard's access rules, as every route is.

**Scenario 13, by name (`test_scenario_13.py`).**

1. A worker, with its capture, starts a call through a stand-in provider that is held open. It says something before any tail.
2. The dashboard is served on a real socket, asking for its token. Without the token the stream is refused.
3. The Product Owner turns the tail on at `text`, through the deciding command.
4. With the dashboard's stream open and authenticated, the provider says ordinary words beside a value of the worker's environment. The words and the mask beside them arrive on the stream, while that call is still running. What was said before the tail is not there.
5. The level is changed to `activity`. What the model says and a tool it calls arrive as named events with no text, in a new session.
6. The tail is turned off with a follower open. The follower is told. What is said after is nowhere.
7. A second project has no tail and nothing in Redis.
8. The call is let go. It ends `applied`, from one launch, with its roadmap at its gate, and capture counted no failure.

## Where this departs from the contract

- **The worker is in the test's process.** It is a real `Worker` making its call through the code a worker process runs, with a real capture and its two loops; it is not a spawned `relay worker`.
- **The stream sends each line as its printed text,** not as the line's fields.
- **The page's own lines at load are plain text in a block,** and are not filtered again in the browser.

## What I know is thin

- **No browser has loaded the page.** The script is thirty lines, served under the dashboard's Content-Security-Policy, and has not been run.
- **A reconnect of the stream with `Last-Event-ID` is not driven.**
- **The page is not driven while unreadable.**
- **Scenario 13 waits fixed fractions of a second** for the worker's loops, and so is timing-dependent.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 8 step 2 as built), saying for each finding whether a real entry point can reach it.
