"""The surface contract as checks: what core asks of a surface adapter, and a set of tests any
surface adapter can be put through. The wording is core/SURFACE.md; a change to one is a change
to the other.

    problems(module)     what a module gets wrong before any call is made
    shape(name, answer)  what an answer gets wrong
    Conformance          mix into a unittest.TestCase beside an adapter (see its docstring)
"""
import inspect

# Each function, with arguments core passes after the environment.
FUNCTIONS = {
    "placement": (),
    "panes": (),
    "pane_ids": (),
    "pane_sessions": (),
    "pane_commands": (["p"],),
    "terminals": (),
    "terminal_ids": (),
    "here": (None,),
    "focus": ("p",),
    "close": ("p",),
    "read": ("p", 200),
    "deliver": ("p", "text"),
    "open_terminal": (),
    "open_terminal_beside": (None,),
    "start_agent": ("executable", [], "/", "name"),
}

# A function core calls only on a surface that also has one of these.
NEEDS = {
    "placement": ("pane_ids", "pane_sessions"),
    "panes": ("pane_ids", "pane_sessions"),
    "pane_commands": ("pane_sessions",),
    "terminal_ids": ("terminals",),
    "open_terminal_beside": ("focus",),
}

PANE_ROW = {"pane": (str,), "session_id": (str, type(None)), "status": (str,),
            "title": (str, type(None)), "place": (str, type(None)), "dir": (str, type(None))}
TERMINAL_ROW = {"pane": (str,)}
TERMINAL_OPTIONAL = {"id": (str, type(None)), "title": (str, type(None)),
                     "place": (str, type(None)), "dir": (str, type(None))}


def is_surface(module):
    """True for an adapter that offers anything a surface offers."""
    return any(callable(getattr(module, name, None)) for name in FUNCTIONS)


def problems(module):
    """What a surface adapter gets wrong before any call is made, as a list of sentences."""
    found = []
    name = getattr(module, "NAME", None)
    if not isinstance(name, str) or not name:
        found.append("NAME is not a name")
    if not callable(getattr(module, "panes", None)):
        found.append("panes is missing: core lists a surface through it")
    for fn, needs in NEEDS.items():
        if callable(getattr(module, fn, None)) and not any(callable(getattr(module, n, None)) for n in needs):
            found.append("%s needs %s" % (fn, " or ".join(needs)))
    for fn, args in FUNCTIONS.items():
        have = getattr(module, fn, None)
        if have is None:
            continue
        if not callable(have):
            found.append("%s is not a function" % fn)
            continue
        try:
            inspect.signature(have).bind({}, *args)
        except TypeError as e:
            found.append("%s can't be called as core calls it: %s" % (fn, e))
    return found


def _rows(answer, required, optional=()):
    if answer is None:
        return []
    if not isinstance(answer, list):
        return ["not a list or None"]
    found = []
    for row in answer:
        if not isinstance(row, dict):
            found.append("a row is not a dict: %r" % (row,))
            continue
        for key, kinds in required.items():
            if key not in row:
                found.append("a row has no %s: %r" % (key, row))
            elif not isinstance(row[key], kinds):
                found.append("%s is %r" % (key, row[key]))
        for key, kinds in dict(optional).items():
            if key in row and not isinstance(row[key], kinds):
                found.append("%s is %r" % (key, row[key]))
    panes = [row.get("pane") for row in answer if isinstance(row, dict)]
    if len(panes) != len(set(panes)):
        found.append("a pane is listed twice")
    return found


def _reason(answer):
    return [] if answer is None or (isinstance(answer, str) and answer) else ["not None or a reason: %r" % (answer,)]


def _pair(answer, made):
    """(what was made, None), (None, why not) or, for a start, (what was made, what went wrong after)."""
    if not isinstance(answer, tuple) or len(answer) != 2:
        return ["not a pair: %r" % (answer,)]
    got, why = answer
    if why is not None and not (isinstance(why, str) and why):
        return ["the reason is %r" % (why,)]
    if got is None:
        return [] if why else ["neither an answer nor a reason"]
    return made(got)


def _place(got):
    if not isinstance(got, dict) or not isinstance(got.get("pane"), str) or not got["pane"]:
        return ["not a pane: %r" % (got,)]
    return [] if isinstance(got.get("id"), (str, type(None))) else ["id is %r" % (got.get("id"),)]


