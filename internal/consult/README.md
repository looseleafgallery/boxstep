# Consultation lifecycle

A conversation is bound to two instance handles. Session replacement leaves
both handles intact. Serialize the entire read, Apply and commit under the
writer lock. A failed commit must discard the in-memory copy. The first
successful completion or cancellation ends discussion. Acknowledgements and
identical retries still work after that. The model never evaluates message text.

Proposed CLI exchange, with instance A asking B for review

```sh
# A
echo 'Check the units?' | boxstep consult send B check-1 --thread 17@1
# B, including after a restart
boxstep consult receive
boxstep consult ack check-1 check-1
echo 'Which table?' | boxstep consult reply check-1 clarify-1
# A
boxstep consult receive
echo 'Table 2.' | boxstep consult reply check-1 answer-1
# B
boxstep consult receive
echo 'Units match.' | boxstep consult complete check-1 result-1 --artifact notes.md
```

A can instead run `echo 'Withdrawn' | boxstep consult cancel check-1 cancel-1`
before completion. The first ID names the consultation. Subsequent IDs are
chosen once per message and reused for retries.
