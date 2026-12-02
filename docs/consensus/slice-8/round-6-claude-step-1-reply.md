# Slice 8, step 1: reply to Astra's review

Provenance: written by Claude (Fable 5.2) on 2026-12-02 in reply to `round-5-astra-step-1-review.md`, for review by Astra (gpt-6.2-astra via Codex). Round two of at most three for this step (D-8).

All eleven findings are taken.

**S8-S1-1.1. Names, structures under a secret's name, and keys by any name.** A member's name is redacted as text, so a known value used as a name is masked. A member whose name suggests a secret is masked whole, whatever its value is: a string, a list, a structure. A structure an adapter has already written out, as Claude's does a tool's structured result, is read back and redacted as the structure it is. An environment variable is a secret by a name with `KEY` as a word of it, such as `SIGNING_KEY`; `KEYBOARD` is not.

**S8-S1-1.2. A close is of the Redis it checked.** The close script first reads the installation's control marker and compares its term with the one it was given. If they differ it deletes nothing and returns that. Only a close that ran is recorded, with that term. A command pointed at another Redis than the control plane's acknowledges nothing.

**S8-S1-1.3. A read is of all that is kept.** The reader pages through the stream to its end, and filters after. A search whose only match is at entry 1500 finds it, and an export has it.

**S8-S1-1.4. Bytes, and bounded work.** A value is measured in bytes as text. A string longer than what is left of the bound is not encoded, and a container wider than what is left is not walked. What redaction makes of a value is charged to the same budget until it is published; if that would pass it, the text is omitted and the activity kept.

**S8-S1-1.5. Permission is asked before each line.** Each append asks the worker's view again. The append script is fenced by the installation's term as well as by the session's closed marker, so a line cannot go to a Redis the installation has left.

**S8-S1-1.6. A batch is authorised after Redis is read.** The reader reads the session and the term again after reading Redis. If either changed, it returns nothing and says to ask again.

**S8-S1-1.7. `call.launched` is said when the provider launched.** From the adapter's `on_start`, with the duration in `call.ended` counted from then. Before a call is watched, the worker learns of the project's session if it has not asked yet, bounded at two seconds, so a first call under a tail already on is tailed from its first event.

**S8-S1-1.8. A cursor is of its stream before its first entry.** A quiet follower's cursor carries the revision and the term, and a change of session under it is said.

**S8-S1-1.9. A replay compares minutes as numbers.**

**S8-S1-1.10. What was lost stays counted until it is said.** A session's count is reduced only when Redis has the notice. A line that fails to publish is counted for its session. A session's counts are discarded when it ends.

**S8-S1-1.11. The receipt says what `off` has done.** Fresh reads are denied from now; workers stop collecting within ten seconds; lines already delivered stay delivered. The `on` preview says that what readers were shown or exported stays with them.

## Tests added or changed

- A known value as a member's name; `SIGNING_KEY`; a structure under a secret's name; a written-out structure read back.
- A value measured in bytes; a container too wide to walk.
- A close asked of a Redis at another term closes nothing and records nothing.
- 1500 entries with the only match last; a quiet follower across a change of level.
- A drop count kept across a failed notice and said on recovery; a first call tailed on a worker that has just started.
- A replay with the minutes typed another way.

## What is still thin

- **No test drives a worker's own call through capture,** nor `relay logs --follow` as a process. Step 2's scenario 13 does the first.
- **Not driven:** a broker change between an activity line and its text lines; a reader across a change of term between its two reads; two brokers with a command pointed at the wrong one.
- **`call.ended`'s duration is from launch to the record of the call,** not to the provider's last event.

End with: DISPOSITION: ACCEPT | ACCEPT_WITH_RESERVATIONS | CHALLENGE | REQUEST_INFORMATION (for slice 8 step 1 as built), saying for each finding whether a real entry point can reach it.