def _pane(got):
    return [] if isinstance(got, str) and got else ["not a pane: %r" % (got,)]


def shape(name, answer):
    """What `answer`, given by the function `name`, gets wrong, as a list of sentences."""
    if name == "panes":
        return _rows(answer, PANE_ROW)
    if name == "terminals":
        return _rows(answer, TERMINAL_ROW, TERMINAL_OPTIONAL)
    if name in ("pane_ids", "terminal_ids"):
        ok = answer is None or (isinstance(answer, list) and all(isinstance(i, str) and i for i in answer))
        return [] if ok else ["not a list of ids or None: %r" % (answer,)]
    if name == "pane_sessions":
        ok = answer is None or (isinstance(answer, dict) and all(
            isinstance(p, str) and isinstance(s, (str, type(None))) for p, s in answer.items()))
        return [] if ok else ["not {pane: session or None} or None: %r" % (answer,)]
    if name == "pane_commands":
        ok = isinstance(answer, dict) and all(
            isinstance(p, str) and isinstance(argv, list) and all(isinstance(a, str) for a in argv)
            for p, argv in answer.items())
        return [] if ok else ["not {pane: argv}: %r" % (answer,)]
    if name == "placement":
        ok = answer is None or (isinstance(answer, dict) and isinstance(answer.get("surface"), str)
                                and isinstance(answer.get("pane"), str))
        return [] if ok else ["not {surface, pane} or None: %r" % (answer,)]
    if name == "here":
        return [] if answer is None else _place(answer)
    if name in ("focus", "close", "deliver"):
        return _reason(answer)
    if name == "read":
        return _pair(answer, lambda got: [] if isinstance(got, str) else ["not text: %r" % (got,)])
    if name in ("open_terminal", "start_agent"):
        return _pair(answer, _pane)
    if name == "open_terminal_beside":
        return _pair(answer, _place)
    raise ValueError("the contract has no %s" % name)


