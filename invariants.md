# Invariants

What must hold for boxstep's core concepts: instance, session, thread, ruling, link. Only the operator
adds one. Code that touches a concept is judged against these.

Adopted by the operator on 2026-12-05T04:53:39Z, in the session named `architect`
(`cb60e383-4302-4c6d-849b-2e8e962c7d38`). The question, item #9 on that session's list, as its
writer relayed it: "adopt these six invariants, in thread terms, each with a test?" The operator's
words, read from that session's record: "go 9, go 10, go 11".

| | Invariant | Test |
|---|---|---|
| I1 | An instance has at most one live session. | `core/test_index.py`, `test_i1_…`, `test_resume_after_takeover_…` |
| I2 | A session is placed in at most one instance, and once placed it never moves. | `core/test_index.py`, `test_i2_…`, `test_a_record_never_moves_…` |
| I3 | A thread belongs to exactly one instance, and its number is never reused there. | `core/test_threads.py`, `test_i3_…`, `test_an_imported_list_goes_on_under_its_numbers` |
| I4 | A thread changes state only through a proposal, a ruling, a drop or an outcome. No session event changes it. | `core/test_threads.py`, `test_i4_…` |
| I5 | A ruling binds to exactly one version of a thread and is used at most once. | in part: `core/test_threads.py`, `test_a_ruled_thread_is_not_revised_…`, `test_i5_…`. A ruling is recorded once and names its version; nothing uses one yet |
| I6 | A handle is not given to another instance while its instance has open threads. | `core/test_index.py`, `test_i6_…` |
| I7 | A terminal is linked to at most one instance, and a link ends with its pane. | `core/test_index.py`, `test_i7_…`, `test_agents_says_which_instance_a_terminal_is_linked_to_…` |

"Live" in I1 means the instance's one writer (the operator's ruling #12, 2026-12-05, in
`docs/design-record.md`). A session that comes back while another holds its instance stays in that
instance and may read, not write, until the writer ends.

I2 was reworded on the operator's ruling of 2026-12-05 ("go 17", in `docs/design-record.md`); it
read "a session belongs to exactly one instance for its whole life". A
forked session can't be placed until its own record names its parent, so it is in no instance
during its first turn; a session run from inside another is in none at all.

Under I4, an item left out of a list sent whole is an outcome, "closed by list": the list can't
say whether the operator answered it or the agent withdrew it, so nothing is claimed. An item that
had closed before its list was imported is a drop by the import, for the same reason.

I6 holds today because no instance is ever deleted, so no handle is ever given twice.

I7 was added by the operator on 2026-12-07T19:01:06Z, in the session named `dev`
(`ac92fea6-bc7b-481e-b7a9-7241dad51685`), item #83 version 1 on that session's list: "add an
invariant for the link between a terminal and an agent?", with the wording above. The operator's
words: "83@1: add". A terminal is told from another by the surface's own id for it, not by its
pane's name, which a surface may give again; "ends with its pane" means once the surface no longer
has that terminal.