class Conformance:
    """The contract's tests. Mix into a unittest.TestCase that sets `surface`, the adapter
    module, and has `world()`, which makes a surface with at least one pane that holds an agent
    and one that holds none, and returns:

        env       an environment the surface can be asked from, outside any pane
        absent    one it can't be asked from
        agent     a pane that holds an agent
        terminal  a pane that holds none
        gone      a pane it doesn't have
        inside    optional: the environment of a process running in `agent`

    `world()` is called once for each test. A function the adapter doesn't have is not tested;
    what it must have is test_the_module_meets_the_contract."""

    def _has(self, name):
        fn = getattr(self.surface, name, None)
        if fn is None:
            self.skipTest("no %s" % name)
        return fn

    def _ask(self, name, *args):
        """An answer, checked for shape. An adapter never raises for something a surface did."""
        answer = getattr(self.surface, name)(*args)
        self.assertEqual(shape(name, answer), [], "%s%r" % (name, args[1:]))
        return answer

    def test_the_module_meets_the_contract(self):
        self.assertEqual(problems(self.surface), [])

    def test_every_pane_is_listed_whether_or_not_it_holds_an_agent(self):
        w = self.world()
        listed = None
        for name in ("pane_ids", "pane_sessions"):
            if not hasattr(self.surface, name):
                continue
            ids = set(self._ask(name, w["env"]))
            self.assertLessEqual({w["agent"], w["terminal"]}, ids, name)
            self.assertNotIn(w["gone"], ids, name)
            self.assertIn(listed, (None, ids), "pane_ids and pane_sessions list different panes")
            listed = ids

    def test_agent_panes_and_terminals_are_listed_apart(self):
        w = self.world()
        agents = [row["pane"] for row in self._ask("panes", w["env"])]
        self.assertIn(w["agent"], agents)
        self.assertNotIn(w["terminal"], agents)
        if hasattr(self.surface, "terminals"):
            terminals = [row["pane"] for row in self._ask("terminals", w["env"])]
            self.assertIn(w["terminal"], terminals)
            self.assertNotIn(w["agent"], terminals)

    def test_the_callers_own_pane_is_not_among_the_terminals(self):
        w = self.world()
        self._has("terminals")
        if not w.get("inside") or not hasattr(self.surface, "placement"):
            self.skipTest("no way to be inside a pane")
        own = self.surface.placement(w["inside"])["pane"]
        self.assertNotIn(own, [row["pane"] for row in self._ask("terminals", w["inside"])])

    def test_every_listed_terminals_id_is_among_the_terminal_ids(self):
        w = self.world()
        self._has("terminal_ids")
        ids = self._ask("terminal_ids", w["env"])
        for row in self._ask("terminals", w["env"]):
            if row.get("id"):
                self.assertIn(row["id"], ids)

    def test_placement_is_the_pane_the_caller_runs_in_and_none_outside_one(self):
        w = self.world()
        self._has("placement")
        self.assertIsNone(self._ask("placement", w["env"]))
        self.assertIsNone(self._ask("placement", w["absent"]))
        if w.get("inside"):
            self.assertEqual(self._ask("placement", w["inside"]), {"surface": self.surface.NAME, "pane": w["agent"]})

    def test_here_is_the_pane_it_is_given_when_the_surface_has_it(self):
        w = self.world()
        self._has("here")
        self.assertEqual(self._ask("here", w["env"], w["agent"])["pane"], w["agent"])
        self.assertIsNone(self._ask("here", w["env"], w["gone"]))
        self._ask("here", w["env"], None)  # the focused pane, or None: either is an answer

    def test_a_surface_that_cant_be_asked_answers_none_or_why_and_never_raises(self):
        w = self.world()
        env = w["absent"]
        for name in ("panes", "pane_ids", "pane_sessions", "terminals", "terminal_ids"):
            if hasattr(self.surface, name):
                self.assertIsNone(self._ask(name, env), name)
        if hasattr(self.surface, "pane_commands"):
            self.assertEqual(self._ask("pane_commands", env, [w["agent"]]), {})
        if hasattr(self.surface, "here"):
            self.assertIsNone(self._ask("here", env, w["agent"]))
        for name, args in (("focus", (w["agent"],)), ("close", (w["terminal"],)), ("deliver", (w["agent"], "x"))):
            if hasattr(self.surface, name):
                self.assertIsInstance(self._ask(name, env, *args), str, name)
        for name, args in (("read", (w["agent"], 10)), ("open_terminal", ()), ("open_terminal_beside", (w["agent"],)),
                           ("start_agent", ("true", [], "/", "x"))):
            if hasattr(self.surface, name):
                got, why = self._ask(name, env, *args)
                self.assertIsNone(got, name)
                self.assertIsInstance(why, str, name)

    def test_a_pane_it_doesnt_have_is_a_reason_not_an_error(self):
        w = self.world()
        for name, args in (("focus", ()), ("close", ()), ("deliver", ("x",))):
            if hasattr(self.surface, name):
                self.assertIsInstance(self._ask(name, w["env"], w["gone"], *args), str, name)
        if hasattr(self.surface, "read"):
            self.assertIsNone(self._ask("read", w["env"], w["gone"], 10)[0])

    def test_going_to_a_pane_reading_it_and_typing_into_its_agent_answer_none(self):
        w = self.world()
        if hasattr(self.surface, "focus"):
            self.assertIsNone(self._ask("focus", w["env"], w["agent"]))
            self.assertIsNone(self._ask("focus", w["env"], w["terminal"]))
        if hasattr(self.surface, "read"):
            text, why = self._ask("read", w["env"], w["agent"], 10)
            self.assertIsInstance(text, str)
            self.assertIsNone(why)
        if hasattr(self.surface, "deliver"):
            self.assertIsNone(self._ask("deliver", w["env"], w["agent"], "go 3@1"))

    def test_closing_a_pane_answers_none(self):
        w = self.world()
        self._has("close")
        self.assertIsNone(self._ask("close", w["env"], w["terminal"]))

    def test_a_new_terminal_is_a_pane(self):
        w = self.world()
        self._has("open_terminal")
        pane, why = self._ask("open_terminal", w["env"])
        self.assertIsInstance(pane, str)
        self.assertIsNone(why)

    def test_a_terminal_beside_an_agent_or_beside_none_is_a_pane_with_its_id(self):
        w = self.world()
        self._has("open_terminal_beside")
        for beside in (w["agent"], None):
            made, why = self._ask("open_terminal_beside", w["env"], beside)
            self.assertIsInstance(made, dict, beside)
            self.assertIsNone(why)

    def test_a_started_agent_is_a_pane(self):
        w = self.world()
        self._has("start_agent")
        pane, why = self._ask("start_agent", w["env"], "true", ["--role", "dev"], "/", "dev")
        self.assertIsInstance(pane, str)
        self.assertIsNone(why)
