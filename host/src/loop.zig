//! The host: the long-running process that owns the terminals.
//!
//! It is one thread around one call, `poll`. The host hands `poll` every file descriptor it cares
//! about and sleeps until one of them has something: a new client on the socket, typing from the
//! client, or output from a program. It deals with that and asks again. Because only one thing
//! happens at a time there are no locks, and a bug happens the same way twice.
//!
//! The host holds any number of terminals, grouped into workspaces, and shows one at a time. What each program prints
//! goes through a parser (`vt.zig`) into that terminal's screen model (`screen.zig`), whether
//! or not anyone is looking. After each round of `poll` the host puts together a frame, the
//! screen of the terminal in view with the status line under it, and the renderer
//! (`render.zig`) sends the client whatever its terminal needs to match.
//!
//! What the client types goes to the terminal in view, except a key pressed with alt held or
//! after the prefix (`keys.zig`), which is boxstep's: see `held`. While boxstep draws a screen of
//! its own over the terminal (a list, the keys page), the bare keys are boxstep's too: see `bare`.
//!
//! Programs that are not clients can ask the host things and tell it things over the same
//! socket: see `call`. That is how the rest of boxstep learns what the host holds.
const std = @import("std");
const c = std.c;
const sys = @import("sys.zig");
const proto = @import("proto.zig");
const pty = @import("pty.zig");
const vt = @import("vt.zig");
const screen_zig = @import("screen.zig");
const Screen = screen_zig.Screen;
const Cell = screen_zig.Cell;
const render = @import("render.zig");
const width = @import("width.zig");
const carry = @import("carry.zig");
const handover = @import("handover.zig");
const keys_zig = @import("keys.zig");
const row_zig = @import("row.zig");
const page_zig = @import("page.zig");
const look = @import("look.zig");
const style_zig = @import("style.zig");
const list_zig = @import("list.zig");
const card_zig = @import("card.zig");
const box_zig = @import("box.zig");
const line_zig = @import("line.zig");

pub const ServeError = error{ TooLong, NoHome, AlreadyRunning, SocketFailed, BadResume };

const alloc = std.heap.c_allocator;

const Client = struct {
    fd: c_int,
    decoder: proto.Decoder = .{},
    /// What this client's terminal shows now. It has no size until the client says its own.
    shown: render.Shown = .{ .alloc = alloc },
    /// The colors its window can show, and what boxstep's looks are in them. A client of a host up
    /// to 0.13.0 never says: until one does, it is what the host itself was started from.
    colors: look.Colors,
    looks: look.Table,

    fn on(fd: c_int, colors: look.Colors, palette: look.Palette) Client {
        return .{ .fd = fd, .colors = colors, .looks = look.table(palette, colors) };
    }

    fn send(self: *const Client, kind: proto.Kind, payload: []const u8) bool {
        return sendTo(self.fd, kind, payload);
    }
};

fn sendTo(fd: c_int, kind: proto.Kind, payload: []const u8) bool {
    sys.writeAll(fd, &proto.header(kind, payload.len)) catch return false;
    sys.writeAll(fd, payload) catch return false;
    return true;
}

/// Something that has connected and not yet sent a whole message. Its first message says what
/// it is: a size makes it the client, a call gets an answer and a goodbye. Until then it might
/// only be another host checking whether this one is alive, which must not push a client out.
const Caller = struct {
    fd: c_int,
    decoder: proto.Decoder = .{},
};

/// A named group of terminals that belong to one piece of work: a folder, the agents working
/// in it and the shells beside them. Every terminal is in exactly one. A workspace lasts as
/// long as it has a terminal.
const Workspace = struct {
    name: sys.Path,
    folder: sys.Path,
    /// Its terminal that was last in view, to come back to.
    last: ?*Term = null,
};

/// One terminal: a program on a PTY, and what its screen shows.
const Term = struct {
    pty: pty.Terminal,
    screen: Screen,
    parser: vt.Parser = .{},
    workspace: *Workspace,
    /// What it was started as, for the status line: the program's name.
    name: [32]u8 = undefined,
    name_len: usize = 0,
    /// The agent session running in it, as boxstep's hooks reported it. Empty for none.
    session: [128]u8 = undefined,
    session_len: usize = 0,
    /// What that agent is doing, as its harness's hooks last said.
    status: Status = .unknown,
    /// True when `status` is the host's own guess, made from a key it carried, and not what
    /// a hook said. See `guess`.
    guessed: bool = false,
    /// It has been hung up on and he has left it: he closed it, or a host of a version before ran
    /// a list or a card in it. Until it has ended it is not on the status row or in a list, and is
    /// never where a workspace opens or where back lands.
    leaving: bool = false,
    /// Which of his visits to a terminal was the last to this one; 0 for none. Back goes by it.
    visited: u64 = 0,
    /// When a program he closed that has not ended by itself is killed, on `now`'s clock; 0 for none.
    kill_at: i64 = 0,
    /// What runs here once its program has ended.
    again: ?Again = null,
    /// It is running that: one that fails at once ended a session, and the sentence says so.
    renewed: bool = false,
    /// False from when its agent finishes a turn out of the operator's sight until the
    /// terminal is next in view: the difference between `ready` and `idle`.
    looked: bool = true,
    /// When what its agent is doing last changed, in seconds since 1970: what has been ready
    /// longest is shown first.
    since: i64 = 0,
    /// False from when a hook says it stopped until the store has next been heard from. Until
    /// then it is not counted as `ready`: the store may be about to say it `asked`, and a
    /// count must not go up and back.
    settled: bool = true,
    /// A shell: the agent whose view he came into it from, which is where up goes from it.
    via: list_zig.Id = .{},
    /// The agent he started it for. Until the store says which session is that agent's, this is
    /// how its terminal is known.
    meant: list_zig.Id = .{},
    /// A session has run in it.
    held: bool = false,
    /// No session has checked in by the deadline. The host cannot tell why.
    waiting: bool = false,
    /// When it was opened on `now`'s clock. Older hosts omit this at handover.
    opened: i64 = 0,
    /// What was typed and its program has not taken yet, from `owed_from` on.
    owed: render.Out = .{ .alloc = alloc },
    owed_from: usize = 0,

    /// Past this what is typed to a program that does not read is dropped.
    const owed_most = 16 * 1024 * 1024;

    /// Everything typed to the program goes through here. INVARIANT: it never waits. A program
    /// that does not read must not stop the host, and with it every other terminal.
    fn give(self: *Term, bytes: []const u8) void {
        const taken = if (self.owed.len == 0) sys.offer(self.pty.master, bytes) else 0;
        const rest = bytes[taken..];
        if (rest.len == 0 or self.owed.len + rest.len > owed_most) return;
        self.owed.add(rest);
        self.owed.failed = false; // out of memory: this much is lost, and the next key is not
    }

    /// The program can take more of what it is owed.
    fn giveOwed(self: *Term) void {
        self.owed_from += sys.offer(self.pty.master, self.owed.slice()[self.owed_from..]);
        if (self.owed_from < self.owed.len) return;
        self.owed.deinit();
        self.owed = .{ .alloc = alloc };
        self.owed_from = 0;
    }

    /// Its name is its program's.
    fn callIt(self: *Term, run: [*:null]const ?[*:0]const u8) void {
        const name = std.fs.path.basename(std.mem.span(run[0].?));
        self.name_len = @min(name.len, self.name.len);
        @memcpy(self.name[0..self.name_len], name[0..self.name_len]);
    }

    fn startupDeadline(self: *const Term) ?i64 {
        if (self.meant.tag == .none or self.held or self.waiting or self.leaving or self.again != null or self.opened == 0) return null;
        return self.opened + 5000;
    }

    /// It is an agent's terminal, and not a shell of his: a session is in it, or is to be.
    fn isAgents(self: *const Term) bool {
        return self.session_len > 0 or self.meant.tag != .none;
    }

    /// What a key the operator pressed does to an agent's status, when no hook will say.
    ///
    /// A harness reports that its agent started working, asked a question, or stopped. It
    /// reports nothing when the operator interrupts: after esc the last hook still says
    /// "working", and after a permission question is answered it still says "blocked" until
    /// something else happens. The host carries those keys, so it can guess:
    ///
    ///   esc alone, to an agent working or blocked    -> probably idle
    ///   enter or a printed key, to one blocked       -> probably working (the question was answered)
    ///
    /// A guess is marked as one, and the next hook replaces it.
    fn guess(self: *Term, keys: []const u8) void {
        if (self.session_len == 0 or keys.len != 1) return;
        const key = keys[0];
        const to: Status = switch (self.status) {
            .working => if (key == 0x1b) .idle else return,
            .blocked => if (key == 0x1b) .idle else if (key == '\r' or (key >= 0x20 and key < 0x7f)) .working else return,
            else => return,
        };
        self.status = to;
        self.guessed = true;
    }
};

/// What a terminal emulator puts round a paste, for a program that asked it to.
const paste_start = "\x1b[200~";
const paste_stop = "\x1b[201~";

/// The lists the host draws over the terminal in view. The last is one agent's view: the same
/// list, with that agent's rows (`Host.viewed`).
/// `roles` is what a new agent, or a shell, is chosen from, and `places` is where it starts.
const List = enum { threads, agents, agent, roles, places };

/// What boxstep draws over the terminal in view, the topmost of it. Under any of them a bare
/// key is boxstep's.
/// Where what is pasted goes.
const PasteTo = enum { program, find, line, name, nowhere };

const Over = enum { nothing, looking_back, list, card, keys, naming, asking };

/// The box that asks before a terminal closes, or before its agent's session ends for a new one.
const Asking = struct { what: enum { close, restart } = .close, term: *Term, state: box_zig.State = .{} };

/// A terminal whose agent he restarted: its program has been hung up on, and this runs in its place.
/// INVARIANT: not before the old session's processes are gone. The store would find it running
/// still, and the new session would be placed as another agent's.
const Again = struct {
    launch: std.json.Parsed(LaunchFact),
    agent: list_zig.Id,
    /// The processes in front when it was hung up on, when they are not the program's own: an agent
    /// he ran in a shell outlives the shell by a moment. 0 for none.
    group: c.pid_t = 0,
    /// The program has ended. It is not waited for yet, so that its id is not given to another.
    over: bool = false,
    /// He closed the terminal after all.
    off: bool = false,
};

/// The line on the status row that a shell is renamed on.
const Naming = struct { term: *Term, line: line_zig.State = .{} };

/// The card a discuss sent him from.
const Discussed = struct { id: list_zig.Id, from: ?List, viewed: list_zig.Id };

/// An agent he started, on its way to a terminal.
/// INVARIANT: nothing is shown until its program has run a moment, so one that can't be run
/// leaves him where he pressed the key, with the reason on the row.
const Starting = struct {
    /// The agent, or for a new one its role.
    agent: list_zig.Id,
    /// The workspace he chose for a new one, or empty for the one of the folder he chose.
    in: list_zig.Id = .{},
    /// The terminal its session is in, by id, when that is to end first; 0 for none.
    again: u64 = 0,
    /// He asked for it from its row, and stays there.
    stay: bool = false,
    term: ?*Term = null,
    show_at: i64 = 0,
};

/// A new agent, or a shell, while he chooses what and where.
const New = struct {
    /// alt+a opened the list of roles, so left from it is the terminal and not the agents list.
    by_key: bool = true,
    /// What is to start: a role, or a shell.
    what: list_zig.Id = .{},
    fingerprint: [64:0]u8 = @splat(0),
    choosing_identity: bool = false,
    identity: list_zig.Id = .{},
    home: sys.Path = .{},
    /// The folder he has gone into, or null on the list of workspaces.
    path: ?sys.Path = null,
    /// The names of the folders in it, in order, once they have been read.
    folders: []const []const u8 = &.{},
    folders_text: []const u8 = "",
    read: bool = false,
    /// The folder he came up out of: the cursor goes on it.
    out_of: ?list_zig.Id = null,

    fn forget(self: *New) void {
        alloc.free(self.folders);
        alloc.free(self.folders_text);
        self.folders = &.{};
        self.folders_text = "";
        self.read = false;
        self.out_of = null;
    }

    /// `dev`, or `a shell`, as the titles and the row that starts it say it.
    fn name(self: *const New) []const u8 {
        return if (self.what.tag == .role) self.what.text() else "a shell";
    }
};
const start_wait = 400;
/// A program that ends within this, with no session heard of, did not start.
const start_failed = 15_000;

/// How long a program he closed may take to end, in ms, before it is killed.
const close_wait = 5000;

/// One row of a list before it is in its section, with what orders it there.
const Listed = struct {
    section: usize,
    thing: Thing,
    row: list_zig.Row,

    /// INVARIANT: BOX-14 AC21. Inside a section the order is `Thing.before`, the status row's.
    fn before(_: void, a: Listed, b: Listed) bool {
        if (a.section != b.section) return a.section < b.section;
        return Thing.before({}, a.thing, b.thing);
    }
};

/// The list as a host that takes over is told of it. What he had chosen and the folder he was in
/// are not carried, so where a new agent starts is the list before it again.
fn carried(kind: List) []const u8 {
    return @tagName(if (kind == .places) .roles else kind);
}

// The sections with a meaning of their own, the same in every list.
const pinned_section: list_zig.Section = .{ .name = row_zig.pin_mark ++ " pinned", .look = .pinned };
const ready_section: list_zig.Section = .{ .name = "ready for you", .look = .ready };
const ruled_section: list_zig.Section = .{ .name = "ruled, not done", .look = .moving };

/// Sorts the rows and hands each section its own, in the order of `names`.
fn sectioned(arena: std.mem.Allocator, names: []const list_zig.Section, found: []Listed) []const list_zig.Section {
    std.mem.sort(Listed, found, {}, Listed.before);
    const rows = arena.alloc(list_zig.Row, found.len) catch return &.{};
    const sections = arena.alloc(list_zig.Section, names.len) catch return &.{};
    var at: usize = 0;
    for (names, 0..) |name, s| {
        const from = at;
        while (at < found.len and found[at].section == s) : (at += 1) rows[at] = found[at].row;
        sections[s] = .{ .name = name.name, .look = name.look, .rows = rows[from..at] };
    }
    return sections;
}

/// A word and how long it has been so, as a list's row says it: `asked 14m`. The word alone
/// when the time is not known.
fn ago(arena: std.mem.Allocator, word: []const u8, since: f64, at: i64) []const u8 {
    if (since <= 0) return word;
    const secs: u64 = @intFromFloat(@max(@as(f64, @floatFromInt(at)) - since, 0));
    const sizes = [_]struct { u64, []const u8 }{ .{ 86400, "d" }, .{ 3600, "h" }, .{ 60, "m" } };
    for (sizes) |size| {
        if (secs >= size[0]) return std.fmt.allocPrint(arena, "{s} {d}{s}", .{ word, secs / size[0], size[1] }) catch word;
    }
    // Under a minute is not counted in seconds: a row would change at every answer from the store.
    return std.fmt.allocPrint(arena, "{s} <1m", .{word}) catch word;
}

/// What an agent is doing.
const Status = enum {
    unknown,
    working,
    /// Waiting on an answer to a question of its own, such as a permission.
    blocked,
    idle,

    fn named(name: []const u8) ?Status {
        return std.meta.stringToEnum(Status, name);
    }
};

/// What an agent is doing, in the one word the operator is shown.
const Word = enum {
    none,
    working,
    asked,
    paused,
    waiting,
    ready,
    idle,

    fn mark(self: Word) row_zig.Mark {
        return switch (self) {
            .asked, .paused, .waiting, .ready => .ready,
            .working => .moving,
            .idle, .none => .none,
        };
    }
};

/// What `boxstep overview --json` says: every thread and agent the operator is shown, as the
/// store knows them, and what is pinned. What an agent's session is doing, and where a screen
/// puts a thing, are the host's own to add.
const Exchange = struct {
    delivery: []const u8 = "",
    key: []const u8,
    id: []const u8,
    requester: []const u8,
    recipient: []const u8,
    state: []const u8,
    count: usize,
    version: u32 = 0,
    messages: []const struct { from: []const u8, kind: []const u8, text: []const u8, artifacts: []const []const u8 = &.{} } = &.{},
};
const Facts = struct {
    consultations: []const Exchange = &.{},
    consultations_unavailable: bool = false,
    version: u32 = 0,
    pins: u32 = 0,
    threads: []const ThreadFact = &.{},
    agents: []const AgentFact = &.{},
};
const ThreadFact = struct {
    agent: []const u8,
    number: []const u8,
    /// `go` or `ask`.
    kind: []const u8 = "ask",
    /// `asked`, `blocked`, `ruled`, `done` or `dropped`. A row with another is not shown.
    state: []const u8,
    title: []const u8 = "",
    pinned_at: ?f64 = null,
    /// Whose pin `pinned_at` is: `thread`, or `agent` for one that asks and whose agent is pinned.
    pin: ?[]const u8 = null,
    /// Since when it has been in its state.
    since: f64 = 0,
    /// It asks, or it is a pinned outcome not yet seen: what the status row counts.
    ready: bool = false,
    session: ?[]const u8 = null,
    /// How many events the store holds for it: any change to the thread moves it.
    rev: u64 = 0,
    version: u32 = 1,
    /// The open threads that wait on it.
    holds_up: []const Ref = &.{},

    const Ref = struct { agent: []const u8, number: []const u8 };

    /// Whether two answers from the store say the same of a thread, so that what is held beside
    /// one of them (its card) still stands.
    fn same(a: ThreadFact, b: ThreadFact) bool {
        if (a.rev != b.rev or a.version != b.version or a.ready != b.ready or a.pinned_at != b.pinned_at) return false;
        if (!std.mem.eql(u8, a.state, b.state) or !std.mem.eql(u8, a.session orelse "", b.session orelse "")) return false;
        if (a.holds_up.len != b.holds_up.len) return false;
        for (a.holds_up, b.holds_up) |x, y| {
            if (!std.mem.eql(u8, x.agent, y.agent) or !std.mem.eql(u8, x.number, y.number)) return false;
        }
        return true;
    }
};
const AgentFact = struct {
    can_request: bool = false,
    handle: []const u8,
    session: ?[]const u8 = null,
    pinned_at: ?f64 = null,
    asked: u32 = 0,
    /// Since when the oldest of its threads that ask has asked.
    asked_since: ?f64 = null,
    workspace: ?[]const u8 = null,
};
/// The `version` of `boxstep overview --json` this host reads. Another is shown as not known.
const facts_version = 1;

/// What `boxstep card <handle> <n> --json` says: one thread, whole, as facts.
const CardFact = struct {
    version: u32 = 0,
    thread: ThreadFact,
    options: []const struct { key: ?[]const u8 = null, label: ?[]const u8 = null } = &.{},
    text: []const struct { name: ?[]const u8 = null, text: []const u8 = "" } = &.{},
    context: []const struct { at: ?f64 = null, text: ?[]const u8 = null } = &.{},
    ruling: ?struct { said: ?[]const u8 = null, choice: ?[]const u8 = null } = null,
    dropped: ?struct { reason: ?[]const u8 = null, said: ?[]const u8 = null } = null,
    waits_on: ?struct { text: []const u8 = "", agent: ?[]const u8 = null, number: ?[]const u8 = null } = null,
    outcome: ?[]const u8 = null,
};
const card_version = 1;

/// What `boxstep line ... --json` says: the line to type, and the session to type it into.
const LineFact = struct { version: u32 = 0, line: []const u8, session: []const u8 };
const line_version = 1;

/// The card that is drawn: one thread, what the store said of it, and what he has done on it.
const Carded = struct {
    exchange: ?std.json.Parsed(Exchange) = null,
    id: list_zig.Id,
    agent: [40:0]u8 = @splat(0),
    number: [16:0]u8 = @splat(0),
    /// Where leaving it goes: the list he came from, or the terminal under it.
    from: ?List,
    /// INVARIANT: I-C. What is on screen is this, and an answer names this version, never a newer
    /// one the overview has.
    facts: ?std.json.Parsed(CardFact) = null,
    /// It is to be read, or read again.
    due: bool = true,
    /// The last time it was read, it could not be.
    failed: bool = false,
    /// Its outcome was on show, and the store has been told so.
    saw: bool = false,
    state: card_zig.State = .{},

    fn ofAgent(self: *const Carded) []const u8 {
        return std.mem.sliceTo(&self.agent, 0);
    }
    fn ofNumber(self: *const Carded) []const u8 {
        return std.mem.sliceTo(&self.number, 0);
    }
};

/// What he typed on a thread's card and has not sent. It is kept until it is, or the host ends.
const Draft = struct { id: list_zig.Id, answer: line_zig.State, discuss: line_zig.State };

/// The answer being made: `boxstep line` is running for it.
const Making = struct { id: list_zig.Id, version: u32, verb: card_zig.Verb };

/// An answer that was typed into its agent's terminal and that the store does not show yet.
/// INVARIANT: it is a fact on the card and never a lock that lasts: an agent may never record it.
const Sent = struct {
    id: list_zig.Id,
    version: u32,
    session: []u8,
    line: []u8,
    /// Since when the agent has not been working, on `now`'s clock.
    quiet_from: i64,
    /// The agent has been quiet for `sent_wait` and the thread still asks: it is offered again.
    overdue: bool = false,

    fn free(self: Sent) void {
        alloc.free(self.session);
        alloc.free(self.line);
    }
};
/// What `boxstep launch <handle> --json` says: what starts a session for an agent, and where.
const LaunchFact = struct {
    version: u32 = 0,
    run: []const []const u8 = &.{},
    /// The agent's workspace, or null for one that has been in none.
    workspace: ?[]const u8 = null,
    folder: []const u8 = "",
};
const launch_version = 1;

/// What `boxstep roles --json` says: the roles a session can be started in.
const RolesFact = struct { version: u32 = 0, roles: []const []const u8 = &.{}, identities: []const []const u8 = &.{}, fingerprints: []const []const u8 = &.{} };
const roles_version = 1;

/// How long an agent may be quiet, in ms, with an answer it was sent not in the store.
const sent_wait = 5000;
/// The shape of the cursor on a line of the card's, as DECSCUSR numbers them. INVARIANT: BOX-15 AC40. It does not blink.
const steady_underline = 4;

/// One thing that is ready for the operator, as the status row shows it.
const Thing = struct {
    pinned: bool,
    /// When it was pinned, or else since when it has been ready.
    order: f64,
    /// What settles two things of one time: whose it is, and its number.
    whose: []const u8 = "",
    number: u64 = 0,
    said: []const u8,
    about: []const u8,
    /// An agent's terminal, to go to. 0 for a thread.
    terminal: u64 = 0,
    /// A pinned thread that closed: showing it is seeing how it came out.
    outcome: ?struct { agent: []const u8, number: []const u8, state: []const u8 } = null,

    /// INVARIANT: BOX-14 AC21. The one order: the status row steps in it and a list's rows are
    /// in it. It is total, so two things of one time never change places.
    fn before(_: void, a: Thing, b: Thing) bool {
        if (a.pinned != b.pinned) return a.pinned;
        if (a.order != b.order) return a.order < b.order;
        // Of one time, a thread before an agent, as the row has always stepped.
        if ((a.terminal == 0) != (b.terminal == 0)) return a.terminal == 0;
        return switch (std.mem.order(u8, a.whose, b.whose)) {
            .lt => true,
            .gt => false,
            .eq => a.number < b.number,
        };
    }
};

/// The things the operator is stepping through on the status row, as they were when he began:
/// nothing reorders under him.
const Show = struct {
    arena: std.heap.ArenaAllocator,
    things: []Thing,
    at: usize = 0,
};

/// One run of `boxstep`, whose output the host is collecting from a pipe.
const Job = struct {
    /// What a run is for. There is one slot for each (`Host.jobs`), so runs of two kinds go side
    /// by side and never two of one.
    const Kind = enum {
        overview,
        change,
        /// One thread, whole, for the card that is drawn.
        card,
        /// The line that carries his answer.
        line,
        /// What starts an agent.
        launch,
        /// The roles a new agent can have.
        roles,
        /// The folders in one. The host's own, and not a run of boxstep.
        folders,

        /// A query that takes longer than this, in ms, is ended. INVARIANT: a change never is.
        fn limit(kind: Kind) ?i64 {
            return switch (kind) {
                .overview, .card, .roles => 10_000,
                .folders => 60_000, // macOS may be asking him whether it may be read
                .line, .launch => 5_000,
                .change => null,
            };
        }
    };
    const kinds = std.enums.values(Kind);

    pid: c.pid_t,
    /// -1 once it has printed all it will; it is then waited for.
    fd: c_int,
    started: i64,
    /// How many changes had been started when it was: an answer older than a change is not used.
    gen: u32,
    said: render.Out = .{ .alloc = alloc },
    over: bool = false,
    /// The change it makes, for the log.
    what: []const u8 = "",
};

/// A change to the store the operator made with a key: the host asks `boxstep` to make it.
const Change = struct {
    verb: enum { pin, unpin, seen },
    agent: [40:0]u8 = @splat(0),
    number: [16:0]u8 = @splat(0),
};

/// How long after one answer from `boxstep overview` the host asks again, in ms.
const ask_every = 2000;
/// How often the style file is read again while a window is attached, in ms.
const style_every = 500;
/// The most a style file may hold and still be read.
const style_most = 16 * 1024;

/// What the style file was when it was last read.
const StyleFile = union(enum) {
    none,
    unreadable,
    text: []const u8,

    fn same(a: StyleFile, b: StyleFile) bool {
        if (a == .text and b == .text) return std.mem.eql(u8, a.text, b.text);
        return std.meta.activeTag(a) == std.meta.activeTag(b);
    }
};

/// The most a run may print and still be read.
const said_most = 1024 * 1024;

fn wall() i64 {
    var ts: c.timespec = undefined;
    _ = c.clock_gettime(.REALTIME, &ts);
    return ts.sec;
}

/// Milliseconds on a clock that only goes forward, and stands still while the machine sleeps: a run
/// that slept with it has not taken too long.
fn now() i64 {
    var ts: c.timespec = undefined;
    _ = c.clock_gettime(if (@hasField(c.clockid_t, "UPTIME_RAW")) .UPTIME_RAW else .MONOTONIC, &ts); // macOS, Linux
    return @as(i64, ts.sec) * 1000 + @divTrunc(@as(i64, ts.nsec), std.time.ns_per_ms);
}

fn sockaddr(path: *const sys.Path) error{TooLong}!c.sockaddr.un {
    var addr: c.sockaddr.un = undefined;
    @memset(std.mem.asBytes(&addr), 0);
    addr.family = c.AF.UNIX;
    if (@hasField(c.sockaddr.un, "len")) addr.len = @sizeOf(c.sockaddr.un);
    // The kernel's limit on a socket's path is short (104 bytes on macOS, 108 on Linux).
    if (path.len >= addr.path.len) return error.TooLong;
    @memcpy(addr.path[0..path.len], path.slice());
    return addr;
}

pub fn connect(path: *const sys.Path) ?c_int {
    const addr = sockaddr(path) catch return null;
    const fd = c.socket(c.AF.UNIX, c.SOCK.STREAM, 0);
    if (fd < 0) return null;
    if (c.connect(fd, @ptrCast(&addr), @sizeOf(c.sockaddr.un)) != 0) {
        _ = c.close(fd);
        return null;
    }
    sys.closeOnExec(fd);
    return fd;
}

fn listenOn(path: *const sys.Path) ServeError!c_int {
    // A socket file can outlive the host that made it. If something answers on it, a host is
    // running and this one must not take its place. If nothing does, the file is left over.
    if (connect(path)) |live| {
        _ = c.close(live);
        return error.AlreadyRunning;
    }
    _ = c.unlink(path.z());
    const addr = try sockaddr(path);
    const fd = c.socket(c.AF.UNIX, c.SOCK.STREAM, 0);
    if (fd < 0) return error.SocketFailed;
    // Only this person may connect: the socket is made with no access for anyone else.
    const before = c.umask(0o177);
    const bound = c.bind(fd, @ptrCast(&addr), @sizeOf(c.sockaddr.un));
    _ = c.umask(before);
    if (bound != 0 or c.listen(fd, 4) != 0) {
        _ = c.close(fd);
        return error.SocketFailed;
    }
    sys.closeOnExec(fd);
    return fd;
}

fn shell() [*:0]const u8 {
    if (c.getenv("SHELL")) |named| {
        if (named[0] == '/') return named;
    }
    return "/bin/sh";
}

/// Letters, digits, `-`, `_` and `.`, not starting with a dot: a name that is safe to show, to
/// put in an environment variable and to type.
fn validName(name: []const u8) bool {
    if (name.len == 0 or name.len > 64 or name[0] == '.') return false;
    for (name) |ch| {
        if (!std.ascii.isAlphanumeric(ch) and ch != '-' and ch != '_' and ch != '.') return false;
    }
    return true;
}

/// Everything the host knows.
/// A program and its arguments as exec wants them: each word ending in a zero byte, and a null
/// after the last. `argv` is null when there was no memory for them.
const Words = struct {
    arena: std.heap.ArenaAllocator,
    argv: ?[*:null]const ?[*:0]const u8 = null,

    fn of(run: []const []const u8) Words {
        var words: Words = .{ .arena = .init(alloc) };
        const in = words.arena.allocator();
        const argv = in.allocSentinel(?[*:0]const u8, run.len, null) catch return words;
        for (run, argv) |word, *to| to.* = (in.dupeSentinel(u8, word, 0) catch return words).ptr;
        words.argv = argv.ptr;
        return words;
    }

    fn free(self: Words) void {
        self.arena.deinit();
    }
};

const Host = struct {
    state: sys.Path,
    workspaces: []*Workspace = &.{},
    /// The terminals of every workspace, in the order they were opened.
    terms: []*Term = &.{},
    /// Which of them is in view.
    active: usize = 0,
    client: ?Client = null,
    callers: []*Caller = &.{},
    /// The client's window, as last told. Terminals get every row but the status line's.
    rows: u16 = 24,
    cols: u16 = 80,
    /// Set while looking back through the scrollback of the terminal in view: the line, counted
    /// from the oldest one kept, that is at the top of the window. Typing then moves the view
    /// and does not reach the program.
    scroll: ?usize = null,
    /// Something in view may have changed since the client was last drawn.
    dirty: bool = false,
    /// Set when the host is over: the code to exit with.
    done: ?u8 = null,
    /// Set by an `upgrade` call: the program this host is to become, and the caller waiting to
    /// hear how that went. Acted on at the end of the round (`serve`), not inside the call.
    becoming: ?sys.Path = null,
    becoming_for: c_int = -1,
    /// The thread's card drawn over the terminal in view.
    /// INVARIANT: a card and a list are never drawn at once.
    card: ?Carded = null,
    drafts: []*Draft = &.{},
    making: ?Making = null,
    /// The answers sent and not yet seen in the store; the oldest gives way.
    sent: [16]?Sent = @splat(null),
    sent_next: usize = 0,
    /// The list drawn over the terminal in view.
    listed: ?List = null,
    /// What he has done in each list. It is kept while he is in a row he went into; a list he
    /// opens afresh starts on its first row.
    list_state: [std.enums.values(List).len]list_zig.State = @splat(.{}),
    /// The agent the view is of, as its row in the agents list names it.
    viewed: list_zig.Id = .{},
    /// A terminal a host of a version before ran a list or a card in: hung up on once this host
    /// is in its place (`serve`).
    leftover: ?*Term = null,
    /// The terminal the operator is on: the one in view, whatever is drawn over it.
    on: ?*Term = null,
    /// How many times he has come to a terminal from another.
    visits: u64 = 0,
    /// Where back goes instead, once: the card he discussed, while he is in the terminal that
    /// sent him to. INVARIANT: BOX-17 AC16.
    discussed: ?Discussed = null,
    /// Asked over the terminal in view, and gone when another comes into view. A restart is asked
    /// over a list too.
    /// INVARIANT: at most one of these two is set, and neither with a card or the keys page.
    asking: ?Asking = null,
    naming: ?Naming = null,
    /// One at a time: a second press while one is on its way does nothing.
    starting: ?Starting = null,
    new: New = .{},
    /// The roles boxstep last named, whether they are to be asked for, and whether that failed.
    roles: ?std.json.Parsed(RolesFact) = null,
    roles_due: bool = false,
    roles_failed: bool = false,
    /// The keys page is drawn over the terminal in view.
    keys_page: bool = false,
    /// Inside a bracketed paste, and how much of the mark that ends it has come.
    pasting: bool = false,
    paste_end: usize = 0,
    /// The paste began over a list: it is text for the find line, or nothing.
    paste_to: PasteTo = .program,
    /// alt+/ was typed: the next key is boxstep's.
    prefix: bool = false,
    /// What `boxstep overview --json` last said; null when it has not said. A stand-in for a
    /// `ReadyChanged` event from the store, which boxstep does not send yet: the host asks every
    /// `ask_every` ms while a window is attached, and after every change it makes.
    facts: ?std.json.Parsed(Facts) = null,
    /// The answer `facts` was read from, as it was printed: what an upgrade carries across.
    facts_text: []u8 = &.{},
    /// The last time it was asked, it could not say: the row shows `?`, which must never look
    /// like nothing ready.
    facts_failed: bool = false,
    /// The runs of `boxstep` going on now, one slot for each kind: see `running`.
    jobs: [Job.kinds.len]?Job = @splat(null),
    /// When to ask next, on `now`'s clock.
    ask_due: i64 = 0,
    /// Why it could not be read, as last written to host.log.
    ask_why: [200]u8 = undefined,
    ask_why_len: usize = 0,
    /// The operator's changes not yet made, oldest first. They are made one at a time.
    changes: [8]Change = undefined,
    changes_len: usize = 0,
    gen: u32 = 0,
    /// A change was started and the store has not answered since: `k` waits, or it would be a guess.
    unheard: bool = false,
    /// Runs that were ended and have not yet been waited for.
    orphans: [8]c.pid_t = undefined,
    orphans_len: usize = 0,
    /// The thing on show on the status row, while the operator steps through what is ready.
    on_show: ?Show = null,
    /// A sentence for the operator on the status line, until the next key.
    notice: [120]u8 = undefined,
    notice_len: usize = 0,
    /// That sentence takes the footer's place where there is one: it says a pin has ended, or that an
    /// agent did not start. INVARIANT: BOX-16 AC23, BOX-22 AC21. No other does.
    notice_footed: bool = false,
    /// That sentence is about the style file: it goes when the file is next saved.
    notice_style: bool = false,
    /// The colors boxstep draws with: the operator's, from his style file, or its own.
    palette: look.Palette = .{},
    style_file: StyleFile = .none,
    key_file: StyleFile = .none,
    notice_keys: bool = false,
    /// When to read it again, on `now`'s clock.
    style_due: i64 = 0,

    // ---- the client and callers

    /// Says why, then hangs up.
    fn dismiss(self: *Host, why: []const u8) void {
        if (self.client) |*cl| _ = cl.send(.bye, why);
        self.dropClient();
    }

    /// The client went away without a word, or stopped taking what it was sent.
    fn dropClient(self: *Host) void {
        if (self.client) |*cl| {
            _ = c.close(cl.fd);
            cl.shown.deinit();
        }
        self.client = null;
        self.prefix = false;
        self.keys_page = false;
        self.asking = null;
        self.naming = null;
        self.pasting = false;
        self.paste_to = .program;
        self.scroll = null;
        self.fold();
    }

    fn addCaller(self: *Host, fd: c_int) void {
        const caller = alloc.create(Caller) catch {
            _ = c.close(fd);
            return;
        };
        self.callers = alloc.realloc(self.callers, self.callers.len + 1) catch {
            alloc.destroy(caller);
            _ = c.close(fd);
            return;
        };
        caller.* = .{ .fd = fd };
        self.callers[self.callers.len - 1] = caller;
    }

    /// Takes a caller off the list. Its descriptor is the caller's to close or to keep.
    fn forget(self: *Host, index: usize) void {
        alloc.destroy(self.callers[index]);
        std.mem.copyForwards(*Caller, self.callers[index .. self.callers.len - 1], self.callers[index + 1 ..]);
        self.callers = self.callers[0 .. self.callers.len - 1];
    }

    /// Bytes from a caller. Once they make a whole message, the caller is known for what it is.
    fn onCaller(self: *Host, index: usize, bytes: []const u8) void {
        const caller = self.callers[index];
        var rest = bytes;
        while (rest.len > 0) {
            rest = rest[caller.decoder.feed(rest)..];
            const msg = (caller.decoder.next() catch {
                _ = c.close(caller.fd);
                return self.forget(index);
            }) orelse continue;
            if (msg.kind == .call) {
                var out: render.Out = .{ .alloc = alloc };
                defer out.deinit();
                if (self.call(msg.payload, &out)) |why| {
                    _ = sendTo(caller.fd, .refused, why);
                } else if (out.failed or out.slice().len > proto.max_payload) {
                    _ = sendTo(caller.fd, .refused, "the answer is too long for one message");
                } else if (self.becoming != null and self.becoming_for < 0) {
                    // Its answer comes from the host this one becomes, or from this one if
                    // that fails. Either way the connection stays open until then.
                    self.becoming_for = caller.fd;
                    return self.forget(index);
                } else _ = sendTo(caller.fd, .answer, out.slice());
                _ = c.close(caller.fd);
                return self.forget(index);
            }
            // Anything else makes it the client. There is one client at a time, and the newest
            // wins: a window left attached somewhere else must not lock you out.
            self.dismiss("another window attached");
            self.readStyle(); // before its first frame, so it is never drawn in other colors first
            self.client = .on(caller.fd, look.colorsHere(), self.palette);
            self.client.?.decoder = caller.decoder;
            self.ask_due = 0; // what is ready may have changed while nobody looked
            if (self.terms.len > 0 and !self.covered()) self.terms[self.active].looked = true;
            self.onMessage(msg); // while the caller, whose bytes the message points into, is still here
            self.forget(index);
            return self.onClient(rest);
        }
    }

    /// Bytes arrived from the client. They may hold part of a message, or several.
    fn onClient(self: *Host, bytes: []const u8) void {
        var rest = bytes;
        while (true) {
            const cl = &(self.client orelse return);
            rest = rest[cl.decoder.feed(rest)..];
            while (true) {
                const cur = &(self.client orelse return);
                const msg = (cur.decoder.next() catch {
                    self.dismiss("the client sent a message the host can't read");
                    return;
                }) orelse break;
                self.onMessage(msg);
            }
            if (rest.len == 0) return;
        }
    }

    fn onMessage(self: *Host, msg: proto.Message) void {
        switch (msg.kind) {
            .resize => if (proto.parseResize(msg.payload)) |size| self.onResize(size.rows, size.cols),
            .input => self.onInput(msg.payload),
            .colors => if (msg.payload.len == 1) {
                const colors = std.enums.fromInt(look.Colors, msg.payload[0]) orelse return;
                const cl = &(self.client orelse return);
                cl.colors = colors;
                cl.looks = look.table(self.palette, colors);
                self.dirty = true;
            },
            else => {},
        }
    }

    // ---- workspaces

    fn workspaceNamed(self: *const Host, name: []const u8) ?*Workspace {
        for (self.workspaces) |ws| {
            if (std.mem.eql(u8, ws.name.slice(), name)) return ws;
        }
        return null;
    }

    fn addWorkspace(self: *Host, name: []const u8, folder: []const u8) ?*Workspace {
        const ws = alloc.create(Workspace) catch return null;
        ws.* = .{
            .name = sys.Path.from("{s}", .{name}) catch return self.unmade(ws),
            .folder = sys.Path.from("{s}", .{folder}) catch return self.unmade(ws),
        };
        self.workspaces = alloc.realloc(self.workspaces, self.workspaces.len + 1) catch return self.unmade(ws);
        self.workspaces[self.workspaces.len - 1] = ws;
        return ws;
    }

    fn unmade(_: *Host, ws: *Workspace) ?*Workspace {
        alloc.destroy(ws);
        return null;
    }

    /// A workspace for a client that attached to a host with nothing in it: the folder the host
    /// was started in, named for it.
    fn firstWorkspace(self: *Host) ?*Workspace {
        var buf: [sys.max_path]u8 = undefined;
        const here: []const u8 = if (c.getcwd(&buf, buf.len) != null) std.mem.sliceTo(&buf, 0) else "/";
        const base = std.fs.path.basename(here);
        return self.addWorkspace(if (validName(base)) base else "home", here);
    }

    /// The places in `terms` of a workspace's terminals, in order, but one that is leaving.
    /// `buf` bounds how many.
    fn termsOf(self: *const Host, ws: *const Workspace, buf: []usize) []usize {
        var n: usize = 0;
        for (self.terms, 0..) |term, i| {
            if (term.workspace == ws and !term.leaving and n < buf.len) {
                buf[n] = i;
                n += 1;
            }
        }
        return buf[0..n];
    }

    // ---- terminals

    /// How many rows a terminal gets: all of them but the status line's. A window too short to
    /// spare a row has no status line.
    fn termRows(self: *const Host) u16 {
        return if (self.rows >= 3) self.rows - 1 else self.rows;
    }

    /// Opens a terminal in a workspace and brings it into view. It runs `argv`, or the shell
    /// when there is none, in the workspace's folder.
    /// `meant` is the agent it is started for, or none.
    fn open(self: *Host, ws: *Workspace, argv: ?[*:null]const ?[*:0]const u8, show: bool, meant: list_zig.Id) ?*Term {
        const term = alloc.create(Term) catch return null;
        const grown = alloc.realloc(self.terms, self.terms.len + 1) catch {
            alloc.destroy(term);
            return null;
        };
        self.terms = grown[0 .. grown.len - 1]; // the list has room now; the terminal is not in it yet
        var blank = Screen.init(alloc, self.termRows(), self.cols) catch {
            alloc.destroy(term);
            return null;
        };
        const default = [_:null]?[*:0]const u8{shell()};
        const run = argv orelse &default;
        const started = self.spawn(ws, run, meant) orelse {
            blank.deinit();
            alloc.destroy(term);
            return null;
        };
        term.* = .{ .pty = started, .screen = blank, .workspace = ws, .meant = meant, .opened = now() };
        term.callIt(run);
        self.terms = grown;
        self.terms[grown.len - 1] = term;
        // One opened out of sight is still where its workspace opens next, if it is the first there.
        if (show) self.view(grown.len - 1) else if (ws.last == null) {
            ws.last = term;
        }
        self.dirty = true;
        return term;
    }

    /// Runs a program on a PTY of its own, with a new id, in a workspace's folder.
    fn spawn(self: *const Host, ws: *const Workspace, run: [*:null]const ?[*:0]const u8, meant: list_zig.Id) ?pty.Terminal {
        var agent: [64:0]u8 = @splat(0);
        if (meant.tag == .agent) @memcpy(agent[0..meant.len], meant.text());
        var role: [64:0]u8 = @splat(0);
        if (meant.tag == .role) @memcpy(role[0..meant.len], meant.text());
        return pty.spawn(.{
            .argv = run,
            .folder = ws.folder.z(),
            // How a program, and a hook it runs, learns which workspace it is in, and which agent
            // it was started for, or that it is a new one's. Set to nothing when that is none: the host may have been
            // started in a terminal of one.
            .env = &.{ .{ "BOXSTEP_WORKSPACE", ws.name.z() }, .{ "BOXSTEP_WORKSPACE_FOLDER", ws.folder.z() }, .{ "BOXSTEP_AGENT", &agent }, .{ "BOXSTEP_NEW_AGENT", &role } },
        }, pty.nextId(self.state.slice()), self.termRows(), self.cols) catch null;
    }

    /// The old session has ended: the new one runs in the same terminal, which has the same place
    /// everywhere and a new id. INVARIANT: BOX-22 AC16. The store ends a session by its terminal's
    /// id, so one id is never two sessions'.
    fn renew(self: *Host, index: usize) void {
        const term = self.terms[index];
        const again = &term.again.?;
        const words: Words = .of(again.launch.value.run);
        defer words.free();
        const blank = Screen.init(alloc, self.termRows(), self.cols) catch null;
        const started = if (blank != null and words.argv != null) self.spawn(term.workspace, words.argv.?, again.agent) else null;
        if (started == null) {
            if (blank) |screen| {
                var unused = screen;
                unused.deinit();
            }
            self.sayNotStarted(again.agent.text(), "the host could not start a terminal", .ended);
            return self.close(index);
        }
        _ = term.pty.reap();
        term.screen.deinit();
        term.owed.deinit();
        const agent = again.agent;
        again.launch.deinit();
        term.* = .{
            .pty = started.?,
            .screen = blank.?,
            .workspace = term.workspace,
            .meant = agent,
            .opened = now(),
            .since = wall(),
            .visited = term.visited,
            .renewed = true,
        };
        term.callIt(words.argv.?);
        if (index == self.active) self.scroll = null;
        self.dirty = true;
    }

    /// Where he goes when a terminal closes under him.
    const Next = struct {
        index: usize,
        /// Neither the row nor back has a place for him, so he is on the agents list.
        chosen: bool = true,
    };

    /// INVARIANT: BOX-17 AC30, AC32. The terminal before it on the row, or else the one after;
    /// with its workspace gone, where back goes; else the agents list, over any terminal.
    /// Null when there is no other.
    fn nextTo(self: *const Host, index: usize) ?Next {
        const gone = self.terms[index];
        var after: ?usize = null;
        var before: ?usize = null;
        var any: ?usize = null;
        for (self.terms, 0..) |term, i| {
            if (i == index or term.leaving) continue;
            any = i;
            if (term.workspace != gone.workspace) continue;
            if (i < index) before = i else if (after == null) after = i;
        }
        if (before orelse after) |i| return .{ .index = i };
        if (self.lastVisited(gone)) |i| return .{ .index = i };
        return .{ .index = any orelse return null, .chosen = false };
    }

    /// No place of his is this terminal any more.
    fn forgetTerm(self: *Host, term: *Term) void {
        if (self.leftover == term) self.leftover = null;
        if (self.on == term) self.on = null;
        if (term.workspace.last == term) term.workspace.last = null;
        if (self.asking) |asked| if (asked.term == term) {
            self.asking = null;
        };
        if (self.naming) |asked| if (asked.term == term) {
            self.naming = null;
        };
        if (self.starting) |one| if (one.term == term) {
            self.starting = null;
        };
    }

    /// What is drawn stays drawn, over whichever terminal comes into view.
    fn moveOn(self: *Host, next: Next) void {
        if (!next.chosen and !self.covered()) {
            self.list_state[@backingInt(List.agents)] = .{};
            self.showList(.agents);
        }
        self.bring(next.index);
    }

    /// A terminal's program has ended. When it was in view another comes into view (`nextTo`). A
    /// workspace with no terminal left is gone, and when it was the last terminal the host is over.
    fn close(self: *Host, index: usize) void {
        const term = self.terms[index];
        const ws = term.workspace;
        var next: ?Next = if (index == self.active) self.nextTo(index) orelse .{ .index = if (index == 0) 1 else 0 } else null;
        const code = term.pty.reap();
        // One he closed himself needs no word, nor one that ran a while.
        if (term.meant.tag != .none and !term.held and !term.leaving and term.opened > 0 and now() - term.opened < start_failed) {
            var buf: [400]u8 = undefined;
            var why = lastShown(term, &buf);
            if (why.len == 0) why = if (code == 127) // what the child ends with when there is no such program
                std.fmt.bufPrint(&buf, "{s} could not be run", .{term.name[0..term.name_len]}) catch ""
            else
                "its program ended at once";
            self.sayNotStarted(term.meant.text(), why, if (term.renewed) .ended else .none);
        }
        if (term.again) |*again| again.launch.deinit();
        self.forgetTerm(term);
        term.screen.deinit();
        term.owed.deinit();
        alloc.destroy(term);
        std.mem.copyForwards(*Term, self.terms[index .. self.terms.len - 1], self.terms[index + 1 ..]);
        self.terms = self.terms[0 .. self.terms.len - 1];
        if (self.active > index) self.active -= 1;
        if (next) |*to| if (to.index > index) {
            to.index -= 1;
        };

        const any = for (self.terms) |other| {
            if (other.workspace == ws) break true;
        } else false;
        if (!any) {
            const at = std.mem.indexOfScalar(*Workspace, self.workspaces, ws).?;
            std.mem.copyForwards(*Workspace, self.workspaces[at .. self.workspaces.len - 1], self.workspaces[at + 1 ..]);
            self.workspaces = self.workspaces[0 .. self.workspaces.len - 1];
            alloc.destroy(ws);
        }
        if (self.terms.len == 0) {
            self.dismiss("the last terminal closed");
            self.done = code orelse 1;
            return;
        }
        if (next) |to| self.moveOn(to);
        self.dirty = true;
    }

    /// What closing a window does. A stopped program must be woken to hear it.
    fn endProgram(term: *Term) void {
        if (term.again) |*again| {
            again.off = true;
            if (again.over) return;
        }
        _ = c.kill(-term.pty.pid, .HUP);
        _ = c.kill(-term.pty.pid, .CONT);
        term.kill_at = now() + close_wait;
    }

    /// He closed the terminal in view. It is hung up on and he leaves it now; it goes when its
    /// program has (`close`), which `tick` sees to. The last terminal of all stays in view until
    /// then, and boxstep ends with it.
    fn hangUp(self: *Host, term: *Term) void {
        endProgram(term);
        const next = self.nextTo(self.active) orelse return;
        term.leaving = true;
        self.forgetTerm(term);
        self.moveOn(next);
    }

    /// A program printed something, or ended.
    fn onTerminal(self: *Host, index: usize, buf: []u8) void {
        const term = self.terms[index];
        const got = sys.readSome(term.pty.master, buf);
        // When the program exits, reading the master gives an error on Linux and an empty read
        // on macOS. Either way the terminal is over.
        if (got == null or got.?.len == 0) {
            if (term.again) |*again| if (!again.off) {
                again.over = true; // `tick` goes on with it
                return;
            };
            return self.close(index);
        }
        term.parser.feed(&term.screen, got.?);
        if (term.screen.reply_len > 0) {
            // One that asks and does not read gets no more answers until it has read some.
            if (term.owed.len == 0) term.give(term.screen.reply[0..term.screen.reply_len]);
            term.screen.reply_len = 0;
        }
        // A terminal out of view can still change what is in view: its title is on the status line.
        self.dirty = true;
    }

    fn onResize(self: *Host, rows: u16, cols: u16) void {
        const cl = &self.client.?;
        self.rows = @max(rows, 1);
        self.cols = @max(cols, 1);
        cl.shown.resize(self.rows, self.cols) catch return self.dismiss("the host is out of memory");
        for (self.terms) |term| {
            // The model first, then the PTY: the program redraws for the new size, and what it
            // draws must land on a model that is already that size.
            term.screen.resize(self.termRows(), self.cols) catch {};
            term.pty.resize(self.termRows(), self.cols);
        }
        // A client attached to a host with nothing in it: now the size is known, open a first
        // workspace with a shell in it.
        if (self.terms.len == 0) {
            const ws = self.firstWorkspace();
            if (ws == null or self.open(ws.?, null, true, .{}) == null) {
                self.dismiss("the host could not start a shell");
                self.done = 1;
            }
        }
        self.dirty = true;
    }

    // ---- input

    /// What the client typed. It goes to the terminal in view, but for boxstep's own keys: one
    /// with alt held, the prefix and the key after it, and every key while boxstep draws over
    /// the terminal.
    fn onInput(self: *Host, bytes: []const u8) void {
        if (self.terms.len == 0) return;
        if (self.notice_len > 0) {
            self.notice_len = 0;
            self.dirty = true;
        }
        var plain: usize = 0; // where the bytes not yet passed on begin
        var i: usize = 0;
        while (i < bytes.len) {
            if (self.pasting) {
                const kept = self.paste_to == .program;
                i = self.pasted(bytes, i);
                if (!kept) plain = i;
                continue;
            }
            if (std.mem.startsWith(u8, bytes[i..], paste_start)) {
                // INVARIANT: a paste is never keys, whatever is drawn and whether the prefix was pressed.
                self.spend();
                self.pasting = true;
                self.paste_end = 0;
                self.paste_to = switch (self.over()) {
                    .nothing => .program,
                    .list => .find,
                    .card => if (self.card.?.state.typing() != null) .line else .nowhere,
                    .naming => .name,
                    .looking_back, .keys, .asking => .nowhere,
                };
                if (self.paste_to != .program) {
                    self.toTerminal(bytes[plain..i]);
                    plain = i + paste_start.len;
                }
                i += paste_start.len;
                continue;
            }
            const prefixed = self.prefix;
            const top = self.over();
            const drawn = top != .nothing;
            // INVARIANT: BOX-17 AC29. While the box asks, no key but its own does anything.
            if (if (top == .asking) null else keys_zig.held(bytes[i..], prefixed)) |found| {
                // INVARIANT: BOX-18 AC8. alt+right is the program's unless the row shows a thing.
                const programs = found.key == .go and self.on_show == null and !prefixed;
                if (programs and !drawn) {
                    i += found.len;
                    continue;
                }
                if (!programs) {
                    self.toTerminal(bytes[plain..i]);
                    i += found.len;
                    plain = i;
                    self.spend();
                    self.held(found.key);
                    if (self.client == null or self.done != null or self.terms.len == 0) return;
                    continue;
                }
            }
            if (prefixed or drawn) {
                // INVARIANT: BOX-18 AC5. Only in a terminal is a bare key the program's. After
                // the prefix a key that is not boxstep's is dropped, and the prefix is spent.
                self.toTerminal(bytes[plain..i]);
                const typed = keys_zig.bare(bytes[i..]);
                const these = bytes[i..][0..typed.len];
                i += typed.len;
                plain = i;
                if (prefixed) self.spend() else self.bare(typed.key, these);
                if (self.client == null or self.done != null or self.terms.len == 0) return;
                continue;
            }
            i += 1;
        }
        self.toTerminal(bytes[plain..]);
    }

    /// INVARIANT: what is pasted into a terminal is the program's, whatever bytes it holds: an
    /// escape and a letter of the map in it is no key. What is pasted into a list is text for
    /// its find line while he is typing there, and nothing otherwise: never a key of the list's.
    /// So it is on a card: text for the line that is open, and nothing with none open. On the line
    /// a shell is renamed on it is text for that line. What is pasted over the keys page, over the
    /// box that asks before a close, or while looking back is nothing.
    /// Returns where in `bytes` the paste ends.
    fn pasted(self: *Host, bytes: []const u8, from: usize) usize {
        for (bytes[from..], from..) |byte, at| {
            self.paste_end = if (byte == paste_stop[self.paste_end]) self.paste_end + 1 else @intFromBool(byte == paste_stop[0]);
            if (self.paste_to == .find and self.paste_end == 0) self.pastedInList(byte);
            if (self.paste_to == .line and self.paste_end == 0) self.pastedOnCard(byte);
            if (self.paste_to == .name and self.paste_end == 0 and byte != 0x7f and byte != 0x08) self.nameIn(&.{byte});
            if (self.paste_end < paste_stop.len) continue;
            self.pasting = false;
            self.paste_to = .program;
            self.paste_end = 0;
            return at + 1;
        }
        return bytes.len;
    }

    fn pastedInList(self: *Host, byte: u8) void {
        const kind = self.listed orelse return;
        const state = &self.list_state[@backingInt(kind)];
        if (!state.finding or byte < 0x20 or byte >= 0x7f or state.filter_len == state.filter.len) return;
        var arena = std.heap.ArenaAllocator.init(alloc);
        defer arena.deinit();
        list_zig.typeIn(arena.allocator(), self.listModel(arena.allocator(), kind), state, &.{byte});
        self.dirty = true;
    }

    fn pastedOnCard(self: *Host, byte: u8) void {
        const card = &(self.card orelse return);
        const line = card.state.typing() orelse return;
        if (byte == 0x7f or byte == 0x08) return; // in what is pasted it rubs nothing out
        line.typeIn(&.{byte});
        self.dirty = true;
    }

    /// The key after the prefix has come: its line leaves the row.
    fn spend(self: *Host) void {
        if (!self.prefix) return;
        self.prefix = false;
        self.dirty = true;
    }

    fn toTerminal(self: *Host, bytes: []const u8) void {
        if (bytes.len == 0 or self.terms.len == 0) return;
        self.fold(); // any other key folds the row, and still does what it does
        const term = self.terms[self.active];
        term.give(bytes);
        const before = term.status;
        term.guess(bytes);
        if (term.status != before) {
            term.since = wall();
            term.looked = true; // the key was typed into it
            self.dirty = true;
        }
    }

    /// A key pressed with alt held, or after the prefix.
    fn held(self: *Host, key: keys_zig.Key) void {
        // The prefix does nothing by itself: the key after it folds the row, or steps it.
        if (key == .prefix) {
            self.prefix = true;
            self.dirty = true;
            return;
        }
        if (self.keys_page) {
            self.keys_page = false;
            self.dirty = true;
            if (key == .page) return; // any key leaves the page, its own too
        }
        // Every key but the prefix and its own leaves the line he renames on, and then acts.
        if (key != .rename and self.naming != null) {
            self.naming = null;
            self.dirty = true;
        }
        // INVARIANT: BOX-17 AC56. Going anywhere ends looking back; its own key goes on with it.
        if (key != .look and self.scroll != null) {
            self.scroll = null;
            self.dirty = true;
        }
        switch (key) {
            .next => return self.showNext(),
            .go => return self.go(),
            else => {},
        }
        self.fold();
        self.sawCard();
        switch (key) {
            .prefix, .next, .go => unreachable,
            .threads => self.toggleList(.threads),
            .agents => self.toggleList(.agents),
            .back => self.goBack(),
            .before => self.step(-1),
            .after => self.step(1),
            .pin => self.pin(),
            .shell => _ = self.open(self.terms[self.active].workspace, null, true, .{}),
            .look => self.lookBack(),
            .page => {
                self.keys_page = true;
                self.dirty = true;
            },
            .up => self.goUp(),
            .close => self.askClose(),
            .rename => self.askName(),
            .restart => self.restart(),
            .agent => if (self.listed == .roles or self.listed == .places) self.leaveList() else self.openRoles(true),
        }
    }

    /// What boxstep draws over the terminal in view.
    fn over(self: *const Host) Over {
        if (self.asking != null) return .asking;
        if (self.naming != null) return .naming;
        if (self.keys_page) return .keys;
        if (self.listed != null) return .list;
        if (self.card != null) return .card;
        if (self.scroll != null) return .looking_back;
        return .nothing;
    }

    /// Whether a screen of boxstep's own is in the terminal's place.
    /// INVARIANT: BOX-12 AC22. He has looked at a terminal only when nothing is drawn over it.
    fn covered(self: *const Host) bool {
        return self.listed != null or self.card != null;
    }

    /// A bare key while boxstep draws over the terminal. None reaches the program.
    fn bare(self: *Host, key: keys_zig.Bare, bytes: []const u8) void {
        if (self.keys_page) {
            self.keys_page = false; // any key leaves it
            self.dirty = true;
            return;
        }
        if (self.asking != null) return self.askingKey(bytes);
        if (self.naming != null) return self.nameKey(key, bytes);
        if (self.listed != null) return self.listKey(key, bytes);
        if (self.card != null) return self.cardKey(key, bytes);
        const page: isize = @intCast(self.pageRows());
        switch (key) {
            .up => self.scrollBy(-1),
            .down => self.scrollBy(1),
            .page_up => self.scrollBy(-page),
            .page_down => self.scrollBy(page),
            .out => {
                self.scroll = null;
                self.dirty = true;
            },
            .in, .other => {},
        }
    }

    /// Brings a terminal into view, with nothing drawn over it.
    fn view(self: *Host, index: usize) void {
        if (index >= self.terms.len) return;
        self.listed = null;
        self.closeCard();
        self.bring(index);
    }

    /// Makes a terminal the one in view, under whatever is drawn.
    fn bring(self: *Host, index: usize) void {
        const to = self.terms[index];
        self.active = index;
        if (self.client != null and !self.covered()) to.looked = true;
        if (!to.leaving) {
            to.workspace.last = to;
            if (self.on != to) {
                self.on = to;
                self.visits += 1;
                to.visited = self.visits;
                self.discussed = null;
            }
        }
        self.scroll = null;
        self.keys_page = false;
        self.asking = null;
        self.naming = null;
        self.dirty = true;
    }

    /// alt+x: asks before the terminal in view closes.
    fn askClose(self: *Host) void {
        if (self.covered()) return; // INVARIANT: BOX-17 AC33.
        self.asking = .{ .term = self.terms[self.active] };
        self.dirty = true;
    }

    fn askingKey(self: *Host, bytes: []const u8) void {
        const asked = &self.asking.?;
        self.dirty = true;
        const button = box_zig.key(&asked.state, bytes) orelse return;
        const term = asked.term;
        const what = asked.what;
        self.asking = null;
        if (button == 1) switch (what) {
            .close => self.hangUp(term),
            .restart => if (self.agentOf(term)) |fact| self.launchAgent(.{ .agent = list_zig.Id.of(.agent, fact.handle, 0), .again = term.pty.id }),
        };
    }

    /// alt+r: opens the line the shell in view is renamed on.
    fn askName(self: *Host) void {
        const term = self.terms[self.active];
        // INVARIANT: BOX-17 AC37. An agent's terminal has the agent's name.
        if (self.naming != null or self.covered() or term.isAgents()) return;
        if (self.termRows() == self.rows) return; // no status row to type on
        self.naming = .{ .term = term };
        self.dirty = true;
    }

    fn nameKey(self: *Host, key: keys_zig.Bare, bytes: []const u8) void {
        const asked = &self.naming.?;
        self.dirty = true;
        if (std.mem.eql(u8, bytes, "\r")) {
            const name = std.mem.trim(u8, asked.line.typed(), " ");
            if (name.len > 0) {
                asked.term.name_len = name.len;
                @memcpy(asked.term.name[0..name.len], name);
            }
            self.naming = null;
        } else if (key == .up or std.mem.eql(u8, bytes, "\x1b")) {
            self.naming = null;
        } else if (key == .in) {
            asked.line.right();
        } else if (key == .out) {
            asked.line.left();
        } else if (key == .other and bytes.len > 0 and bytes[0] != 0x1b) self.nameIn(bytes);
    }

    /// Types on that line. What would make the name longer than a name can be is not taken.
    fn nameIn(self: *Host, bytes: []const u8) void {
        const line = &(self.naming orelse return).line;
        const was = line.*;
        line.typeIn(bytes);
        if (line.len > self.terms[self.active].name.len or row_zig.cols(line.typed()) > row_zig.longest) line.* = was;
        self.dirty = true;
    }

    /// The terminal he was on last, but for one.
    /// INVARIANT: BOX-17 AC14, AC17. Only a terminal, and never one that has closed.
    fn lastVisited(self: *const Host, but: ?*const Term) ?usize {
        var last: ?usize = null;
        for (self.terms, 0..) |term, i| {
            if (term == but or term.leaving or term.visited == 0) continue;
            if (last == null or term.visited > self.terms[last.?].visited) last = i;
        }
        return last;
    }

    /// Where back goes: from a list or a card, the terminal under it; else the terminal he was
    /// on before.
    fn backTo(self: *const Host) ?usize {
        return if (self.covered()) self.active else self.lastVisited(self.on);
    }

    /// Whether back has somewhere to go.
    fn canGoBack(self: *const Host) bool {
        return self.backTo() != null or self.discussed != null;
    }

    /// alt+b. Pressed again it returns: two terminals flip, however he reached them.
    fn goBack(self: *Host) void {
        if (self.discussed) |card| if (!self.covered()) {
            self.discussed = null;
            const ref = card.id.text();
            const hash = std.mem.indexOfScalar(u8, ref, '#') orelse return;
            // The view he left the card for is the one it was opened from, whatever he has seen since.
            if (card.from == .agent) self.viewed = card.viewed;
            return self.openCard(ref[0..hash], ref[hash + 1 ..], card.from);
        };
        self.view(self.backTo() orelse return);
    }

    /// To the next terminal of the workspace in view, or the one before, going round at the ends.
    fn step(self: *Host, by: isize) void {
        var buf: [256]usize = undefined;
        const mine = self.termsOf(self.terms[self.active].workspace, &buf);
        const at: isize = @intCast(std.mem.indexOfScalar(usize, mine, self.active) orelse return);
        const count: isize = @intCast(mine.len);
        self.view(mine[@intCast(@mod(at + by, count))]);
    }

    /// To a workspace: to its terminal that was last in view.
    fn viewWorkspace(self: *Host, ws: *Workspace) void {
        self.view(self.lastOf(ws) orelse return);
    }

    fn lastOf(self: *const Host, ws: *const Workspace) ?usize {
        for (self.terms, 0..) |term, i| {
            if (term.workspace == ws and !term.leaving and (ws.last == null or ws.last == term)) return i;
        }
        return null;
    }

    // ---- the lists

    /// alt+i, alt+1: that list, drawn over whatever is in view; or, from that list, back.
    fn toggleList(self: *Host, kind: List) void {
        if (self.listed == kind) return self.leaveList();
        const from = if (self.card) |card| card.from else null;
        self.closeCard();
        // The list he went into the card from is as he left it.
        if (from == kind) return self.showList(kind);
        // INVARIANT: BOX-14 AC24, AC30. A list opened afresh is on its first row, and not typing.
        self.list_state[@backingInt(kind)] = .{};
        self.showList(kind);
    }

    fn showList(self: *Host, kind: List) void {
        self.listed = kind;
        self.scroll = null;
        self.keys_page = false;
        self.ask_due = 0; // a list is read: what it shows is asked for now
        self.dirty = true;
    }

    /// Back out of the list: the terminal it was drawn over is in view again.
    fn leaveList(self: *Host) void {
        self.view(self.active);
    }

    // ---- a thread's card

    /// Draws a thread's card over the terminal in view. `from` is the list to come back out to.
    /// What the card says is asked of the store: see `tick`.
    fn openCard(self: *Host, agent: []const u8, number: []const u8, from: ?List) void {
        var ref: [64]u8 = undefined;
        var card: Carded = .{ .id = list_zig.Id.of(.thread, std.fmt.bufPrint(&ref, "{s}#{s}", .{ agent, number }) catch return, 0), .from = from };
        if (agent.len > card.agent.len or number.len > card.number.len) return;
        @memcpy(card.agent[0..agent.len], agent);
        @memcpy(card.number[0..number.len], number);
        self.closeCard(); // one that was open gives way
        if (self.draftOf(card.id)) |draft| {
            card.state.answer = draft.answer;
            card.state.discuss = draft.discuss;
        }
        self.card = card;
        self.listed = null;
        self.scroll = null;
        self.keys_page = false;
        self.dirty = true;
    }

    /// The card is no longer drawn. What was typed on it is kept.
    fn closeCard(self: *Host) void {
        const card = &(self.card orelse return);
        self.keepDraft(card);
        if (self.running(.card).*) |*job| self.abandon(job);
        self.running(.card).* = null;
        if (card.exchange) |data| data.deinit();
        if (card.facts) |facts| facts.deinit();
        self.card = null;
        self.dirty = true;
    }

    /// Left or escape: to the list he came from, as he left it, or the terminal under the card.
    fn leaveCard(self: *Host) void {
        const from = (self.card orelse return).from;
        self.closeCard();
        if (from) |kind| self.showList(kind) else self.view(self.active);
    }

    fn draftOf(self: *const Host, id: list_zig.Id) ?*Draft {
        for (self.drafts) |draft| {
            if (draft.id.same(id)) return draft;
        }
        return null;
    }

    fn keepDraft(self: *Host, card: *const Carded) void {
        const state = &card.state;
        const draft = self.draftOf(card.id) orelse made: {
            if (state.answer.len == 0 and state.discuss.len == 0) return;
            const new = alloc.create(Draft) catch return;
            self.drafts = alloc.realloc(self.drafts, self.drafts.len + 1) catch return alloc.destroy(new);
            self.drafts[self.drafts.len - 1] = new;
            break :made new;
        };
        draft.* = .{ .id = card.id, .answer = state.answer, .discuss = state.discuss };
        self.dropEmptyDrafts();
    }

    fn dropEmptyDrafts(self: *Host) void {
        var n: usize = 0;
        for (self.drafts) |draft| {
            if (draft.answer.len == 0 and draft.discuss.len == 0) {
                alloc.destroy(draft);
                continue;
            }
            self.drafts[n] = draft;
            n += 1;
        }
        self.drafts = alloc.realloc(self.drafts, n) catch self.drafts[0..n];
    }

    /// What he typed has been sent, so it is kept no longer.
    fn spent(self: *Host, id: list_zig.Id, verb: card_zig.Verb) void {
        if (self.card) |*card| if (card.id.same(id)) switch (verb) {
            .answer => card.state.answer = .{},
            .discuss => card.state.discuss = .{},
            else => {},
        };
        const draft = self.draftOf(id) orelse return;
        switch (verb) {
            .answer => draft.answer = .{},
            .discuss => draft.discuss = .{},
            else => {},
        }
        self.dropEmptyDrafts();
    }

    /// The outcome of a pinned thread is on the card, and he has pressed a key on it or has just
    /// opened it: he has seen it.
    /// INVARIANT: BOX-14 AC12, BOX-15 AC38. A card that could not be read has shown him nothing.
    fn sawCard(self: *Host) void {
        const card = &(self.card orelse return);
        const thread = (card.facts orelse return).value.thread;
        if (card.saw or !thread.ready or std.mem.eql(u8, thread.state, "asked")) return;
        card.saw = true;
        self.sawIt(thread.agent, thread.number, thread.state);
    }

    /// The answer to one version of a thread that was sent and is not in the store yet, while
    /// the session it was sent to is still in a terminal here.
    fn sentTo(self: *const Host, id: list_zig.Id, version: u32) ?*const Sent {
        for (&self.sent) |*slot| {
            const sent = &(slot.* orelse continue);
            if (sent.version == version and sent.id.same(id) and self.termHolding(sent.session) != null) return sent;
        }
        return null;
    }

    /// Whether he has answered this version of a thread, as far as the host knows before the
    /// store does. INVARIANT: BOX-15 AC35. The cursor of a list does not wait for the agent.
    fn answered(self: *const Host, id: list_zig.Id, version: u32) bool {
        if (self.making) |making| {
            if (making.verb != .discuss and making.version == version and making.id.same(id)) return true;
        }
        return if (self.sentTo(id, version)) |sent| !sent.overdue else false;
    }

    /// Goes over what was sent, now that the store has answered a question asked at `asked`.
    fn settleSent(self: *Host, asked: i64) void {
        for (&self.sent) |*slot| {
            const sent = &(slot.* orelse continue);
            const thread = self.threadOf(sent.id.text());
            const term = self.termHolding(sent.session);
            if (thread == null or term == null or thread.?.version != sent.version or !std.mem.eql(u8, thread.?.state, "asked")) {
                sent.free();
                slot.* = null;
                continue;
            }
            switch (term.?.status) {
                .working, .blocked => sent.quiet_from = now(),
                .idle, .unknown => if (asked - sent.quiet_from >= sent_wait) {
                    sent.overdue = true;
                },
            }
        }
    }

    /// A card as `card.zig` draws it, from what the store said of the thread and what the host
    /// knows of its agent.
    fn cardModel(self: *const Host, arena: std.mem.Allocator) card_zig.Model {
        const card = &self.card.?;
        if (card.id.tag == .exchange) {
            var result: card_zig.Model = .{ .who = "consultation", .right = "read only" };
            if (card.failed or self.facts_failed) {
                result.parts = &.{.{ .text = "consultation unavailable" }};
                return result;
            }
            const data = (card.exchange orelse return result).value;
            result.who = data.id;
            result.right = if (data.delivery.len == 0) data.state else std.fmt.allocPrint(arena, "{s} · {s}", .{ data.state, data.delivery }) catch data.state;
            var parts: std.ArrayList(card_zig.Part) = .empty;
            for (data.messages) |msg| {
                const heading = std.fmt.allocPrint(arena, "{s} · {s}", .{ msg.from, msg.kind }) catch return result;
                parts.append(arena, .{ .text = heading, .look = .title, .gap = true }) catch return result;
                parts.append(arena, .{ .text = msg.text }) catch return result;
                for (msg.artifacts) |ref| parts.append(arena, .{ .text = ref, .label = "artifact", .indent = 10 }) catch return result;
            }
            result.parts = parts.items;
            return result;
        }
        const row = self.threadOf(card.id.text());
        var model: card_zig.Model = .{ .who = std.fmt.allocPrint(arena, "{s} #{s}", .{ card.ofAgent(), card.ofNumber() }) catch card.id.text() };
        const facts: ?CardFact = if (card.facts) |parsed| parsed.value else null;
        if (facts == null and card.failed) model.parts = &.{.{ .text = "not known: host.log says why" }};
        const thread: ThreadFact = if (facts) |known| known.thread else row orelse return model;
        const state = std.meta.stringToEnum(enum { asked, blocked, ruled, done, dropped }, thread.state) orelse return model;
        const said = ago(arena, switch (state) {
            .asked, .blocked => "asked",
            .ruled => "you ruled",
            .done, .dropped => thread.state,
        }, thread.since, wall());
        model.kind = if (std.mem.eql(u8, thread.kind, "go")) .go else .ask;
        model.right = if (thread.since > 0) std.fmt.allocPrint(arena, "{s} ago", .{said}) catch said else said;
        const latest = row orelse thread; // a pin is no part of the thread's text: what is newest counts
        model.pinned = latest.pinned_at != null;
        // INVARIANT: BOX-16 AC6. A closed thread that is not pinned can't be.
        model.can_pin = model.pinned or (state != .done and state != .dropped);
        const known = facts orelse return model;
        // INVARIANT: BOX-15 AC9, AC28, R1. Answered, discussed and dropped only while it asks and its
        // agent is in a terminal here and not at a question of its own.
        const holder = if (latest.session) |session| self.termHolding(session) else null;
        model.asks = state == .asked and holder != null and holder.?.status != .blocked and self.making == null and !self.answered(card.id, thread.version);
        model.parts = self.cardParts(arena, known) catch &.{.{ .text = "the host is out of memory" }};
        return model;
    }

    /// The text of a card. INVARIANT: BOX-15 AC2, AC3. The title, an ask's options, what the
    /// agent wrote, then the facts, a line each.
    fn cardParts(self: *const Host, arena: std.mem.Allocator, card: CardFact) error{OutOfMemory}![]const card_zig.Part {
        const thread = card.thread;
        var parts: std.ArrayList(card_zig.Part) = .empty;
        try parts.append(arena, .{ .text = thread.title, .look = .title });
        var key_w: usize = 1;
        for (card.options) |option| key_w = @max(key_w, row_zig.cols(option.key orelse ""));
        for (card.options, 0..) |option, i| {
            try parts.append(arena, .{ .label = option.key orelse "", .text = option.label orelse "", .indent = @min(key_w, 12) + 3, .gap = i == 0 });
        }
        for (card.text) |field| {
            // Its main text stands alone; another field is named, or `b` alone would mean nothing.
            const plain = field.name == null or std.mem.eql(u8, field.name.?, "context");
            try parts.append(arena, .{ .gap = true, .text = if (plain) field.text else try std.fmt.allocPrint(arena, "{s}: {s}", .{ field.name.?, field.text }) });
        }
        for (card.context) |added| {
            const when = ago(arena, "added", added.at orelse 0, wall());
            try parts.append(arena, .{ .gap = true, .text = try std.fmt.allocPrint(arena, "{s}{s}\n{s}", .{ when, if (added.at != null) " ago" else "", added.text orelse "" }) });
        }

        const facts_from = parts.items.len;
        const add = struct {
            fn add(to: *std.ArrayList(card_zig.Part), in: std.mem.Allocator, which: look.Look, named: []const u8, text: []const u8) !void {
                try to.append(in, .{ .label = named, .text = text, .indent = 11, .look = which });
            }
        }.add;
        if (thread.holds_up.len > 0) {
            var names: std.ArrayList(u8) = .empty;
            for (thread.holds_up, 0..) |held_up, i| try names.print(arena, "{s}{s} #{s}", .{ if (i > 0) ", " else "", held_up.agent, held_up.number });
            try add(&parts, arena, .quiet, "holds up", names.items);
        }
        if (card.waits_on) |on| {
            const named = on.agent != null and on.number != null;
            try add(&parts, arena, .quiet, "held by", if (named) try std.fmt.allocPrint(arena, "{s} #{s}", .{ on.agent.?, on.number.? }) else on.text);
        }
        if (thread.version > 1) try add(&parts, arena, .quiet, "version", try std.fmt.allocPrint(arena, "{d}", .{thread.version}));
        if (card.ruling) |ruling| try add(&parts, arena, .title, "recorded", ruling.said orelse ruling.choice orelse "");
        const dropped_as: []const u8 = if (card.dropped) |dropped| dropped.said orelse "" else "";
        if (dropped_as.len > 0) try add(&parts, arena, .title, "recorded", dropped_as);
        if (std.mem.eql(u8, thread.state, "asked")) {
            var ref: [64]u8 = undefined;
            const id = list_zig.Id.of(.thread, std.fmt.bufPrint(&ref, "{s}#{s}", .{ thread.agent, thread.number }) catch "", 0);
            if (self.sentTo(id, thread.version)) |sent| try add(&parts, arena, .title, "sent", sent.line);
        }
        if (card.outcome) |outcome| try add(&parts, arena, .text, "outcome", outcome);
        // The operator's own reason is on the line that is recorded.
        if (card.dropped) |dropped| if (dropped.reason) |reason| {
            if (std.mem.indexOf(u8, dropped_as, reason) == null) try add(&parts, arena, .title, "reason", reason);
        };
        if (facts_from < parts.items.len) parts.items[facts_from].gap = true;
        return parts.items;
    }

    /// A bare key on a card.
    fn cardKey(self: *Host, key: keys_zig.Bare, bytes: []const u8) void {
        self.fold();
        self.sawCard();
        self.dirty = true;
        var arena = std.heap.ArenaAllocator.init(alloc);
        defer arena.deinit();
        const model = self.cardModel(arena.allocator());
        switch (card_zig.key(arena.allocator(), model, &self.card.?.state, self.termRows(), self.cols, key, bytes)) {
            .none => {},
            .back => self.leaveCard(),
            .pin => self.pin(),
            .send => |verb| self.answer(verb),
        }
    }

    /// He answered, asked about or dropped the thread on the card. The core makes the line that
    /// says so, for the version he read: `endLine` types it.
    /// INVARIANT: I-A. Only a key of his in an attached window comes here, through `card.zig`.
    fn answer(self: *Host, verb: card_zig.Verb) void {
        const card = &(self.card orelse return);
        const facts = card.facts orelse return;
        if (self.making != null) return;
        const version = facts.value.thread.version;
        var ref: [40:0]u8 = @splat(0);
        _ = std.fmt.bufPrint(ref[0..], "{s}@{d}", .{ card.ofNumber(), version }) catch return;
        var words: [line_zig.longest:0]u8 = undefined;
        const typed: []const u8 = switch (verb) {
            .answer => card.state.answer.typed(),
            .discuss => if (card.state.discuss.blank()) "" else card.state.discuss.typed(),
            .go, .no, .drop => "",
        };
        @memcpy(words[0..typed.len], typed);
        words[typed.len] = 0;
        const more = typed.len > 0;
        const argv = [_:null]?[*:0]const u8{ "boxstep", "line", &card.agent, &ref, @tagName(verb), "--json", if (more) "--" else null, if (more) words[0..typed.len :0].ptr else null };
        const slot = self.running(.line);
        slot.* = self.start(&argv);
        if (slot.* == null) return self.say("nothing sent: the host could not run boxstep");
        self.making = .{ .id = card.id, .version = version, .verb = verb };
    }

    /// `boxstep line` has ended: types the line it made into the terminal that holds the session it
    /// named, or says why nothing was sent.
    fn endLine(self: *Host, how: Ended) void {
        var job = self.take(.line);
        defer job.said.deinit();
        const made = self.making.?;
        self.making = null;
        self.dirty = true;
        const shown = if (self.card) |card| card.id.same(made.id) else false;
        const why = self.typeLine(made, how, &job, shown) orelse return;
        var buf: [120]u8 = undefined;
        const most = buf.len - "nothing sent: ".len;
        self.say(std.fmt.bufPrint(&buf, "nothing sent: {s}", .{why[0..@min(why.len, most)]}) catch "nothing sent");
        // What was on screen may be what is out of date.
        self.ask_due = 0;
        if (shown) self.card.?.due = true;
    }

    /// What a run that failed gives as the reason. One that is not a refusal goes to host.log.
    fn refusedBy(_: *const Host, verb: []const u8, how: Ended, said: []const u8) []const u8 {
        const last = lastLine(said);
        const refusal = "refused, nothing written: ";
        if (std.mem.startsWith(u8, last, refusal)) return last[refusal.len..];
        for ([_][]const u8{ "boxstep ", verb, " ", how.how, ": ", last[0..@min(last.len, 160)], "\n" }) |part| sys.writeAll(2, part) catch {};
        return "host.log says why";
    }

    /// Returns why nothing was typed, or null when it was.
    /// INVARIANT: I-D. A line goes only into the terminal that holds the session the core named, as
    /// the host knows it now: its agent may have ended, and the terminal be a shell.
    fn typeLine(self: *Host, made: Making, how: Ended, job: *const Job, shown: bool) ?[]const u8 {
        if (!how.ok) return self.refusedBy("line", how, job.said.slice());
        const parsed = std.json.parseFromSlice(LineFact, alloc, job.said.slice(), .{ .ignore_unknown_fields = true, .allocate = .alloc_always }) catch return "boxstep gave no line this host can read";
        defer parsed.deinit();
        const line = parsed.value.line;
        if (parsed.value.version != line_version or line.len == 0) return "boxstep gave no line this host can read";
        for (line) |byte| if (byte < 0x20 or byte == 0x7f) return "boxstep gave no line this host can read";
        const term = self.termHolding(parsed.value.session) orelse return "no terminal here holds its agent's session";
        if (term.status == .blocked) return "its agent is paused at a question of its own";
        // He left the card before the line was made. It still goes, but never in among what he types.
        if (!shown and !self.covered() and self.terms[self.active] == term) return "you are in its agent's terminal";
        // The line and its enter in one write, so nothing else he does can come between them.
        const typed = std.mem.concat(alloc, u8, &.{ line, "\r" }) catch return "the host is out of memory";
        defer alloc.free(typed);
        term.give(typed);
        self.spent(made.id, made.verb);
        if (made.verb == .discuss) {
            // INVARIANT: BOX-15 AC26, AC27. The reply is read in the terminal; nothing is recorded.
            if (shown) {
                const card = self.card.?;
                const from: Discussed = .{ .id = card.id, .from = card.from, .viewed = self.viewed };
                self.view(std.mem.indexOfScalar(*Term, self.terms, term).?);
                self.discussed = from;
            }
            return null;
        }
        const session = alloc.dupe(u8, parsed.value.session) catch return null;
        const copy = alloc.dupe(u8, line) catch {
            alloc.free(session);
            return null;
        };
        // One sent before for this thread is what this one takes the place of.
        for (&self.sent) |*slot| if (slot.*) |old| if (old.id.same(made.id)) {
            old.free();
            slot.* = null;
        };
        const slot = &self.sent[self.sent_next];
        self.sent_next = (self.sent_next + 1) % self.sent.len;
        if (slot.*) |old| old.free();
        slot.* = .{ .id = made.id, .version = made.version, .session = session, .line = copy, .quiet_from = now() };
        self.ask_due = 0;
        return null;
    }

    /// `boxstep card` has ended: what it said is what the card shows. When it can't be read the
    /// card keeps what it showed, or says that it is not known.
    fn endCard(self: *Host, how: Ended) void {
        var job = self.take(.card);
        defer job.said.deinit();
        const card = &(self.card orelse return);
        self.dirty = true;
        if (card.id.tag == .exchange) {
            card.failed = true;
            if (how.ok and !job.over and !job.said.failed) {
                const parsed = std.json.parseFromSlice(Exchange, alloc, job.said.slice(), .{ .ignore_unknown_fields = true, .allocate = .alloc_always }) catch return;
                if (parsed.value.version != 1 or !std.mem.eql(u8, parsed.value.key, card.id.text())) {
                    parsed.deinit();
                    return;
                }
                if (card.exchange) |old| old.deinit();
                card.exchange = parsed;
                card.failed = false;
            }
            return;
        }
        if (how.ok and !job.over and !job.said.failed) {
            if (std.json.parseFromSlice(CardFact, alloc, job.said.slice(), .{ .ignore_unknown_fields = true, .allocate = .alloc_always })) |parsed| {
                if (parsed.value.version == card_version) return self.takeCard(card, parsed);
                parsed.deinit();
            } else |_| {}
        }
        if (!card.failed) {
            var buf: [320]u8 = undefined;
            const last = lastLine(job.said.slice());
            sys.writeAll(2, std.fmt.bufPrint(&buf, "boxstep card {s} {s} --json {s}: {s}\n", .{ card.ofAgent(), card.ofNumber(), how.how, if (last.len > 0) last[0..@min(last.len, 160)] else "it printed nothing" }) catch "boxstep card failed\n") catch {};
        }
        card.failed = true;
    }

    fn takeCard(self: *Host, card: *Carded, parsed: std.json.Parsed(CardFact)) void {
        const thread = parsed.value.thread;
        const before = card.facts;
        card.facts = parsed;
        card.failed = false;
        if (before) |old| {
            if (old.value.thread.version != thread.version) {
                // INVARIANT: BOX-15 AC9, R1. Another text is on screen now, and he has not read it to its end.
                card.state.restart();
                var buf: [120]u8 = undefined;
                self.say(std.fmt.bufPrint(&buf, "{s} #{s} was revised: this is version {d}", .{ thread.agent, thread.number, thread.version }) catch "this thread was revised");
            } else if (!std.mem.eql(u8, thread.state, "asked")) card.state.shut();
            old.deinit();
        } else self.sawCard();
    }

    /// Hangs up on the terminal a host of the version before ran its list in.
    fn leaveLeftover(self: *Host) void {
        const term = self.leftover orelse return;
        _ = c.kill(-term.pty.pid, .HUP);
        _ = c.kill(-term.pty.pid, .CONT);
    }

    /// The thread a row of the threads list stands for, as the store last gave it.
    fn threadOf(self: *const Host, ref: []const u8) ?ThreadFact {
        const facts = self.facts orelse return null;
        const hash = std.mem.indexOfScalar(u8, ref, '#') orelse return null;
        for (facts.value.threads) |thread| {
            if (std.mem.eql(u8, thread.agent, ref[0..hash]) and std.mem.eql(u8, thread.number, ref[hash + 1 ..])) return thread;
        }
        return null;
    }

    /// The terminal that holds an agent's session, when this host has it, or the one he started
    /// for an agent while the store and the terminal have not both said which session is in it.
    fn termOf(self: *const Host, agent: AgentFact) ?*Term {
        if (agent.session) |session| if (self.termHolding(session)) |term| return term;
        for (self.terms) |term| {
            if (term.meant.tag == .none or term.leaving) continue;
            const whose = self.agentOf(term) orelse continue;
            if (std.mem.eql(u8, whose.handle, agent.handle)) return term;
        }
        return null;
    }

    fn termHolding(self: *const Host, session: []const u8) ?*Term {
        for (self.terms) |term| {
            if (term.session_len > 0 and !term.leaving and std.mem.eql(u8, session, term.session[0..term.session_len])) return term;
        }
        return null;
    }

    fn listModel(self: *const Host, arena: std.mem.Allocator, kind: List) list_zig.Model {
        return switch (kind) {
            .threads => self.threadsModel(arena),
            .agents => self.agentsModel(arena),
            .agent => self.viewModel(arena),
            .roles => self.rolesModel(arena),
            .places => self.placesModel(arena),
        };
    }

    /// What a list says when it has no rows. Not known is never said as none.
    fn emptyText(self: *const Host, none: []const u8) []const u8 {
        if (self.facts != null and !self.facts_failed) return none;
        return if (self.facts_failed) "not known: host.log says why" else "";
    }

    /// The threads list: every thread the store gave, each in one section.
    /// INVARIANT: BOX-14 AC10. A pinned thread is in the pinned section and no other.
    fn threadsModel(self: *const Host, arena: std.mem.Allocator) list_zig.Model {
        const names = [_]list_zig.Section{ pinned_section, ready_section, ruled_section, .{ .name = "held up" }, .{ .name = "closed today" } };
        const threads: []const ThreadFact = if (self.facts) |facts| facts.value.threads else &.{};
        const found = arena.alloc(Listed, threads.len) catch return .{ .title = "threads", .sections = &.{}, .empty = self.emptyText("no threads") };
        const at = wall();
        var n: usize = 0;
        for (threads) |thread| {
            if (n == found.len) break;
            const state = std.meta.stringToEnum(enum { asked, ruled, blocked, done, dropped }, thread.state) orelse continue;
            const closed = state == .done or state == .dropped;
            const pinned = thread.pinned_at != null;
            found[n] = .{
                .section = if (pinned) 0 else switch (state) {
                    .asked => 1,
                    .ruled => 2,
                    .blocked => 3,
                    .done, .dropped => 4,
                },
                .thing = .{
                    .pinned = pinned,
                    .order = thread.pinned_at orelse thread.since,
                    .whose = thread.agent,
                    .number = std.fmt.parseInt(u64, thread.number, 10) catch 0,
                    .said = "",
                    .about = "",
                },
                .row = .{
                    .id = list_zig.Id.of(.thread, std.fmt.allocPrint(arena, "{s}#{s}", .{ thread.agent, thread.number }) catch continue, 0),
                    .who = std.fmt.allocPrint(arena, "{s} #{s}", .{ thread.agent, thread.number }) catch continue,
                    .kind = thread.kind,
                    .what = thread.title,
                    // One that waits on another thread still asks; the store's word for it is not shown.
                    .when = ago(arena, if (state == .blocked) "asked" else thread.state, thread.since, at),
                    .finds = .{ thread.agent, thread.title },
                    // INVARIANT: BOX-14 AC11. A closed thread is quiet, but a pinned outcome not yet seen.
                    .quiet = closed and !thread.ready,
                    .can_pin = pinned or !closed,
                    .pinned = pinned,
                    .can_open = true,
                    .asks = state == .asked and !self.answered(list_zig.Id.of(.thread, std.fmt.allocPrint(arena, "{s}#{s}", .{ thread.agent, thread.number }) catch "", 0), thread.version),
                },
            };
            n += 1;
        }
        return .{ .title = "threads", .sections = sectioned(arena, &names, found[0..n]), .empty = self.emptyText("no threads") };
    }

    /// The agents list: every agent the store gave, every session it does not name, and every
    /// workspace with no agent, so each can be reached from here.
    fn agentsModel(self: *const Host, arena: std.mem.Allocator) list_zig.Model {
        const names = [_]list_zig.Section{ pinned_section, ready_section, .{ .name = "the rest" }, .{ .name = "no agent" }, .{} };
        const agents: []const AgentFact = if (self.facts) |facts| facts.value.agents else &.{};
        const found = arena.alloc(Listed, agents.len + self.terms.len + self.workspaces.len + 1) catch return .{ .title = "agents", .sections = &.{}, .empty = self.emptyText("no agents") };
        var n: usize = 0;
        for (agents) |agent| {
            if (n == found.len) break;
            const term = self.termOf(agent);
            const doing = self.doingOf(agent, term);
            found[n] = self.agentRow(arena, .{
                .name = agent.handle,
                .handle = agent.handle,
                .term = term,
                .doing = doing,
                .pinned_at = agent.pinned_at,
                .task = if (term) |held_in| held_in.screen.title[0..held_in.screen.title_len] else if (agent.session == null) "no session" else "not here",
                .place = if (term) |held_in| held_in.workspace.name.slice() else agent.workspace orelse "",
            });
            n += 1;
        }
        for (self.terms) |term| {
            if (n == found.len) break;
            if (!term.isAgents() or term.leaving or self.agentOf(term) != null) continue;
            found[n] = self.agentRow(arena, .{
                .name = self.nameOf(term),
                .term = term,
                .doing = self.doingOf(null, term),
                .task = term.screen.title[0..term.screen.title_len],
                .place = term.workspace.name.slice(),
            });
            n += 1;
        }
        for (self.workspaces, 0..) |ws, i| {
            if (n == found.len) break;
            var stays = false; // one with every terminal closing is as good as gone
            const has_agent = for (self.terms) |term| {
                if (term.workspace != ws or term.leaving) continue;
                stays = true;
                if (term.isAgents()) break true;
            } else false;
            if (has_agent or !stays) continue;
            found[n] = .{
                .section = 3,
                .thing = .{ .pinned = false, .order = @floatFromInt(i), .whose = ws.name.slice(), .said = "", .about = "" },
                .row = .{
                    .id = list_zig.Id.of(.workspace, ws.name.slice(), 0),
                    .who = ws.name.slice(),
                    .finds = .{ ws.name.slice(), "" },
                    .name = ws.name.slice(),
                    .can_open = true,
                },
            };
            n += 1;
        }
        // INVARIANT: "not known" is never said as none, and this row must not hide it.
        const unknown = if (n == 0) self.emptyText("") else "";
        // Until the store has first been heard from the row is not there: the cursor would be on it.
        if (n < found.len and (self.facts != null or self.facts_failed)) {
            found[n] = .{
                .section = 4,
                .thing = .{ .pinned = false, .order = 0, .said = "", .about = "" },
                .row = .{ .id = list_zig.Id.of(.new, "new", 0), .who = "new agent \u{2192}", .finds = .{ "new agent", "" }, .can_open = true },
            };
            n += 1;
        }
        return .{ .title = "agents", .title_right = unknown, .what_most = 48, .sections = sectioned(arena, &names, found[0..n]), .empty = self.emptyText("no agents") };
    }

    const AgentRow = struct {
        name: []const u8,
        /// The store's name for it, or empty for a session the store does not name.
        handle: []const u8 = "",
        term: ?*Term,
        doing: Doing,
        pinned_at: ?f64 = null,
        task: []const u8,
        place: []const u8,
    };

    fn agentRow(self: *const Host, arena: std.mem.Allocator, agent: AgentRow) Listed {
        const pinned = agent.pinned_at != null;
        // INVARIANT: BOX-14 AC6, AC7. The list and status row agree on who needs attention.
        const ready = agent.doing.word.mark() == .ready;
        const here = self.terms.len > 0 and agent.term != null and agent.term.? == self.terms[self.active];
        const tail = if (!here) agent.place else if (agent.place.len == 0) "here" else std.fmt.allocPrint(arena, "{s}   here", .{agent.place}) catch agent.place;
        return .{
            .section = if (pinned) 0 else if (ready) 1 else 2,
            .thing = .{
                .pinned = pinned,
                // One with no time to go by is after those that have one.
                .order = agent.pinned_at orelse if (agent.doing.since > 0) agent.doing.since else std.math.inf(f64),
                .whose = agent.name,
                .number = if (agent.term) |term| term.pty.id else 0,
                .said = "",
                .about = "",
            },
            .row = .{
                .id = list_zig.Id.of(.agent, agent.handle, if (agent.term) |term| term.pty.id else 0),
                .who = agent.name,
                .what = agent.task,
                .when = if (agent.doing.word == .none) "" else agent.doing.said(arena),
                .tail = tail,
                .finds = .{ agent.name, agent.place },
                .name = agent.name,
                .can_pin = agent.handle.len > 0,
                .pinned = pinned,
                .can_open = true,
                .session = renewal(self.agentOfId(list_zig.Id.of(.agent, agent.handle, if (agent.term) |term| term.pty.id else 0))),
            },
        };
    }

    /// A bare key in a list.
    fn listKey(self: *Host, key: keys_zig.Bare, bytes: []const u8) void {
        const kind = self.listed orelse return;
        var arena = std.heap.ArenaAllocator.init(alloc);
        defer arena.deinit();
        const model = self.listModel(arena.allocator(), kind);
        const state = &self.list_state[@backingInt(kind)];
        const page: isize = @intCast(self.pageRows());
        self.fold();
        self.dirty = true;
        switch (key) {
            .up => list_zig.move(arena.allocator(), model, state, -1),
            .down => list_zig.move(arena.allocator(), model, state, 1),
            .page_up => list_zig.move(arena.allocator(), model, state, -page),
            .page_down => list_zig.move(arena.allocator(), model, state, page),
            // Left clears what was typed to find; with nothing typed it leaves the list, and
            // an agent's view for the list it is under.
            .out => if (!list_zig.out(state)) {
                switch (kind) {
                    .agent => self.leaveView(),
                    .roles => self.leaveRoles(),
                    .places => self.leavePlace(),
                    else => self.leaveList(),
                }
            },
            .in => {
                const row = list_zig.current(arena.allocator(), model, state) orelse return;
                list_zig.enter(state);
                self.goIn(kind, arena.allocator(), model, row);
            },
            .other => {
                if (bytes.len == 0 or bytes[0] == 0x1b) return;
                if (state.finding) return list_zig.typeIn(arena.allocator(), model, state, bytes);
                if (bytes.len != 1) return;
                switch (keys_zig.inList(bytes[0]) orelse return) {
                    // INVARIANT: BOX-16 AC7, AC9. No find in an agent's view, nor in a list with no rows.
                    .find => if (list_zig.canFind(model, state)) list_zig.find(state),
                    .pin => self.pin(),
                    .restart => self.restart(),
                }
            },
        }
    }

    /// Right or enter on a row. A thread's card opens; an agent's view is drawn; a workspace's
    /// terminal comes into view. In an agent's view the first row is its terminal, and a
    /// shell's row is that shell.
    fn goIn(self: *Host, kind: List, arena: std.mem.Allocator, model: list_zig.Model, row: list_zig.Row) void {
        switch (row.id.tag) {
            .request => {
                const who = self.agentOfId(self.viewed);
                const fact = who.fact orelse return;
                if (!fact.can_request) return;
                const ws = if (who.term) |term| term.workspace else self.terms[self.active].workspace;
                const run = [_][]const u8{ "boxstep", "request", fact.handle };
                if (self.openRunning(ws, &run, true, .{}) == null) self.say("could not open consultation picker");
            },
            .exchange => {
                if (row.id.len != 32) return;
                list_zig.wentIn(arena, model, &self.list_state[@backingInt(kind)]);
                var card: Carded = .{ .id = row.id, .from = kind };
                @memcpy(card.agent[0..32], row.id.text());
                self.card = card;
                self.listed = null;
                self.dirty = true;
            },
            .thread => {
                const thread = self.threadOf(row.id.text()) orelse return;
                list_zig.wentIn(arena, model, &self.list_state[@backingInt(kind)]);
                self.openCard(thread.agent, thread.number, kind);
            },
            .agent => {
                list_zig.acted(&self.list_state[@backingInt(kind)]); // back out of the view is this row
                self.showView(row.id);
            },
            .action => {
                const term = self.agentOfId(self.viewed).term orelse return self.startAgent();
                self.view(std.mem.indexOfScalar(*Term, self.terms, term) orelse return);
            },
            .terminal => {
                const term = self.termWith(row.id.also) orelse return;
                term.via = self.viewed;
                self.view(std.mem.indexOfScalar(*Term, self.terms, term) orelse return);
            },
            .workspace => if (self.workspaceNamed(row.id.text())) |ws| self.viewWorkspace(ws),
            .new => {
                list_zig.acted(&self.list_state[@backingInt(kind)]); // left from there is this row
                self.openRoles(false);
            },
            .role, .shell => {
                list_zig.acted(&self.list_state[@backingInt(kind)]);
                if (row.id.tag == .role) {
                    const facts = (self.roles orelse return).value;
                    for (facts.roles, facts.fingerprints) |role, digest| {
                        if (!std.mem.eql(u8, role, row.id.text())) continue;
                        @memcpy(self.new.fingerprint[0..64], digest);
                        break;
                    } else return;
                }
                self.new.what = row.id;
                self.new.identity = .{};
                if (row.id.tag == .role and row.id.text()[0] != '@' and self.hasIdentities()) {
                    self.new.choosing_identity = true;
                    self.list_state[@backingInt(List.roles)] = .{};
                    return;
                }
                self.showPlaces(list_zig.Id.of(.place, self.terms[self.active].workspace.name.slice(), 0));
            },
            .identity, .workspace_default => {
                list_zig.acted(&self.list_state[@backingInt(kind)]);
                self.new.identity = row.id;
                self.showPlaces(list_zig.Id.of(.place, self.terms[self.active].workspace.name.slice(), 0));
            },
            .place => if (self.workspaceNamed(row.id.text())) |ws| self.startNew(ws, ws.folder),
            .more => self.walk(self.new.home, null),
            .folder => for (self.new.folders) |name| {
                if (!list_zig.Id.hashed(.folder, name).same(row.id)) continue;
                const at = self.new.path orelse return;
                const into = sys.Path.from("{s}{s}{s}", .{ at.slice(), if (at.len == 1) "" else "/", name }) catch return self.say("that folder's path is too long");
                return self.walk(into, null);
            },
            .start => self.startNew(null, self.new.path orelse return),
            .none => {},
        }
    }

    // ---- starting an agent

    /// Starts a session for the agent the view is of. The core says what to run and where.
    fn startAgent(self: *Host) void {
        const fact = self.agentOfId(self.viewed).fact orelse return;
        if (fact.session != null) return;
        self.launchAgent(.{ .agent = list_zig.Id.of(.agent, fact.handle, 0) });
    }

    /// Asks the core what starts it, and goes on in `endLaunch`.
    fn launchAgent(self: *Host, one: Starting) void {
        if (self.starting != null or one.agent.len == one.agent.key.len) return;
        var handle: [64:0]u8 = @splat(0);
        @memcpy(handle[0..one.agent.len], one.agent.text());
        const first = [_:null]?[*:0]const u8{ "boxstep", "launch", &handle, "--bound", "--json" };
        const again = [_:null]?[*:0]const u8{ "boxstep", "launch", &handle, "--again", "--bound", "--json" };
        const slot = self.running(.launch);
        slot.* = self.start(if (one.again > 0) &again else &first);
        if (slot.* == null) return self.sayNotStarted(one.agent.text(), "the host could not run boxstep", if (one.again > 0) .kept else .none);
        self.starting = one;
    }

    /// What `restart` does for an agent. One the store does not name has no role to start, and one
    /// whose session is in no terminal of this host runs somewhere else.
    fn renewal(who: Agent) @FieldType(list_zig.Row, "session") {
        const fact = who.fact orelse return .none;
        const term = who.term orelse return if (fact.session == null) .start else .none;
        return if (term.leaving or term.again != null) .none else .restart;
    }

    /// `s` on an agent's row, or alt+s there or in its terminal: a new session for that agent. It
    /// starts at once when there is none, and asks first when one is to end.
    fn restart(self: *Host) void {
        var who: Agent = .{};
        if (self.listed) |kind| {
            var arena = std.heap.ArenaAllocator.init(alloc);
            defer arena.deinit();
            const state = &self.list_state[@backingInt(kind)];
            const row = list_zig.current(arena.allocator(), self.listModel(arena.allocator(), kind), state) orelse return;
            if (row.session == .none) return;
            list_zig.acted(state); // INVARIANT: BOX-22 AC18. The cursor stays on this agent wherever its row goes.
            who = self.agentOfId(if (row.id.tag == .action) self.viewed else row.id);
        } else if (self.card == null) {
            const term = self.terms[self.active];
            who = .{ .fact = self.agentOf(term), .term = term };
        }
        switch (renewal(who)) {
            .none => {},
            .start => self.launchAgent(.{ .agent = list_zig.Id.of(.agent, who.fact.?.handle, 0), .stay = true }),
            .restart => {
                self.asking = .{ .what = .restart, .term = who.term.? };
                self.dirty = true;
            },
        }
    }

    fn endLaunch(self: *Host, how: Ended) void {
        var job = self.take(.launch);
        defer job.said.deinit();
        self.dirty = true;
        const one = self.starting.?;
        self.starting = null;
        const old = self.termWith(one.again);
        const why = self.openAgent(one, old, how, job.said.slice()) orelse return;
        self.sayNotStarted(one.agent.text(), why, if (old != null) .kept else .none);
    }

    /// Returns why it was not started, or null when its program is running, or is to when `old`'s
    /// has ended.
    fn openAgent(self: *Host, one: Starting, old: ?*Term, how: Ended, said: []const u8) ?[]const u8 {
        if (!how.ok) return self.refusedBy("launch", how, said);
        const parsed = std.json.parseFromSlice(LaunchFact, alloc, said, .{ .ignore_unknown_fields = true, .allocate = .alloc_always }) catch return "boxstep did not say what to run";
        var kept = false;
        defer if (!kept) parsed.deinit();
        const what = parsed.value;
        if (what.version != launch_version or what.run.len == 0 or what.folder.len == 0) return "boxstep did not say what to run";
        if (old) |term| {
            if (term.leaving or term.again != null) return null;
            const front = sys.tcgetpgrp(term.pty.master);
            endProgram(term);
            term.again = .{ .launch = parsed, .agent = one.agent, .group = if (front > 1 and front != term.pty.pid) front else 0 };
            kept = true;
            return null;
        }
        const term = self.openIn(if (one.in.len > 0) one.in.text() else what.workspace, what.folder, what.run, false, one.agent) orelse return "the host could not start a terminal";
        if (!one.stay) self.starting = .{ .agent = one.agent, .in = one.in, .term = term, .show_at = now() + start_wait };
        return null;
    }

    /// Opens a terminal in the workspace of that name, or else in the folder's, making it when
    /// there is none.
    fn openIn(self: *Host, named: ?[]const u8, folder: []const u8, run: []const []const u8, show: bool, meant: list_zig.Id) ?*Term {
        const there = self.workspaces.len;
        const ws = self.workspaceFor(named, folder) orelse return null;
        return self.openRunning(ws, run, show, meant) orelse {
            if (self.workspaces.len > there) {
                self.workspaces = self.workspaces[0..there];
                alloc.destroy(ws);
            }
            return null;
        };
    }

    /// The agent's workspace, made again when it is gone. For an agent that has been in none, the
    /// one of the folder it ran in, or a new one named for that folder.
    fn workspaceFor(self: *Host, named: ?[]const u8, folder: []const u8) ?*Workspace {
        if (named) |name| if (validName(name)) return self.workspaceNamed(name) orelse self.addWorkspace(name, folder);
        for (self.workspaces) |ws| {
            if (std.mem.eql(u8, ws.folder.slice(), folder)) return ws;
        }
        // What a name can't have becomes `-`.
        var made: [64]u8 = undefined;
        const base = std.mem.trimStart(u8, std.fs.path.basename(folder), ".");
        const plain = made[0..@min(base.len, made.len)];
        for (plain, base[0..plain.len]) |*to, ch| to.* = if (std.ascii.isAlphanumeric(ch) or ch == '-' or ch == '_' or ch == '.') ch else '-';
        const name = if (validName(plain)) plain else "home";
        if (self.workspaceNamed(name) == null) return self.addWorkspace(name, folder);
        for (2..100) |n| {
            var buf: [80]u8 = undefined;
            const next = std.fmt.bufPrint(&buf, "{s}-{d}", .{ name[0..@min(name.len, 60)], n }) catch return null;
            if (self.workspaceNamed(next) == null) return self.addWorkspace(next, folder);
        }
        return null;
    }

    /// INVARIANT: BOX-22 AC21. It says whether the session an agent had goes on or has ended.
    fn sayNotStarted(self: *Host, agent: []const u8, why: []const u8, had: enum { none, kept, ended }) void {
        var buf: [120]u8 = undefined;
        const head = switch (had) {
            .none => std.fmt.bufPrint(&buf, "{s} did not start: ", .{agent}),
            .kept => std.fmt.bufPrint(&buf, "{s} goes on, not restarted: ", .{agent}),
            .ended => std.fmt.bufPrint(&buf, "{s} ended and did not start again: ", .{agent}),
        } catch return;
        const n = @min(why.len, buf.len - head.len);
        @memcpy(buf[head.len..][0..n], why[0..n]);
        self.say(buf[0 .. head.len + n]);
        self.notice_footed = true;
    }

    /// The last line a terminal showed, from its beginning when it takes several rows: what a
    /// program that gave up said of it.
    fn lastShown(term: *const Term, buf: *[400]u8) []const u8 {
        const seen = &term.screen;
        const grid = seen.grids[@intFromBool(seen.alt)];
        const cols: usize = seen.cols;
        const wide = @min(cols, buf.len / 4);
        var row: usize = seen.rows;
        while (row > 0) : (row -= 1) {
            if (std.mem.trim(u8, screen_zig.cellsText(grid[(row - 1) * cols ..][0..wide], buf), " ").len > 0) break;
        } else return "";
        // A row full to its last column runs on into the next.
        while (row > 1 and grid[(row - 1) * cols - 1].char != ' ') row -= 1;
        return std.mem.trim(u8, screen_zig.cellsText(grid[(row - 1) * cols ..][0..wide], buf), " ");
    }

    // ---- a new agent, or a shell: what, then where (BOX-17 AC44 to AC49)

    /// Draws the list of roles, on its first row.
    fn openRoles(self: *Host, by_key: bool) void {
        self.closeCard();
        self.new.by_key = by_key;
        self.new.choosing_identity = false;
        self.list_state[@backingInt(List.roles)] = .{};
        self.roles_due = true; // the ones it has are shown meanwhile
        self.showList(.roles);
    }

    /// Left from the roles: where he opened them from.
    fn hasIdentities(self: *const Host) bool {
        return if (self.roles) |parsed| parsed.value.identities.len != 0 else false;
    }

    fn leaveRoles(self: *Host) void {
        if (self.new.choosing_identity) {
            self.new.choosing_identity = false;
            self.list_state[@backingInt(List.roles)] = .{ .cursor = self.new.what, .fresh = false };
            return;
        }
        if (self.new.by_key) return self.leaveList();
        self.showList(.agents); // its cursor is on the row he went in by
    }

    fn rolesModel(self: *const Host, arena: std.mem.Allocator) list_zig.Model {
        if (self.new.choosing_identity) {
            var picker: list_zig.Model = .{ .title = "Git identity", .sections = &.{} };
            const names = (self.roles orelse return picker).value.identities;
            const choices = arena.alloc(list_zig.Row, names.len + 1) catch return picker;
            choices[0] = .{ .id = list_zig.Id.of(.workspace_default, "default", 0), .who = "workspace default or inherited", .can_open = true };
            for (names, choices[1..]) |name, *row| {
                row.* = .{ .id = list_zig.Id.of(.identity, name, 0), .who = name, .finds = .{ name, "" }, .can_open = true };
            }
            picker.sections = arena.dupe(list_zig.Section, &.{.{ .rows = choices }}) catch return picker;
            return picker;
        }
        const roles: []const []const u8 = if (self.roles) |parsed| parsed.value.roles else &.{};
        var model: list_zig.Model = .{ .title = "new agent", .sections = &.{} };
        // Until they are known there are no rows: the cursor would be on the shell.
        if (self.roles == null and !self.roles_failed) return model;
        if (roles.len == 0 and self.roles_failed) model.title_right = "roles not known: host.log says why";
        const rows = arena.alloc(list_zig.Row, roles.len) catch return model;
        var n: usize = 0;
        for (roles) |role| {
            const id = list_zig.Id.of(.role, role, 0);
            if (role.len == 0 or id.len < role.len) continue; // no name to start it by
            rows[n] = .{ .id = id, .who = role, .finds = .{ role, "" }, .name = role, .can_open = true };
            n += 1;
        }
        const alone = arena.dupe(list_zig.Row, &.{.{ .id = list_zig.Id.of(.shell, "shell", 0), .who = "shell", .finds = .{ "shell", "" }, .can_open = true }}) catch return model;
        model.sections = arena.dupe(list_zig.Section, &.{ .{ .name = "role", .rows = rows[0..n] }, .{ .rows = alone } }) catch &.{};
        return model;
    }

    fn endRoles(self: *Host, how: Ended) void {
        var job = self.take(.roles);
        defer job.said.deinit();
        self.dirty = true;
        self.roles_failed = true;
        if (!how.ok) {
            _ = self.refusedBy("roles", how, job.said.slice());
            return;
        }
        const parsed = std.json.parseFromSlice(RolesFact, alloc, job.said.slice(), .{ .ignore_unknown_fields = true, .allocate = .alloc_always }) catch return;
        if (parsed.value.version != roles_version or parsed.value.fingerprints.len != parsed.value.roles.len) return parsed.deinit();
        for (parsed.value.fingerprints) |digest| if (digest.len != 64) return parsed.deinit();
        if (self.roles) |old| old.deinit();
        self.roles = parsed;
        self.roles_failed = false;
    }

    /// Draws the list of places to start it in: the workspaces.
    fn showPlaces(self: *Host, on: list_zig.Id) void {
        self.stopReading();
        self.new.forget();
        self.new.path = null;
        self.new.home = sys.homeDir() orelse sys.Path.from("/", .{}) catch unreachable;
        self.list_state[@backingInt(List.places)] = .{ .cursor = on, .fresh = false };
        self.showList(.places);
    }

    /// Draws a folder: starting in it, and the folders in it. `out_of` is the one he came up from.
    fn walk(self: *Host, path: sys.Path, out_of: ?list_zig.Id) void {
        self.stopReading();
        self.new.forget();
        self.new.path = path;
        self.new.out_of = out_of;
        self.list_state[@backingInt(List.places)] = .{};
        self.dirty = true;
        const slot = self.running(.folders);
        slot.* = self.begin(.{ .folders = self.new.path.?.z() });
        if (slot.* == null) self.new.read = true;
    }

    /// A folder he has left is not waited for.
    fn stopReading(self: *Host) void {
        const slot = self.running(.folders);
        if (slot.*) |*job| self.abandon(job);
        slot.* = null;
    }

    fn endFolders(self: *Host, how: Ended) void {
        var job = self.take(.folders);
        defer job.said.deinit();
        const new = &self.new;
        self.dirty = true;
        new.read = true;
        defer new.out_of = null;
        const path = new.path orelse return;
        if (how.ok) take: {
            const text = alloc.dupe(u8, job.said.slice()) catch break :take;
            const names = alloc.alloc([]const u8, std.mem.countScalar(u8, text, 0)) catch {
                alloc.free(text);
                break :take;
            };
            var it = std.mem.splitScalar(u8, text, 0);
            for (names) |*name| name.* = it.next().?;
            std.mem.sort([]const u8, names, {}, struct {
                fn before(_: void, a: []const u8, b: []const u8) bool {
                    return switch (std.ascii.orderIgnoreCase(a, b)) {
                        .lt => true,
                        .gt => false,
                        .eq => std.mem.lessThan(u8, a, b),
                    };
                }
            }.before);
            new.folders = names;
            new.folders_text = text;
        } else if (self.listed == .places) {
            var arena = std.heap.ArenaAllocator.init(alloc);
            defer arena.deinit();
            self.say(std.fmt.allocPrint(arena.allocator(), "the folders in {s} can't be read", .{self.tilde(arena.allocator(), path.slice())}) catch "its folders can't be read");
        }
        const state = &self.list_state[@backingInt(List.places)];
        if (new.out_of) |id| if (state.fresh) {
            state.* = .{ .cursor = id, .fresh = false };
        };
    }

    /// Left from a place: up one folder, on the one he was in; from the home folder the
    /// workspaces, and from those the roles.
    fn leavePlace(self: *Host) void {
        const path = self.new.path orelse return self.showList(.roles); // on the row he went in by
        if (path.len <= self.new.home.len) return self.showPlaces(list_zig.Id.of(.more, "more", 0));
        const up = std.fs.path.dirname(path.slice()) orelse "/";
        self.walk(sys.Path.from("{s}", .{up}) catch unreachable, list_zig.Id.hashed(.folder, std.fs.path.basename(path.slice())));
    }

    /// A path as he would write it: his home folder is `~`.
    fn tilde(self: *const Host, arena: std.mem.Allocator, path: []const u8) []const u8 {
        return shortened(arena, self.new.home.slice(), path);
    }

    fn placesModel(self: *const Host, arena: std.mem.Allocator) list_zig.Model {
        const new = &self.new;
        var model: list_zig.Model = .{ .title = std.fmt.allocPrint(arena, "start {s} in", .{new.name()}) catch "start in", .sections = &.{} };
        if (new.path) |path| {
            model.title_right = self.tilde(arena, path.slice());
            // On the way up there are no rows until they are read: the cursor is to be on the
            // folder he was in, and never meanwhile on the row that starts something.
            if (new.out_of != null and !new.read) return model;
            const start_row = arena.dupe(list_zig.Row, &.{.{
                .id = list_zig.Id.of(.start, "start", 0),
                .who = std.fmt.allocPrint(arena, "start {s} here \u{2192}", .{new.name()}) catch "start here",
                .can_open = true,
                .starts = true,
            }}) catch return model;
            const rows = arena.alloc(list_zig.Row, new.folders.len) catch return model;
            for (rows, new.folders) |*row, name| row.* = .{
                .id = list_zig.Id.hashed(.folder, name),
                .who = std.fmt.allocPrint(arena, "{s} \u{2192}", .{name}) catch name,
                .finds = .{ name, "" },
                .name = name,
                .can_open = true,
            };
            model.sections = arena.dupe(list_zig.Section, &.{ .{ .rows = start_row }, .{ .name = "folders", .rows = rows } }) catch &.{};
            return model;
        }
        const rows = arena.alloc(list_zig.Row, self.workspaces.len) catch return model;
        var n: usize = 0;
        for (self.workspaces) |ws| {
            const stays = for (self.terms) |term| {
                if (term.workspace == ws and !term.leaving) break true;
            } else false;
            if (!stays) continue;
            rows[n] = .{
                .id = list_zig.Id.of(.place, ws.name.slice(), 0),
                .who = ws.name.slice(),
                .what = self.tilde(arena, ws.folder.slice()),
                .tail = if (ws == self.terms[self.active].workspace) "here" else "",
                .finds = .{ ws.name.slice(), "" },
                .name = ws.name.slice(),
                .can_open = true,
                .starts = true,
            };
            n += 1;
        }
        const more = arena.dupe(list_zig.Row, &.{.{ .id = list_zig.Id.of(.more, "more", 0), .who = "another folder \u{2192}", .finds = .{ "another folder", "" }, .can_open = true }}) catch return model;
        model.sections = arena.dupe(list_zig.Section, &.{ .{ .name = "workspaces", .rows = rows[0..n] }, .{ .rows = more } }) catch &.{};
        return model;
    }

    /// Starts what he chose, in a workspace, or in a folder and so in that folder's workspace. A
    /// shell opens at once; for an agent the core says what to run.
    fn startNew(self: *Host, ws: ?*Workspace, in: sys.Path) void {
        if (self.starting != null) return;
        const what = self.new.what;
        var buf: [c.PATH_MAX]u8 = undefined;
        const real = sys.realpath(in.z(), &buf) orelse return self.sayNotStarted(self.new.name(), "its folder is gone", .none);
        const folder = std.mem.sliceTo(real, 0);
        const named = if (ws) |one| one.name.slice() else null;
        if (what.tag != .role) {
            if (self.openIn(named, folder, &.{}, true, .{}) == null) self.sayNotStarted("a shell", "the host could not start a terminal", .none);
            return;
        }
        var role: [64:0]u8 = @splat(0);
        @memcpy(role[0..what.len], what.text());
        const argv = [_:null]?[*:0]const u8{ "boxstep", "launch", "--role", &role, "--in", real, "--expect", &self.new.fingerprint, "--bound", "--json" };
        const choice = self.new.identity;
        var ref: [64:0]u8 = @splat(0);
        @memcpy(ref[0..choice.len], choice.text());
        const selected = [_:null]?[*:0]const u8{ "boxstep", "launch", "--role", &role, "--in", real, "--identity", &ref, "--expect", &self.new.fingerprint, "--bound", "--json" };
        const slot = self.running(.launch);
        slot.* = if (choice.tag == .identity) self.start(&selected) else self.start(&argv);
        if (slot.* == null) return self.sayNotStarted(what.text(), "the host could not run boxstep", .none);
        self.starting = .{ .agent = what, .in = if (named) |name| list_zig.Id.of(.place, name, 0) else .{} };
    }

    // ---- an agent's view

    /// One agent as the store and the host know it now. Either may not: an agent with no
    /// session here has no terminal, and a session the store has not named has no fact.
    const Agent = struct { fact: ?AgentFact = null, term: ?*Term = null };

    fn termWith(self: *const Host, id: u64) ?*Term {
        for (self.terms) |term| {
            if (id != 0 and term.pty.id == id) return term;
        }
        return null;
    }

    /// The agent a row of the agents list stands for: by its name when the store gave it one,
    /// else by the terminal its session is in.
    fn agentOfId(self: *const Host, id: list_zig.Id) Agent {
        if (id.tag != .agent) return .{};
        if (id.len == 0) {
            const term = self.termWith(id.also) orelse return .{};
            return if (!term.isAgents()) .{} else .{ .fact = self.agentOf(term), .term = term };
        }
        const facts = self.facts orelse return .{};
        for (facts.value.agents) |agent| {
            if (std.mem.eql(u8, agent.handle, id.key[0..id.len])) return .{ .fact = agent, .term = self.termOf(agent) };
        }
        return .{};
    }

    /// The workspace an agent is in, when this host has it.
    fn placeOf(self: *const Host, who: Agent) ?*Workspace {
        if (who.term) |term| return term.workspace;
        const fact = who.fact orelse return null;
        return self.workspaceNamed(fact.workspace orelse return null);
    }

    const Doing = struct {
        word: Word,
        since: f64,
        guessed: bool = false,

        /// INVARIANT: BOX-19 AC9. A word the host only guesses at is never said without its `?`.
        fn said(self: Doing, arena: std.mem.Allocator) []const u8 {
            const name = @tagName(self.word);
            const word = if (self.guessed) std.fmt.allocPrint(arena, "{s}?", .{name}) catch name else name;
            return ago(arena, word, self.since, wall());
        }
    };

    /// What an agent is doing and since when, as its row says it in the list and in its view.
    fn doingOf(self: *const Host, fact: ?AgentFact, term: ?*const Term) Doing {
        const asked = if (fact) |agent| agent.asked > 0 else false;
        const word: Word = if (term) |held_in| self.wordOf(held_in) else if (asked) .asked else .none;
        const since: f64 = if (word == .asked and fact != null) fact.?.asked_since orelse 0 else if (term) |held_in| @floatFromInt(held_in.since) else 0;
        return .{ .word = word, .since = since, .guessed = if (term) |held_in| guessing(held_in) else false };
    }

    fn guessing(term: *const Term) bool {
        return term.guessed and term.session_len > 0;
    }

    /// The name on the view's first line: the agent's, or its program's until the store names it.
    fn viewedName(self: *const Host) []const u8 {
        const who = self.agentOfId(self.viewed);
        if (who.fact) |fact| return fact.handle;
        if (who.term) |term| return self.nameOf(term);
        return self.viewed.key[0..self.viewed.len];
    }

    /// An agent's view: the way in to it, its open threads, and the shells of its workspace.
    /// INVARIANT: BOX-13 AC11. A closed thread is not here, but a pinned outcome not yet seen.
    fn viewModel(self: *const Host, arena: std.mem.Allocator) list_zig.Model {
        const who = self.agentOfId(self.viewed);
        const handle: []const u8 = if (who.fact) |fact| fact.handle else "";
        const place: []const u8 = if (who.term) |term| term.workspace.name.slice() else if (who.fact) |fact| fact.workspace orelse "" else "";
        // With no terminal here there is no way in, and the first line says which it lacks.
        const lacks: []const u8 = if (who.term != null or who.fact == null) "" else if (who.fact.?.session == null) "no session" else "not here";
        var model: list_zig.Model = .{
            .title = self.viewedName(),
            .can_find = false,
            .title_right = if (lacks.len == 0) place else if (place.len == 0) lacks else std.fmt.allocPrint(arena, "{s}   {s}", .{ place, lacks }) catch lacks,
            .sections = &.{},
            .empty = if (lacks.len > 0) std.fmt.allocPrint(arena, "{s}, and no open threads", .{lacks}) catch lacks else self.emptyText("no longer listed"),
        };
        const threads: []const ThreadFact = if (self.facts) |facts| facts.value.threads else &.{};
        const exchanges: []const Exchange = if (self.facts) |facts| facts.value.consultations else &.{};
        if (self.facts != null and self.facts.?.value.consultations_unavailable) model.title_right = "consultations unavailable";
        const found = arena.alloc(Listed, 2 + threads.len + self.terms.len + exchanges.len) catch return model;
        const at = wall();
        var n: usize = 0;
        if (who.term) |term| {
            const doing = self.doingOf(who.fact, term);
            found[n] = .{
                .section = 0,
                .thing = .{ .pinned = false, .order = 0, .said = "", .about = "" },
                .row = .{
                    .id = list_zig.Id.of(.action, "go", 0),
                    .who = "go to agent \u{2192}",
                    .what = term.screen.title[0..term.screen.title_len],
                    .when = if (doing.word == .none) "" else doing.said(arena),
                    .can_pin = handle.len > 0,
                    .pinned = who.fact != null and who.fact.?.pinned_at != null,
                    .can_open = true,
                    .session = renewal(who),
                },
            };
            n += 1;
        } else if (who.fact != null and who.fact.?.session == null) {
            // INVARIANT: BOX-17 AC38. The same row, so the cursor stays on it once there is a way in.
            const doing = self.doingOf(who.fact, null);
            found[n] = .{
                .section = 0,
                .thing = .{ .pinned = false, .order = 0, .said = "", .about = "" },
                .row = .{
                    .id = list_zig.Id.of(.action, "go", 0),
                    .who = "start agent \u{2192}",
                    .when = if (doing.word == .none) "no session" else doing.said(arena),
                    .can_pin = true,
                    .pinned = who.fact.?.pinned_at != null,
                    .can_open = true,
                    .session = renewal(who),
                },
            };
            n += 1;
        }
        for (threads) |thread| {
            if (handle.len == 0 or !std.mem.eql(u8, thread.agent, handle)) continue;
            const state = std.meta.stringToEnum(enum { asked, ruled, blocked, done, dropped }, thread.state) orelse continue;
            if ((state == .done or state == .dropped) and !thread.ready) continue;
            found[n] = .{
                .section = switch (state) {
                    .asked => 1,
                    .done, .dropped => 2,
                    .ruled => 3,
                    .blocked => 4,
                },
                // Oldest first and nothing else: here a pin is a fact on the row, not a place.
                .thing = .{ .pinned = false, .order = thread.since, .whose = thread.agent, .number = std.fmt.parseInt(u64, thread.number, 10) catch 0, .said = "", .about = "" },
                .row = .{
                    .id = list_zig.Id.of(.thread, std.fmt.allocPrint(arena, "{s}#{s}", .{ thread.agent, thread.number }) catch continue, 0),
                    .who = std.fmt.allocPrint(arena, "#{s}", .{thread.number}) catch continue,
                    .kind = thread.kind,
                    .what = thread.title,
                    .when = ago(arena, if (state == .blocked) "asked" else thread.state, thread.since, at),
                    .can_pin = true,
                    .pinned = thread.pinned_at != null,
                    .can_open = true,
                    .asks = state == .asked and !self.answered(list_zig.Id.of(.thread, std.fmt.allocPrint(arena, "{s}#{s}", .{ thread.agent, thread.number }) catch "", 0), thread.version),
                },
            };
            n += 1;
        }
        // INVARIANT: BOX-17 AC5. Every shell of its workspace is a row here, so none is without a way in.
        if (self.placeOf(who)) |ws| {
            for (self.terms) |term| {
                if (term.workspace != ws or term.isAgents() or term.leaving) continue;
                found[n] = .{
                    .section = 5,
                    .thing = .{ .pinned = false, .order = @floatFromInt(term.pty.id), .said = "", .about = "" },
                    .row = .{
                        .id = list_zig.Id.of(.terminal, "", term.pty.id),
                        .who = std.fmt.allocPrint(arena, "{s} \u{2192}", .{term.name[0..term.name_len]}) catch continue,
                        .can_open = true,
                    },
                };
                n += 1;
            }
        }
        if (who.fact != null and who.fact.?.can_request) {
            found[n] = .{
                .section = 6,
                .thing = .{ .pinned = false, .order = -1, .said = "", .about = "" },
                .row = .{ .id = list_zig.Id.of(.request, handle, 0), .who = "request consultation →", .can_open = true },
            };
            n += 1;
        }
        for (exchanges, 0..) |item, i| {
            const peer = if (std.mem.eql(u8, item.requester, handle)) item.recipient else if (std.mem.eql(u8, item.recipient, handle)) item.requester else continue;
            found[n] = .{
                .section = 6,
                .thing = .{ .pinned = false, .order = @floatFromInt(i), .said = "", .about = "" },
                .row = .{ .id = list_zig.Id.of(.exchange, item.key, 0), .who = peer, .what = item.id, .when = item.state, .can_open = true },
            };
            n += 1;
        }
        std.mem.sort(Listed, found[0..n], {}, Listed.before);
        const rows = arena.alloc(list_zig.Row, n) catch return model;
        var counted: [7]usize = @splat(0);
        for (found[0..n], rows) |one, *row| {
            row.* = one.row;
            counted[one.section] += 1;
        }
        // An outcome not yet seen follows the threads that ask, in their section.
        const names = [_]list_zig.Section{ .{}, ready_section, ruled_section, .{ .name = "held up" }, .{ .name = "terminals" }, .{ .name = "consultations" } };
        const sizes = [_]usize{ counted[0], counted[1] + counted[2], counted[3], counted[4], counted[5], counted[6] };
        const sections = arena.alloc(list_zig.Section, names.len) catch return model;
        var from: usize = 0;
        for (names, sizes, sections) |name, size, *section| {
            section.* = .{ .name = name.name, .look = name.look, .rows = rows[from..][0..size] };
            from += size;
        }
        model.sections = if (counted[6] == 0) sections[0 .. sections.len - 1] else sections;
        return model;
    }

    /// Draws an agent's view over the terminal in view, on its first row.
    fn showView(self: *Host, who: list_zig.Id) void {
        self.viewed = who;
        self.list_state[@backingInt(List.agent)] = .{};
        self.showList(.agent);
    }

    /// Left from the view: up to the agents list, on this agent's row. What was typed to find
    /// there is as he left it.
    fn leaveView(self: *Host) void {
        const state = &self.list_state[@backingInt(List.agents)];
        state.cursor = self.viewed;
        state.fresh = false;
        state.moved = true;
        state.came_from = null;
        self.showList(.agents);
    }

    /// alt+v: up from a terminal. From an agent's, to its view, on the first row. From a
    /// shell, to the view of the agent he came to it through, or else of its workspace's first
    /// agent, on that shell's row; with no agent there, to its workspace's row in the agents
    /// list. Only a terminal has an up: in a list, a view or a card it does nothing.
    fn goUp(self: *Host) void {
        const term = self.terms[self.active];
        if (self.covered()) return;
        // Left from the view is the agents list as if opened now, not as he last left it.
        self.list_state[@backingInt(List.agents)] = .{};
        if (term.isAgents())
            return self.showView(list_zig.Id.of(.agent, if (self.agentOf(term)) |agent| agent.handle else "", term.pty.id));
        // INVARIANT: BOX-17 AC9. Out through the view he went in by, while that agent is still of this workspace.
        var who: ?list_zig.Id = if (self.placeOf(self.agentOfId(term.via))) |ws| (if (ws == term.workspace) term.via else null) else null;
        if (who == null) {
            for (self.terms) |other| {
                if (other.workspace != term.workspace or !other.isAgents() or other.leaving) continue;
                who = list_zig.Id.of(.agent, if (self.agentOf(other)) |agent| agent.handle else "", other.pty.id);
                break;
            }
        }
        if (who) |agent| {
            self.showView(agent);
            self.list_state[@backingInt(List.agent)] = .{ .cursor = list_zig.Id.of(.terminal, "", term.pty.id), .fresh = false };
            return;
        }
        self.list_state[@backingInt(List.agents)] = .{ .cursor = list_zig.Id.of(.workspace, term.workspace.name.slice(), 0), .fresh = false };
        self.showList(.agents);
    }

    /// Pins the thing a row stands for, or ends its pin.
    fn pinRow(self: *Host, row: list_zig.Row) void {
        if (!row.can_pin) return;
        switch (row.id.tag) {
            .agent => self.change(if (row.pinned) .unpin else .pin, row.id.text(), ""),
            // INVARIANT: BOX-13 AC17. On the way in, the key that pins is the agent's.
            .action => self.change(if (row.pinned) .unpin else .pin, self.viewed.text(), ""),
            .thread => {
                const thread = self.threadOf(row.id.text()) orelse return;
                if (!row.pinned) return self.change(.pin, thread.agent, thread.number);
                // A thread pinned only through its agent: the pin that ends is the agent's.
                const agents = if (thread.pin) |whose| std.mem.eql(u8, whose, "agent") else false;
                self.change(.unpin, thread.agent, if (agents) "" else thread.number);
            },
            else => {},
        }
    }

    /// Puts a sentence on the status line until the next key.
    fn say(self: *Host, text: []const u8) void {
        self.notice_footed = false;
        self.notice_style = false;
        self.notice_keys = false;
        self.notice_len = @min(text.len, self.notice.len);
        // Cut between characters: half of one would keep the whole sentence off the row.
        while (self.notice_len > 0 and !std.unicode.utf8ValidateSlice(text[0..self.notice_len])) self.notice_len -= 1;
        @memcpy(self.notice[0..self.notice_len], text[0..self.notice_len]);
        self.dirty = true;
    }

    // ---- his own colors

    fn readKeys(self: *Host) void {
        const path = sys.configFile("keybindings.yaml") catch return;
        var buf: [style_most]u8 = undefined;
        const found: StyleFile = if (sys.readSmall(path.z(), &buf)) |text| .{ .text = text } else |err| switch (err) {
            error.NotThere => .none,
            error.Unreadable => .unreadable,
        };
        if (found.same(self.key_file)) return;
        const kept: StyleFile = if (found == .text) .{ .text = alloc.dupe(u8, found.text) catch return } else found;
        if (self.key_file == .text) alloc.free(self.key_file.text);
        self.key_file = kept;
        self.dirty = true;
        const result: keys_zig.Result = switch (found) {
            .none => .{ .map = .{} },
            .unreadable => .{ .issue = .{ .line = 0, .why = "cannot read file (16 KiB max)" } },
            .text => keys_zig.parse(found.text),
        };
        switch (result) {
            .map => |map| {
                keys_zig.active = map;
                self.prefix = false;
                if (self.notice_keys) self.notice_len = 0;
                self.notice_keys = false;
            },
            .issue => |issue| {
                var message: [256]u8 = undefined;
                const why = if (issue.line == 0)
                    std.fmt.bufPrint(&message, "keybindings.yaml: {s} {s} {s}", .{ issue.why, issue.action, issue.other }) catch return
                else
                    std.fmt.bufPrint(&message, "keybindings.yaml line {d}: {s} {s}", .{ issue.line, issue.why, issue.action }) catch return;
                sys.writeAll(2, why) catch {};
                sys.writeAll(2, "\n") catch {};
                self.say(why);
                self.notice_keys = true;
            },
        }
    }

    /// Reads the style file and, when it has been saved, made or removed since, draws with what it
    /// says now. A stand-in for a `StyleSaved` event, which the file system would have to send.
    fn readStyle(self: *Host) void {
        self.style_due = now() + style_every;
        self.readKeys();
        const path = sys.configFile("style") catch return;
        var buf: [style_most]u8 = undefined;
        const found: StyleFile = if (sys.readSmall(path.z(), &buf)) |text| .{ .text = text } else |err| switch (err) {
            error.NotThere => .none,
            error.Unreadable => .unreadable,
        };
        if (found.same(self.style_file)) return;

        var arena = std.heap.ArenaAllocator.init(alloc);
        defer arena.deinit();
        var skipped: std.ArrayList(style_zig.Skipped) = .empty;
        const palette: look.Palette = if (found == .text) style_zig.read(arena.allocator(), found.text, &skipped) catch return else .{};
        const kept: StyleFile = if (found == .text) .{ .text = alloc.dupe(u8, found.text) catch return } else found;
        if (self.style_file == .text) alloc.free(self.style_file.text);
        self.style_file = kept;
        self.palette = palette;
        if (self.client) |*cl| cl.looks = look.table(palette, cl.colors);
        self.dirty = true;

        if (self.notice_style) self.notice_len = 0;
        const file = shortened(arena.allocator(), sys.env("HOME") orelse "", path.slice());
        self.sayStyle(arena.allocator(), file, skipped.items) catch {};
    }

    /// Names what could not be read: every line in host.log, and on the row for the operator, who
    /// may have just saved it, unless something else is said there.
    fn sayStyle(self: *Host, arena: std.mem.Allocator, file: []const u8, skipped: []const style_zig.Skipped) error{OutOfMemory}!void {
        var log: std.ArrayList(u8) = .empty;
        if (self.style_file == .unreadable) try log.print(arena, "{s} can't be read\n", .{file});
        for (skipped) |one| try log.print(arena, "skipped line {d} of {s}: {s}\n", .{ one.line, file, one.why });
        if (log.items.len == 0) return;
        sys.writeAll(2, log.items) catch {};
        if (self.notice_len > 0) return;
        self.say(if (skipped.len > 1) try skippedLines(arena, file, skipped) else log.items[0 .. log.items.len - 1]);
        self.notice_style = true;
    }

    // ---- what is ready for the operator

    /// The agent a terminal holds, as the store names it, when the store has been heard from.
    fn agentOf(self: *const Host, term: *const Term) ?AgentFact {
        if (!term.isAgents()) return null;
        const facts = self.facts orelse return null;
        for (facts.value.agents) |agent| {
            if (agent.session) |session| {
                if (term.session_len > 0 and std.mem.eql(u8, session, term.session[0..term.session_len])) return agent;
            }
        }
        for (facts.value.agents) |agent| {
            if ((agent.session == null or term.session_len == 0) and term.meant.tag == .agent and std.mem.eql(u8, agent.handle, term.meant.text())) return agent;
        }
        return null;
    }

    /// What an agent's terminal is called: the agent's name. A shell's is its program's.
    fn nameOf(self: *const Host, term: *const Term) []const u8 {
        if (self.agentOf(term)) |agent| return agent.handle;
        if (term.meant.tag == .role) return term.meant.text(); // until the store has named it
        return term.name[0..term.name_len];
    }

    /// The one word for what a terminal's agent is doing.
    fn wordOf(self: *const Host, term: *const Term) Word {
        if (term.session_len == 0) return if (term.waiting) .waiting else .none;
        switch (term.status) {
            .working => return .working,
            .blocked => return .paused,
            .idle, .unknown => {},
        }
        if (self.agentOf(term)) |agent| {
            if (agent.asked > 0) return .asked;
        }
        if (!term.looked) return .ready;
        return if (term.status == .idle) .idle else .none;
    }

    /// The word of an agent that is ready for the operator, waiting at startup, paused or finished out of his
    /// sight, or null. One that asks is ready by its thread, which is counted for itself.
    fn readyWord(self: *const Host, term: *const Term) ?Word {
        if (term.leaving) return null;
        const doing = self.wordOf(term);
        if (doing == .waiting or doing == .paused or (doing == .ready and term.settled)) return doing;
        return null;
    }

    const Counts = struct { pinned: u32 = 0, rest: u32 = 0 };

    /// How many things are ready for the operator: those he pinned, and the rest.
    /// INVARIANT: BOX-12 AC4, AC6. A thread that asks, a pinned outcome not yet seen, an agent
    /// paused or ready; the same wherever he is.
    fn counts(self: *const Host) Counts {
        var n: Counts = .{};
        if (self.facts) |facts| {
            for (facts.value.threads) |thread| {
                if (!thread.ready) continue;
                if (thread.pinned_at != null) n.pinned += 1 else n.rest += 1;
            }
        }
        for (self.terms) |term| {
            if (self.readyWord(term) == null) continue;
            const agent = self.agentOf(term);
            if (agent != null and agent.?.pinned_at != null) n.pinned += 1 else n.rest += 1;
        }
        return n;
    }

    /// The things that are ready, in the order the row steps through them: pinned first, in
    /// the order pinned, then the rest, the one ready longest first. Copied into `arena`.
    fn things(self: *const Host, arena: std.mem.Allocator) []Thing {
        const threads: []const ThreadFact = if (self.facts) |facts| facts.value.threads else &.{};
        const found = arena.alloc(Thing, threads.len + self.terms.len) catch return &.{};
        var n: usize = 0;
        for (threads) |thread| {
            if (!thread.ready) continue;
            found[n] = .{
                .pinned = thread.pinned_at != null,
                .order = thread.pinned_at orelse thread.since,
                .whose = arena.dupe(u8, thread.agent) catch "",
                .number = std.fmt.parseInt(u64, thread.number, 10) catch 0,
                .said = std.fmt.allocPrint(arena, "{s} #{s} {s}", .{ thread.agent, thread.number, thread.state }) catch continue,
                .about = arena.dupe(u8, thread.title) catch "",
            };
            if (!std.mem.eql(u8, thread.state, "asked")) found[n].outcome = .{
                .agent = arena.dupe(u8, thread.agent) catch continue,
                .number = arena.dupe(u8, thread.number) catch continue,
                .state = arena.dupe(u8, thread.state) catch continue,
            };
            n += 1;
        }
        for (self.terms) |term| {
            const doing = self.readyWord(term) orelse continue;
            const at: ?f64 = if (self.agentOf(term)) |agent| agent.pinned_at else null;
            found[n] = .{
                .pinned = at != null,
                .order = at orelse @floatFromInt(term.since),
                .whose = arena.dupe(u8, self.nameOf(term)) catch "",
                .number = term.pty.id,
                .said = std.fmt.allocPrint(arena, "{s} {s}", .{ self.nameOf(term), @tagName(doing) }) catch continue,
                .about = arena.dupe(u8, term.screen.title[0..term.screen.title_len]) catch "",
                .terminal = term.pty.id,
            };
            n += 1;
        }
        std.mem.sort(Thing, found[0..n], {}, Thing.before);
        return found[0..n];
    }

    /// alt+n: the next thing that is ready takes the right of the row; after the last, the
    /// row folds back to the count.
    fn showNext(self: *Host) void {
        self.dirty = true;
        if (self.on_show) |*shown| {
            self.sawOutcome(shown.things[shown.at]);
            shown.at += 1;
            if (shown.at >= shown.things.len) self.endShow();
            return;
        }
        var arena = std.heap.ArenaAllocator.init(alloc);
        const found = self.things(arena.allocator());
        if (found.len == 0) return arena.deinit();
        self.on_show = .{ .arena = arena, .things = found };
    }

    /// Any other key: the row goes back to the count.
    fn fold(self: *Host) void {
        const shown = self.on_show orelse return;
        self.sawOutcome(shown.things[shown.at]);
        self.endShow();
    }

    fn endShow(self: *Host) void {
        if (self.on_show) |*shown| shown.arena.deinit();
        self.on_show = null;
        self.ask_due = 0;
        self.dirty = true;
    }

    /// alt+right: to the thing on show. An agent's terminal comes into view; a thread's card
    /// opens, and from a list it is as if he went into that thread's row.
    fn go(self: *Host) void {
        const shown = self.on_show orelse return;
        const thing = shown.things[shown.at];
        const id = thing.terminal;
        // Folding the row frees what the thing is made of.
        var ref_buf: [64]u8 = undefined;
        const ref = std.fmt.bufPrint(&ref_buf, "{s}#{d}", .{ thing.whose, thing.number }) catch "";
        self.fold();
        if (id == 0) {
            const hash = std.mem.indexOfScalar(u8, ref, '#') orelse return;
            const from = self.listed orelse if (self.card) |card| card.from else null;
            if (from) |kind| {
                const state = &self.list_state[@backingInt(kind)];
                state.cursor = list_zig.Id.of(.thread, ref, 0);
                state.fresh = false;
                state.moved = true;
                var arena = std.heap.ArenaAllocator.init(alloc);
                defer arena.deinit();
                list_zig.wentIn(arena.allocator(), self.listModel(arena.allocator(), kind), state);
            }
            self.openCard(ref[0..hash], ref[hash + 1 ..], from);
            return;
        }
        for (self.terms, 0..) |term, i| {
            if (term.pty.id == id) return self.view(i);
        }
    }

    /// The outcome of a pinned thread was on show when the operator stepped on or folded the
    /// row: he has seen it, so its pin ends, and one line says so.
    fn sawOutcome(self: *Host, thing: Thing) void {
        const outcome = thing.outcome orelse return;
        self.sawIt(outcome.agent, outcome.number, outcome.state);
    }

    fn sawIt(self: *Host, agent: []const u8, number: []const u8, state: []const u8) void {
        self.change(.seen, agent, number);
        var buf: [120]u8 = undefined;
        self.say(std.fmt.bufPrint(&buf, "{s} #{s} is {s}. You have seen it, so its pin has ended.", .{ agent, number, state }) catch return);
        self.notice_footed = true;
    }

    /// alt+k: pins the agent whose terminal is in view, or ends its pin. A shell has none.
    /// In a list, with alt or without, it is the row under the cursor that is pinned, and on a
    /// card its thread.
    fn pin(self: *Host) void {
        // The store has not yet said how the last change came out: a second key would be a guess.
        if (self.running(.change).* != null or self.changes_len > 0 or self.unheard) return;
        if (self.listed) |kind| {
            var arena = std.heap.ArenaAllocator.init(alloc);
            defer arena.deinit();
            const state = &self.list_state[@backingInt(kind)];
            const row = list_zig.current(arena.allocator(), self.listModel(arena.allocator(), kind), state) orelse return;
            if (!row.can_pin) return;
            list_zig.acted(state); // the cursor goes with what he pinned
            return self.pinRow(row);
        }
        if (self.card) |*card| {
            var arena = std.heap.ArenaAllocator.init(alloc);
            defer arena.deinit();
            const model = self.cardModel(arena.allocator());
            return self.pinRow(.{ .id = card.id, .who = "", .can_pin = model.can_pin, .pinned = model.pinned });
        }
        const agent = self.agentOf(self.terms[self.active]) orelse return;
        self.change(if (agent.pinned_at != null) .unpin else .pin, agent.handle, "");
    }

    /// Queues a change for `boxstep` to make. The store is the core's: the host only asks.
    fn change(self: *Host, verb: @FieldType(Change, "verb"), agent: []const u8, number: []const u8) void {
        if (self.changes_len == self.changes.len) return;
        var made: Change = .{ .verb = verb };
        if (agent.len > made.agent.len or number.len > made.number.len) return;
        @memcpy(made.agent[0..agent.len], agent);
        @memcpy(made.number[0..number.len], number);
        self.changes[self.changes_len] = made;
        self.changes_len += 1;
    }

    // ---- running boxstep

    /// Starts `boxstep` with these words, with what it prints going into a pipe the loop watches.
    fn start(self: *Host, argv: [*:null]const ?[*:0]const u8) ?Job {
        return self.begin(.{ .boxstep = argv });
    }

    const Work = union(enum) { boxstep: [*:null]const ?[*:0]const u8, folders: [*:0]const u8 };

    fn begin(self: *Host, work: Work) ?Job {
        var ends: [2]c_int = undefined;
        if (c.pipe(&ends) != 0) return null;
        sys.closeOnExec(ends[0]);
        sys.closeOnExec(ends[1]);
        const pid = c.fork();
        if (pid == 0) {
            _ = c.dup2(ends[1], 1);
            _ = c.dup2(ends[1], 2); // a failure's last line is the reason the operator gets
            switch (work) {
                .boxstep => |argv| _ = sys.execvp("boxstep", argv),
                .folders => |path| c._exit(if (sys.printFolders(path)) |_| 0 else |_| 1),
            }
            c._exit(127);
        }
        _ = c.close(ends[1]);
        if (pid < 0) {
            _ = c.close(ends[0]);
            return null;
        }
        return .{ .pid = pid, .fd = ends[0], .started = now(), .gen = self.gen };
    }

    /// The slot for runs of one kind.
    fn running(self: *Host, kind: Job.Kind) *?Job {
        return &self.jobs[@backingInt(kind)];
    }

    /// Takes a run that has ended out of its slot. What it said is the caller's to free.
    fn take(self: *Host, kind: Job.Kind) Job {
        const job = self.running(kind).*.?;
        self.running(kind).* = null;
        return job;
    }

    fn endJob(self: *Host, kind: Job.Kind, how: Ended) void {
        switch (kind) {
            .overview => self.endAsk(how),
            .change => self.endChange(how),
            .card => self.endCard(how),
            .line => self.endLine(how),
            .launch => self.endLaunch(how),
            .roles => self.endRoles(how),
            .folders => self.endFolders(how),
        }
    }

    /// A run printed something, or has printed all it will.
    fn hear(job: *Job) void {
        var buf: [4096]u8 = undefined;
        if (sys.readSome(job.fd, &buf)) |got| {
            if (got.len > 0) {
                if (job.said.len + got.len > said_most) job.over = true else job.said.add(got);
                return;
            }
        }
        _ = c.close(job.fd);
        job.fd = -1;
    }

    const Ended = struct { ok: bool, how: []const u8 };

    /// Takes out of the environment what a surface this host was started in put there for its own
    /// panes: a program here is in none of them. `boxstep inherited` names them. This waits, for
    /// two seconds at most, and is for a host that is starting. Failing changes nothing.
    fn leaveOuter(self: *Host) void {
        const argv = [_:null]?[*:0]const u8{ "boxstep", "inherited", "--json" };
        var job = self.start(&argv) orelse return;
        const until = now() + 2000;
        while (job.fd >= 0 and now() < until) {
            var fds = [_]c.pollfd{.{ .fd = job.fd, .events = c.POLL.IN, .revents = 0 }};
            if (sys.wait(&fds, @intCast(@max(until - now(), 0))) > 0) hear(&job);
        }
        var how = ended(job.pid);
        while (how == null and job.fd < 0 and now() < until) : (how = ended(job.pid)) {
            const nap: c.timespec = .{ .sec = 0, .nsec = std.time.ns_per_ms };
            _ = c.nanosleep(&nap, null);
        }
        const end = how orelse {
            sys.writeAll(2, "boxstep inherited --json did not finish, and was killed\n") catch {};
            return self.abandon(&job);
        };
        defer job.said.deinit();
        if (job.fd >= 0) _ = c.close(job.fd);
        const Names = struct { names: []const []const u8 };
        const parsed = if (end.ok) std.json.parseFromSlice(Names, alloc, job.said.slice(), .{ .ignore_unknown_fields = true, .allocate = .alloc_always }) catch null else null;
        const found = parsed orelse {
            var buf: [200]u8 = undefined;
            const last = lastLine(job.said.slice());
            sys.writeAll(2, std.fmt.bufPrint(&buf, "boxstep inherited --json {s}: {s}\n", .{ end.how, last[0..@min(last.len, 120)] }) catch "boxstep inherited failed\n") catch {};
            return;
        };
        defer found.deinit();
        for (found.value.names) |name| {
            const named = sys.Path.from("{s}", .{name}) catch continue;
            _ = sys.unsetenv(named.z());
        }
    }

    /// How a run ended, or null while it is still going. Never waits.
    fn ended(pid: c.pid_t) ?Ended {
        var status: c_int = 0;
        const got = c.waitpid(pid, &status, c.W.NOHANG);
        if (got == 0) return null;
        if (got < 0) return if (c.errno(-1) == .INTR) null else .{ .ok = false, .how = "could not be waited for" };
        const bits: u32 = @bitCast(status);
        if (bits == 0) return .{ .ok = true, .how = "exited 0" };
        if (bits & 0x7f != 0) return .{ .ok = false, .how = "was ended by a signal" };
        return .{ .ok = false, .how = switch ((bits >> 8) & 0xff) {
            127 => "could not be run (exit 127)",
            1 => "exited 1",
            2 => "exited 2",
            3 => "exited 3",
            else => "exited with an error",
        } };
    }

    /// Ends a run that is still going. It is waited for on later rounds, never here.
    fn abandon(self: *Host, job: *Job) void {
        _ = c.kill(job.pid, .KILL);
        if (job.fd >= 0) _ = c.close(job.fd);
        job.said.deinit();
        if (self.orphans_len < self.orphans.len) {
            self.orphans[self.orphans_len] = job.pid;
            self.orphans_len += 1;
        }
    }

    fn lastLine(text: []const u8) []const u8 {
        const trimmed = std.mem.trim(u8, text, " \n");
        return if (std.mem.lastIndexOfScalar(u8, trimmed, '\n')) |at| trimmed[at + 1 ..] else trimmed;
    }

    /// `boxstep overview --json` has ended: takes what it said, or, when that can't be read, shows
    /// `?` and writes why to host.log, once for each new reason.
    fn endAsk(self: *Host, how: Ended) void {
        var job = self.take(.overview);
        defer job.said.deinit();
        self.ask_due = now() + ask_every;
        // Asked before a change was made, or while the operator steps through what it would
        // replace: its answer is not used.
        if (job.gen != self.gen) self.ask_due = 0;
        if (job.gen != self.gen or self.on_show != null) return;

        var why_buf: [200]u8 = undefined;
        var why: []const u8 = "";
        if (how.ok and !job.over and !job.said.failed) {
            if (std.json.parseFromSlice(Facts, alloc, job.said.slice(), .{ .ignore_unknown_fields = true, .allocate = .alloc_always })) |parsed| {
                if (parsed.value.version == facts_version) {
                    self.takeFacts(parsed, job.said.slice());
                    self.settleSent(job.started);
                    self.followCard();
                    return;
                }
                why = std.fmt.bufPrint(&why_buf, "boxstep overview --json gave version {d}, and this host reads version {d}", .{ parsed.value.version, facts_version }) catch "";
                parsed.deinit();
            } else |_| {}
        }
        if (why.len == 0) {
            const last = lastLine(job.said.slice());
            why = std.fmt.bufPrint(&why_buf, "boxstep overview --json {s}: {s}", .{ how.how, if (job.over) "it printed too much to read" else if (last.len > 0) last[0..@min(last.len, 120)] else "it printed nothing" }) catch "boxstep overview --json failed";
        }
        if (!self.facts_failed or !std.mem.eql(u8, why, self.ask_why[0..self.ask_why_len])) {
            sys.writeAll(2, why) catch {};
            sys.writeAll(2, "\n") catch {};
            self.ask_why_len = @min(why.len, self.ask_why.len);
            @memcpy(self.ask_why[0..self.ask_why_len], why[0..self.ask_why_len]);
        }
        if (!self.facts_failed) self.dirty = true;
        self.facts_failed = true;
    }

    fn takeFacts(self: *Host, parsed: std.json.Parsed(Facts), text: []const u8) void {
        if (self.facts) |old| old.deinit();
        self.facts = parsed;
        self.facts_failed = false;
        self.unheard = false;
        alloc.free(self.facts_text);
        self.facts_text = alloc.dupe(u8, text) catch &.{};
        for (self.terms) |term| term.settled = true;
        self.dirty = true;
    }

    /// Reads the card again when the store says something else of its thread than it did when the
    /// card was read. It stands in for a `ThreadChanged` event. A thread the overview no longer
    /// lists keeps the card he opened.
    fn followCard(self: *Host) void {
        const card = &(self.card orelse return);
        if (card.id.tag == .exchange) {
            for (self.facts.?.value.consultations) |item| {
                if (!std.mem.eql(u8, item.key, card.id.text())) continue;
                card.due = card.failed or card.exchange == null or card.exchange.?.value.count != item.count or !std.mem.eql(u8, card.exchange.?.value.delivery, item.delivery);
                return;
            }
            self.leaveCard();
            return;
        }
        const facts = card.facts orelse {
            card.due = card.due or card.failed;
            return;
        };
        const row = self.threadOf(card.id.text()) orelse return;
        if (!row.same(facts.value.thread)) card.due = true;
    }

    /// A change has been made, or refused: the row says so in words that fit it, the reason
    /// goes to host.log, and what is ready is asked again at once.
    fn endChange(self: *Host, how: Ended) void {
        var job = self.take(.change);
        defer job.said.deinit();
        self.ask_due = 0;
        if (how.ok) return;
        const last = lastLine(job.said.slice());
        var buf: [240]u8 = undefined;
        const why = std.fmt.bufPrint(&buf, "boxstep {s} {s}: {s}\n", .{ job.what, how.how, if (last.len > 0) last[0..@min(last.len, 160)] else "it printed nothing" }) catch "a change boxstep was asked for failed\n";
        sys.writeAll(2, why) catch {};
        self.say("boxstep refused that change: host.log says why");
    }

    /// Makes the next change, asks `boxstep overview` when it is time to while a window is
    /// attached, and ends a query that has gone on too long.
    fn tick(self: *Host) void {
        var i: usize = 0;
        while (i < self.orphans_len) {
            if (ended(self.orphans[i]) == null) {
                i += 1;
                continue;
            }
            self.orphans_len -= 1;
            self.orphans[i] = self.orphans[self.orphans_len];
        }
        for (self.terms) |term| {
            if (term.startupDeadline()) |deadline| {
                if (now() >= deadline) {
                    term.waiting = true;
                    term.since = wall();
                    self.dirty = true;
                }
            }
            if (term.kill_at == 0 or now() < term.kill_at) continue;
            if (term.again) |again| if (again.group > 0) {
                _ = c.kill(-again.group, .KILL);
            };
            _ = c.kill(-term.pty.pid, .KILL);
            term.kill_at = 0;
        }
        var at = self.terms.len;
        while (at > 0 and self.done == null) {
            at -= 1;
            const again = &(self.terms[at].again orelse continue);
            if (!again.over or (again.group > 0 and c.kill(-again.group, @fromBackingInt(0)) == 0)) continue;
            if (again.off) self.close(at) else self.renew(at);
        }
        if (self.starting) |one| if (one.term != null and now() >= one.show_at) {
            self.starting = null;
            // He is shown it while he is still where he started it from.
            const still = if (one.agent.tag == .agent) self.listed == .agent and self.viewed.same(one.agent) else self.listed == .places and self.new.what.same(one.agent);
            if (still) self.view(std.mem.indexOfScalar(*Term, self.terms, one.term.?).?);
        };
        for (Job.kinds) |kind| {
            const job = &(self.running(kind).* orelse continue);
            if (job.fd < 0) {
                if (ended(job.pid)) |how| self.endJob(kind, how);
                continue;
            }
            if (now() - job.started <= kind.limit() orelse continue) continue;
            // Its fd is closed here; `abandon` must not free what `endJob` still reads.
            _ = c.kill(job.pid, .KILL);
            _ = c.close(job.fd);
            job.fd = -1;
            if (self.orphans_len < self.orphans.len) {
                self.orphans[self.orphans_len] = job.pid;
                self.orphans_len += 1;
            }
            self.endJob(kind, .{ .ok = false, .how = "did not finish, and was killed" });
        }
        if (self.roles_due and self.running(.roles).* == null) {
            self.roles_due = false;
            const argv = [_:null]?[*:0]const u8{ "boxstep", "roles", "--bound", "--json" };
            const slot = self.running(.roles);
            slot.* = self.start(&argv);
            if (slot.* == null) self.roles_failed = true;
        }
        if (self.running(.change).* == null and self.changes_len > 0) {
            const next = self.changes[0];
            std.mem.copyForwards(Change, self.changes[0 .. self.changes_len - 1], self.changes[1..self.changes_len]);
            self.changes_len -= 1;
            const number: ?[*:0]const u8 = if (next.number[0] != 0) &next.number else null;
            const argv = [_:null]?[*:0]const u8{ "boxstep", @tagName(next.verb), &next.agent, number };
            // INVARIANT: an answer asked for before this change must not undo what the row shows after it.
            self.gen += 1;
            self.unheard = true;
            const slot = self.running(.change);
            slot.* = self.start(&argv);
            if (slot.*) |*job| job.what = @tagName(next.verb) else self.say("the host could not run boxstep");
        } else if (self.running(.overview).* == null and self.running(.change).* == null and self.client != null and self.on_show == null and now() >= self.ask_due) {
            self.ask_due = now() + ask_every;
            const argv = [_:null]?[*:0]const u8{ "boxstep", "overview", "--json" };
            self.running(.overview).* = self.start(&argv);
        }
        self.readCard();
        if (self.client != null and now() >= self.style_due) self.readStyle();
    }

    /// Asks what the card says, when it is to be read. INVARIANT: not while a change is being made:
    /// the answer would show a pin that is ending, and it would be ended twice.
    fn readCard(self: *Host) void {
        const card = &(self.card orelse return);
        if (!card.due or self.client == null or self.running(.card).* != null) return;
        if (self.running(.change).* != null or self.changes_len > 0) return;
        card.due = false;
        const argv = [_:null]?[*:0]const u8{ "boxstep", "card", &card.agent, &card.number, "--json" };
        const exchange = [_:null]?[*:0]const u8{ "boxstep", "exchange", &card.agent, "--json" };
        self.running(.card).* = if (card.id.tag == .exchange) self.start(&exchange) else self.start(&argv);
        if (self.running(.card).* == null) card.failed = true;
    }

    /// How long the loop may wait before `tick` has something to do, in ms; -1 for ever.
    fn untilTick(self: *Host) c_int {
        const never = std.math.maxInt(i64);
        var at: i64 = never;
        const soon = now() + 3; // a run that has printed all it will exits a moment later
        for (Job.kinds) |kind| {
            const job = self.running(kind).* orelse continue;
            if (job.fd < 0) at = @min(at, soon) else if (kind.limit()) |limit| at = @min(at, job.started + limit);
        }
        if (self.running(.change).* == null) {
            if (self.changes_len > 0) {
                at = now();
            } else if (self.running(.overview).* == null and self.client != null and self.on_show == null) at = @min(at, self.ask_due);
        }
        if (self.client != null) at = @min(at, self.style_due);
        if (self.orphans_len > 0 or self.becoming != null) at = @min(at, now() + 200);
        for (self.terms) |term| {
            if (term.startupDeadline()) |deadline| at = @min(at, deadline);
            if (term.kill_at > 0) at = @min(at, term.kill_at);
        }
        for (self.terms) |term| if (term.again) |again| {
            if (again.over) at = @min(at, now() + 20);
        };
        if (self.starting) |one| if (one.term != null) {
            at = @min(at, one.show_at);
        };
        if (at == never) return -1;
        return @intCast(std.math.clamp(at - now(), 0, 60_000));
    }

    // ---- looking back

    /// alt+up: starts looking back through the terminal in view, a page up; again, another
    /// page. A program on the alternate screen (an editor, a pager) has no scrollback to look
    /// through and does its own scrolling, and a list has none either.
    fn lookBack(self: *Host) void {
        const term = self.terms[self.active];
        if (self.covered() or term.screen.alt) return;
        if (self.scroll == null) self.scroll = term.screen.history.count; // the top of the live screen
        self.scrollBy(-@as(isize, @intCast(self.pageRows())));
    }

    fn pageRows(self: *const Host) usize {
        return @max(self.termRows() / 2, 1);
    }

    /// Moves the view by lines while looking back; the oldest line stops it.
    /// INVARIANT: BOX-17 AC54. Reaching the newest line leaves: the screen is never the live one
    /// while its keys are not the program's.
    fn scrollBy(self: *Host, by: isize) void {
        const count: isize = @intCast(self.terms[self.active].screen.history.count);
        const top: isize = @intCast(@min(self.scroll orelse return, self.terms[self.active].screen.history.count));
        const to = std.math.clamp(top + by, 0, count);
        self.scroll = if (to >= count) null else @intCast(to);
        self.dirty = true;
    }

    // ---- calls

    /// A call from a program that is not a client. `payload` is the call's words with a zero
    /// byte between them. Writes the answer, as JSON, to `out`, or returns why it was refused.
    ///
    ///   list                              every workspace and its terminals
    ///   workspace NAME FOLDER [-- CMD..]  goes to the workspace of that name, making it, with a
    ///                                     terminal in FOLDER running CMD or the shell, when
    ///                                     there is none
    ///   open NAME [-- CMD..]              a new terminal in that workspace
    ///   view ID                           brings a terminal into view
    ///   agent ID [SESSION]                notes the agent session a terminal holds, or that it
    ///                                     holds none
    fn call(self: *Host, payload: []const u8, out: *render.Out) ?[]const u8 {
        var words: [64][]const u8 = undefined;
        var count: usize = 0;
        var split = std.mem.splitScalar(u8, payload, 0);
        while (split.next()) |word| {
            if (count == words.len) return "too many words in the call";
            words[count] = word;
            count += 1;
        }
        const verb = words[0];
        const args = words[1..count];
        // What follows `--` is a program to run and its arguments.
        var run: []const []const u8 = &.{};
        var plain = args;
        for (args, 0..) |word, i| {
            if (std.mem.eql(u8, word, "--")) {
                plain = args[0..i];
                run = args[i + 1 ..];
                break;
            }
        }

        if (std.mem.eql(u8, verb, "list") and args.len == 0) {
            self.list(out);
            return null;
        }
        // `hidden` after the names opens something without bringing it into view, for a caller
        // that wants to show it only once it knows the thing started.
        const hidden = plain.len > 1 and std.mem.eql(u8, plain[plain.len - 1], "hidden");
        if (hidden) plain = plain[0 .. plain.len - 1];

        if (std.mem.eql(u8, verb, "workspace") and plain.len == 2) {
            if (!validName(plain[0])) return "a workspace's name is letters, digits, - _ and . and at most 64 of them";
            var made = false;
            var term: *Term = undefined;
            if (self.workspaceNamed(plain[0])) |ws| {
                if (!hidden) self.viewWorkspace(ws);
                term = ws.last orelse self.firstOf(ws);
            } else {
                const folder = sys.Path.from("{s}", .{plain[1]}) catch return "the folder's path is too long";
                if (plain[1].len == 0 or plain[1][0] != '/' or c.access(folder.z(), 0) != 0) return "the folder must be a full path to one that exists";
                const ws = self.addWorkspace(plain[0], plain[1]) orelse return "the host is out of memory";
                term = self.openRunning(ws, run, !hidden, .{}) orelse {
                    self.workspaces = self.workspaces[0 .. self.workspaces.len - 1];
                    alloc.destroy(ws);
                    return "the host could not start a terminal";
                };
                made = true;
            }
            out.add("{\"workspace\": ");
            jsonString(out, term.workspace.name.slice());
            out.fmt(", \"terminal\": {d}, \"created\": {s}}}", .{ term.pty.id, if (made) "true" else "false" });
            return null;
        }
        if (std.mem.eql(u8, verb, "open") and plain.len == 1) {
            const ws = self.workspaceNamed(plain[0]) orelse return "there is no workspace of that name";
            const term = self.openRunning(ws, run, !hidden, .{}) orelse return "the host could not start a terminal";
            out.fmt("{{\"terminal\": {d}}}", .{term.pty.id});
            return null;
        }
        if ((std.mem.eql(u8, verb, "close") and args.len == 1) or (std.mem.eql(u8, verb, "send") and args.len == 2) or
            (std.mem.eql(u8, verb, "read") and (args.len == 1 or args.len == 2)))
        {
            const id = std.fmt.parseInt(u64, args[0], 10) catch return "a terminal's id is a number";
            const term = for (self.terms) |t| {
                if (t.pty.id == id) break t;
            } else return "there is no terminal with that id";
            switch (verb[0]) {
                'c' => {
                    // What closing a window does: a hang-up to everything in the terminal. The
                    // terminal goes when its program has gone, by the usual way (`onTerminal`).
                    // A stopped program must be woken to hear it.
                    if (term.again) |*again| again.off = true;
                    _ = c.kill(-term.pty.pid, .HUP);
                    _ = c.kill(-term.pty.pid, .CONT);
                    out.add("{}");
                },
                's' => {
                    // As if typed there: the bytes, and nothing added. The caller sends the
                    // enter that submits a line as a call of its own.
                    term.give(args[1]);
                    out.add("{}");
                },
                else => {
                    const lines = if (args.len == 2) std.fmt.parseInt(usize, args[1], 10) catch return "how many lines is a number" else 200;
                    readBack(term, lines, out);
                },
            }
            return null;
        }
        if ((std.mem.eql(u8, verb, "view") and args.len == 1) or (std.mem.eql(u8, verb, "agent") and (args.len == 1 or args.len == 2))) {
            const id = std.fmt.parseInt(u64, args[0], 10) catch return "a terminal's id is a number";
            for (self.terms, 0..) |term, i| {
                if (term.pty.id != id) continue;
                if (verb[0] == 'v') {
                    self.view(i);
                } else {
                    const session = if (args.len == 2) args[1] else "";
                    if (session.len > term.session.len) return "the session's id is too long";
                    if (!std.mem.eql(u8, session, term.session[0..term.session_len])) {
                        term.status = .unknown; // another session's status says nothing of this one
                        term.guessed = false;
                    }
                    @memcpy(term.session[0..session.len], session);
                    term.session_len = session.len;
                    if (session.len > 0) {
                        term.held = true;
                        term.waiting = false;
                    }
                    self.dirty = true;
                }
                out.add("{}");
                return null;
            }
            return "there is no terminal with that id";
        }
        if (std.mem.eql(u8, verb, "status") and args.len == 3) {
            const id = std.fmt.parseInt(u64, args[0], 10) catch return "a terminal's id is a number";
            const status = Status.named(args[2]) orelse return "a status is working, blocked, idle or unknown";
            for (self.terms) |term| {
                if (term.pty.id != id) continue;
                // A hook can run in a process that only inherited this terminal's id, so the
                // session it speaks for must be the one the terminal holds.
                if (!std.mem.eql(u8, args[1], term.session[0..term.session_len])) return "that terminal does not hold that session";
                if (status != term.status) {
                    term.since = wall();
                    // INVARIANT: BOX-12 AC22. A turn that ends out of the operator's sight leaves
                    // the agent `ready` until its terminal is next in view.
                    if (status == .idle and (term.status == .working or term.status == .blocked))
                        term.looked = self.client != null and self.terms[self.active] == term and !self.covered();
                    // A turn that ends may have left a thread behind: what the store said
                    // before is not used, and it is asked again now.
                    if (status == .idle) term.settled = false;
                    self.gen += 1;
                    self.ask_due = 0;
                }
                term.status = status;
                term.guessed = false;
                self.dirty = true;
                out.add("{}");
                return null;
            }
            return "there is no terminal with that id";
        }
        if (std.mem.eql(u8, verb, "upgrade") and args.len == 1) {
            if (self.becoming != null) return "an upgrade is already under way";
            const to = sys.Path.from("{s}", .{args[0]}) catch return "the program's path is too long";
            if (args[0].len == 0 or args[0][0] != '/' or c.access(to.z(), c.X_OK) != 0) return "that is not a program this host can run";
            self.becoming = to;
            return null;
        }
        return "the host does not know that call";
    }

    // ---- handing over to a new host, and taking over from an old one

    /// An agent he restarted has not started again yet, or its new session has not been heard of.
    /// INVARIANT: BOX-22 AC16. That session's first hook asks this host which terminals it has, by
    /// which the store knows that the old session is over. One that asks nobody is another agent's.
    fn renewing(self: *const Host) bool {
        if (self.starting) |one| if (one.again > 0) return true;
        for (self.terms) |term| {
            if (term.again != null or (term.renewed and !term.held and now() - term.opened < close_wait)) return true;
        }
        return false;
    }

    fn resumePath(self: *const Host) error{TooLong}!sys.Path {
        return sys.Path.from("{s}/host.resume", .{self.state.slice()});
    }

    /// Becomes the program at `to`, which carries on with every terminal, the client and the
    /// socket. Returns only when that could not be done, with the reason; the host then goes
    /// on as it was.
    ///
    /// The steps: write down what this host knows (handover.zig); have the new program read
    /// it in a process of its own, to be sure it can, before anything is staked on it; let
    /// the descriptors it needs outlive this program; `exec`.
    fn handOver(self: *Host, listener: c_int, to: *const sys.Path) []const u8 {
        const file = self.resumePath() catch return "the state folder's path is too long";
        // A run of `boxstep` is this process's child, and the new host would not know to wait
        // for it. A query is ended, and the new host asks again; a change has finished by now
        // (`serve` holds an upgrade back until it has).
        for (&self.jobs) |*slot| {
            if (slot.*) |*job| self.abandon(job);
            slot.* = null;
        }
        for (self.orphans[0..self.orphans_len]) |pid| {
            var status: c_int = 0;
            while (c.waitpid(pid, &status, 0) < 0 and c.errno(-1) == .INTR) {}
        }
        self.orphans_len = 0;
        var out: render.Out = .{ .alloc = alloc };
        defer out.deinit();
        handover.put(&out, handover.format);
        handover.putNumber(&out, listener);
        handover.putNumber(&out, if (self.client) |cl| cl.fd else -1);
        // What the client has sent of a message that is not whole yet.
        handover.put(&out, if (self.client) |*cl| cl.decoder.buf[cl.decoder.start..cl.decoder.end] else "");
        handover.putNumber(&out, self.rows);
        handover.putNumber(&out, self.cols);
        handover.putNumber(&out, self.becoming_for);
        handover.putNumber(&out, if (self.terms.len > 0) @intCast(self.terms[self.active].pty.id) else 0);
        handover.putNumber(&out, @intCast(self.workspaces.len));
        for (self.workspaces) |ws| {
            handover.put(&out, ws.name.slice());
            handover.put(&out, ws.folder.slice());
            handover.putNumber(&out, if (ws.last) |term| @intCast(term.pty.id) else 0);
        }
        handover.putNumber(&out, @intCast(self.terms.len));
        for (self.terms) |term| {
            handover.putNumber(&out, @intCast(term.pty.id));
            handover.putNumber(&out, term.pty.pid);
            handover.putNumber(&out, term.pty.master);
            handover.putNumber(&out, @intCast(std.mem.indexOfScalar(*Workspace, self.workspaces, term.workspace).?));
            handover.put(&out, term.name[0..term.name_len]);
            handover.put(&out, term.session[0..term.session_len]);
            handover.put(&out, @tagName(term.status));
            handover.putNumber(&out, @intFromBool(term.guessed));
            handover.putNumber(&out, term.screen.rows);
            handover.putNumber(&out, term.screen.cols);
            var drawn: render.Out = .{ .alloc = alloc };
            defer drawn.deinit();
            carry.write(&drawn, &term.screen);
            if (drawn.failed) out.failed = true;
            handover.put(&out, drawn.slice());
        }
        // Added after the terminals, so a host of the version before can still be taken over
        // from. Three numbers a host up to 0.5.0 filled: a count it once carried, the terminal
        // its list ran in and the terminal that opened over. A list is drawn now, so all are empty.
        handover.putNumber(&out, -1);
        handover.putNumber(&out, 0);
        handover.putNumber(&out, 0);
        // From here on the file is pairs of a name and a value, so that a later version adds
        // names and no positions: `term.<id>.<what>`.
        handover.putNumber(&out, @intCast(self.terms.len * 8 + 9));
        // What the store last said, so the row does not go to `?` and back.
        handover.put(&out, "overview");
        handover.put(&out, if (self.facts_failed) "" else self.facts_text);
        // The list that is drawn, or the card with the list he came to it from, and where back
        // goes. Where the cursor was in a list is not carried, nor what was typed on a card.
        handover.put(&out, "list");
        handover.put(&out, if (self.listed) |kind| carried(kind) else "");
        handover.put(&out, "viewed");
        handover.put(&out, self.viewed.key[0..self.viewed.len]);
        handover.put(&out, "viewed_term");
        handover.putNumber(&out, @intCast(self.viewed.also));
        // A host up to 0.7.0 ran a card in a terminal and put its id here. A card is drawn now.
        handover.put(&out, "card");
        handover.putNumber(&out, 0);
        handover.put(&out, "card_thread");
        handover.put(&out, if (self.card) |*card| card.id.text() else "");
        handover.put(&out, "card_from");
        handover.put(&out, if (self.card != null and self.card.?.from != null) carried(self.card.?.from.?) else "");
        handover.put(&out, "colors");
        handover.putNumber(&out, if (self.client) |*cl| @backingInt(cl.colors) else -1);
        handover.put(&out, "on");
        handover.putNumber(&out, if (self.on) |term| @intCast(term.pty.id) else 0);
        for (self.terms) |term| {
            var key: [48]u8 = undefined;
            handover.put(&out, std.fmt.bufPrint(&key, "term.{d}.since", .{term.pty.id}) catch unreachable);
            handover.putNumber(&out, term.since);
            handover.put(&out, std.fmt.bufPrint(&key, "term.{d}.opened", .{term.pty.id}) catch unreachable);
            handover.putNumber(&out, term.opened);
            handover.put(&out, std.fmt.bufPrint(&key, "term.{d}.held", .{term.pty.id}) catch unreachable);
            handover.putNumber(&out, @intFromBool(term.held));
            handover.put(&out, std.fmt.bufPrint(&key, "term.{d}.waiting", .{term.pty.id}) catch unreachable);
            handover.putNumber(&out, @intFromBool(term.waiting));
            handover.put(&out, std.fmt.bufPrint(&key, "term.{d}.looked", .{term.pty.id}) catch unreachable);
            handover.putNumber(&out, @intFromBool(term.looked));
            handover.put(&out, std.fmt.bufPrint(&key, "term.{d}.visited", .{term.pty.id}) catch unreachable);
            handover.putNumber(&out, @intCast(term.visited));
            handover.put(&out, std.fmt.bufPrint(&key, "term.{d}.meant", .{term.pty.id}) catch unreachable);
            handover.put(&out, if (term.meant.tag == .agent) term.meant.text() else "");
            handover.put(&out, std.fmt.bufPrint(&key, "term.{d}.role", .{term.pty.id}) catch unreachable);
            handover.put(&out, if (term.meant.tag == .role) term.meant.text() else "");
        }
        if (out.failed) return "the host is out of memory";
        if (!sys.writeFile(&file, out.slice())) return "the host could not write its state down";

        // The trial: the new program reads the file and says whether it could.
        const trial = [_:null]?[*:0]const u8{ to.z(), "serve", "check", file.z() };
        const pid = c.fork();
        if (pid == 0) {
            _ = sys.execvp(to.z(), &trial);
            c._exit(127);
        }
        var status: c_int = 1;
        if (pid < 0) return self.notHanded(&file, "the host could not start the new program");
        while (c.waitpid(pid, &status, 0) < 0 and c.errno(-1) == .INTR) {}
        if (status != 0) return self.notHanded(&file, "the new program could not read what this host wrote: nothing was changed");

        for (self.callers) |caller| _ = c.close(caller.fd); // it would not know them
        sys.keepOnExec(listener);
        if (self.client) |cl| sys.keepOnExec(cl.fd);
        if (self.becoming_for >= 0) sys.keepOnExec(self.becoming_for);
        for (self.terms) |term| sys.keepOnExec(term.pty.master);
        const real = [_:null]?[*:0]const u8{ to.z(), "serve", "resume" };
        _ = sys.execvp(to.z(), &real);

        // Still here: it did not start. Nothing has been lost; put things back.
        sys.closeOnExec(listener);
        if (self.client) |cl| sys.closeOnExec(cl.fd);
        if (self.becoming_for >= 0) sys.closeOnExec(self.becoming_for);
        for (self.terms) |term| sys.closeOnExec(term.pty.master);
        while (self.callers.len > 0) self.forget(0);
        return self.notHanded(&file, "the new program could not be run");
    }

    fn notHanded(_: *Host, file: *const sys.Path, why: []const u8) []const u8 {
        _ = c.unlink(file.z());
        return why;
    }

    /// Fills this host, which must be empty, from what the host before it wrote. Returns the
    /// listening socket. The descriptors named in the file are open in this process already.
    fn takeOver(self: *Host, bytes: []const u8) error{BadResume}!c_int {
        var r: handover.Reader = .{ .bytes = bytes };
        const bad = error.BadResume;
        if (!std.mem.eql(u8, r.next() orelse return bad, handover.format)) return bad;
        const listener = r.number(c_int) orelse return bad;
        const client_fd = r.number(c_int) orelse return bad;
        const unread = r.next() orelse return bad;
        self.rows = r.number(u16) orelse return bad;
        self.cols = r.number(u16) orelse return bad;
        self.becoming_for = r.number(c_int) orelse return bad;
        const active = r.number(u64) orelse return bad;

        const lasts = alloc.alloc(u64, r.number(usize) orelse return bad) catch return bad;
        defer alloc.free(lasts);
        for (lasts) |*last| {
            const name = r.next() orelse return bad;
            const folder = r.next() orelse return bad;
            _ = self.addWorkspace(name, folder) orelse return bad;
            last.* = r.number(u64) orelse return bad;
        }
        const count = r.number(usize) orelse return bad;
        self.terms = alloc.alloc(*Term, count) catch return bad;
        self.terms.len = 0;
        for (0..count) |_| {
            const id = r.number(u64) orelse return bad;
            const pid = r.number(c.pid_t) orelse return bad;
            const master = r.number(c_int) orelse return bad;
            const at = r.number(usize) orelse return bad;
            const name = r.next() orelse return bad;
            const session = r.next() orelse return bad;
            const status = Status.named(r.next() orelse return bad) orelse .unknown;
            const guessed = (r.number(u8) orelse return bad) != 0;
            const rows = r.number(u16) orelse return bad;
            const cols = r.number(u16) orelse return bad;
            const drawn = r.next() orelse return bad;
            if (at >= self.workspaces.len or rows == 0 or cols == 0) return bad;
            const term = alloc.create(Term) catch return bad;
            term.* = .{
                .pty = .{ .id = id, .master = master, .pid = pid },
                .screen = Screen.init(alloc, rows, cols) catch return bad,
                .workspace = self.workspaces[at],
                .status = status,
                .guessed = guessed,
            };
            term.name_len = @min(name.len, term.name.len);
            @memcpy(term.name[0..term.name_len], name[0..term.name_len]);
            term.session_len = @min(session.len, term.session.len);
            @memcpy(term.session[0..term.session_len], session[0..term.session_len]);
            term.held = term.session_len > 0;
            // The screen comes back the way it was first made: by reading what was printed.
            term.parser.feed(&term.screen, drawn);
            term.parser = .{};
            self.terms.len += 1;
            self.terms[self.terms.len - 1] = term;
            if (id == active) self.active = self.terms.len - 1;
            if (id == lasts[at]) term.workspace.last = term;
        }
        // Fields a host of the version before did not write: the file may stop here.
        var on: u64 = 0;
        var viewed_name: []const u8 = "";
        var viewed_term: u64 = 0;
        var card_thread: []const u8 = "";
        var card_from: ?List = null;
        var colors: ?look.Colors = null;
        if (r.number(i64)) |_| {
            // A host up to 0.5.0 ran its list as `boxstep ui` in a terminal. That list is drawn
            // in its place, over the terminal it opened over, and its terminal is hung up on.
            const listing = r.number(u64) orelse return bad;
            const under = r.number(u64) orelse return bad;
            for (self.terms) |term| {
                if (listing == 0 or term.pty.id != listing) continue;
                term.leaving = true; // it is off the row, and nowhere back lands, until it has ended
                self.leftover = term;
                self.listed = .threads; // all a host before 0.5.0 could open
                on = under;
            }
            // Pairs of a name and a value. A name this version does not know is skipped.
            const pairs = r.number(usize) orelse 0;
            for (0..pairs) |_| {
                const key = r.next() orelse return bad;
                const text = r.next() orelse return bad;
                // A host of 0.5.0 hands over what `boxstep ready` said, under `ready`: not this.
                if (std.mem.eql(u8, key, "overview")) {
                    if (std.json.parseFromSlice(Facts, alloc, text, .{ .ignore_unknown_fields = true, .allocate = .alloc_always })) |parsed| {
                        if (parsed.value.version == facts_version) self.takeFacts(parsed, text) else parsed.deinit();
                    } else |_| {}
                    continue;
                }
                if (std.mem.eql(u8, key, "list")) {
                    self.listed = std.meta.stringToEnum(List, text) orelse self.listed;
                    continue;
                }
                if (std.mem.eql(u8, key, "card_from")) {
                    card_from = std.meta.stringToEnum(List, text);
                    continue;
                }
                if (std.mem.eql(u8, key, "card_thread")) {
                    card_thread = text;
                    continue;
                }
                if (std.mem.eql(u8, key, "viewed")) {
                    viewed_name = text;
                    continue;
                }
                if (std.mem.startsWith(u8, key, "term.") and (std.mem.endsWith(u8, key, ".meant") or std.mem.endsWith(u8, key, ".role"))) {
                    const dot = std.mem.lastIndexOfScalar(u8, key, '.').?;
                    const id = std.fmt.parseInt(u64, key["term.".len..@max(dot, "term.".len)], 10) catch continue;
                    if (self.termWith(id)) |term| if (text.len > 0) {
                        term.meant = list_zig.Id.of(if (key[dot + 1] == 'r') .role else .agent, text, 0);
                    };
                    continue;
                }
                const value = std.fmt.parseInt(i64, text, 10) catch continue;
                if (std.mem.eql(u8, key, "viewed_term")) {
                    viewed_term = @intCast(@max(value, 0));
                    continue;
                }
                if (std.mem.eql(u8, key, "card")) {
                    // A host up to 0.7.0 ran it in a terminal, and did not say whose card it was: the
                    // list he came from is drawn, and that terminal is hung up on.
                    for (self.terms) |term| {
                        if (value == 0 or term.pty.id != value) continue;
                        term.leaving = true;
                        self.leftover = term;
                    }
                    continue;
                }
                if (std.mem.eql(u8, key, "colors")) {
                    colors = std.enums.fromInt(look.Colors, value);
                    continue;
                }
                if (std.mem.eql(u8, key, "on")) {
                    on = @intCast(@max(value, 0));
                    continue;
                }
                if (std.mem.eql(u8, key, "before")) {
                    // A host up to 0.9.0 kept only the one he was on before.
                    for (self.terms) |term| {
                        if (term.pty.id == value) term.visited = 1;
                    }
                    continue;
                }
                var parts = std.mem.splitScalar(u8, key, '.');
                if (!std.mem.eql(u8, parts.next() orelse continue, "term")) continue;
                const id = std.fmt.parseInt(u64, parts.next() orelse continue, 10) catch continue;
                const what = parts.next() orelse continue;
                for (self.terms) |term| {
                    if (term.pty.id != id) continue;
                    if (std.mem.eql(u8, what, "opened")) term.opened = value;
                    if (std.mem.eql(u8, what, "held")) term.held = value != 0;
                    if (std.mem.eql(u8, what, "waiting")) term.waiting = value != 0;
                    if (std.mem.eql(u8, what, "since")) term.since = value;
                    if (std.mem.eql(u8, what, "looked")) term.looked = value != 0;
                    if (std.mem.eql(u8, what, "visited")) term.visited = @intCast(@max(value, 0));
                }
            }
        }
        // The terminal he is on: the one in view, or the one an older host's list or card opened over.
        for (self.terms, 0..) |term, i| {
            if (on == 0 or term.pty.id != on or term.leaving) continue;
            self.on = term;
            if (self.terms[self.active] == self.leftover) self.active = i;
        }
        self.roles_due = self.listed == .roles or card_from == .roles;
        // A view is of an agent: one handed over with none named is the list it is under.
        if (viewed_name.len > 0 or viewed_term != 0) self.viewed = list_zig.Id.of(.agent, viewed_name, viewed_term);
        if (self.viewed.tag == .none) {
            if (self.listed == .agent) self.listed = .agents;
            if (card_from == .agent) card_from = .agents;
        }
        if (std.mem.indexOfScalar(u8, card_thread, '#')) |hash| {
            self.openCard(card_thread[0..hash], card_thread[hash + 1 ..], card_from);
        } else if (self.leftover != null and self.listed == null) self.listed = card_from;
        if (self.terms.len > 0 and !self.terms[self.active].leaving) self.on = self.terms[self.active];
        for (self.terms) |term| self.visits = @max(self.visits, term.visited);
        if (self.on) |term| {
            self.visits += 1;
            term.visited = self.visits;
        }
        if (client_fd >= 0) {
            self.client = .on(client_fd, colors orelse look.colorsHere(), self.palette);
            // Nothing is known of what its window shows, so the next render draws it all.
            self.client.?.shown.resize(self.rows, self.cols) catch return bad;
            _ = self.client.?.decoder.feed(unread);
        }
        self.dirty = true;
        return listener;
    }

    /// Opens a terminal running the words of `run`, or the shell when there are none.
    fn openRunning(self: *Host, ws: *Workspace, run: []const []const u8, show: bool, meant: list_zig.Id) ?*Term {
        if (run.len == 0) return self.open(ws, null, show, meant);
        const words: Words = .of(run);
        defer words.free();
        return self.open(ws, words.argv orelse return null, show, meant);
    }

    fn firstOf(self: *const Host, ws: *const Workspace) *Term {
        for (self.terms) |term| {
            if (term.workspace == ws and !term.leaving) return term;
        }
        for (self.terms) |term| {
            if (term.workspace == ws) return term;
        }
        unreachable; // a workspace with no terminal is not kept
    }

    /// The last `lines` lines a terminal has shown, as `{"text": ...}`: the end of its
    /// scrollback and then its screen, without the empty rows under the last one written.
    /// A program on the alternate screen has no scrollback of its own, so only its screen.
    fn readBack(term: *const Term, lines: usize, out: *render.Out) void {
        const seen = &term.screen;
        const kept = if (seen.alt) 0 else seen.history.count;
        const line = alloc.alloc(u8, @as(usize, seen.cols) * 4 + 1) catch {
            out.failed = true;
            return;
        };
        defer alloc.free(line);
        var rows: usize = seen.rows;
        while (rows > 0 and seen.text(@intCast(rows - 1), line).len == 0) rows -= 1;
        const total = kept + rows;
        // An answer is one message, so there is a most it can hold. Past that the oldest go.
        const most = 24 * 1024;
        var from = total - @min(total, lines);
        var size: usize = 0;
        var at = total;
        while (at > from) : (at -= 1) {
            const shown = if (at - 1 < kept) screen_zig.cellsText(seen.history.line(at - 1), line) else seen.text(@intCast(at - 1 - kept), line);
            size += shown.len + 1;
            if (size > most) break;
        }
        from = at;
        var raw: render.Out = .{ .alloc = alloc };
        defer raw.deinit();
        for (from..total) |i| {
            raw.add(if (i < kept) screen_zig.cellsText(seen.history.line(i), line) else seen.text(@intCast(i - kept), line));
            raw.add("\n");
        }
        if (raw.failed) {
            out.failed = true;
            return;
        }
        out.add("{\"text\": ");
        jsonString(out, raw.slice());
        out.add("}");
    }

    fn list(self: *const Host, out: *render.Out) void {
        if (self.terms.len > 0) {
            out.fmt("{{\"view\": {d}, ", .{self.terms[self.active].pty.id});
        } else out.add("{\"view\": null, ");
        if (self.listed) |kind| out.fmt("\"list\": \"{s}\", ", .{@tagName(kind)}) else out.add("\"list\": null, ");
        if (self.listed == .agent) {
            out.add("\"agent\": ");
            jsonString(out, self.viewedName());
            out.add(", ");
        } else out.add("\"agent\": null, ");
        if (self.card) |*card| {
            out.add("\"card\": ");
            jsonString(out, card.id.text());
            out.add(", ");
        } else out.add("\"card\": null, ");
        out.add("\"workspaces\": [");
        for (self.workspaces, 0..) |ws, i| {
            if (i > 0) out.add(", ");
            out.add("{\"name\": ");
            jsonString(out, ws.name.slice());
            out.add(", \"folder\": ");
            jsonString(out, ws.folder.slice());
            out.add(", \"terminals\": [");
            var first = true;
            for (self.terms) |term| {
                if (term.workspace != ws) continue;
                if (!first) out.add(", ");
                first = false;
                out.fmt("{{\"id\": {d}, \"pid\": {d}, \"name\": ", .{ term.pty.id, term.pty.pid });
                jsonString(out, term.name[0..term.name_len]);
                out.add(", \"title\": ");
                jsonString(out, term.screen.title[0..term.screen.title_len]);
                out.add(", \"session\": ");
                if (term.session_len > 0) jsonString(out, term.session[0..term.session_len]) else out.add("null");
                out.fmt(", \"status\": \"{s}\", \"guessed\": {s}}}", .{ @tagName(term.status), if (term.guessed) "true" else "false" });
            }
            out.add("]}");
        }
        out.add("]}");
    }

    // ---- drawing

    /// A name for a terminal on the status line: the title its program set, or else the
    /// program's own name.
    fn label(term: *const Term) []const u8 {
        if (term.screen.title_len > 0) return term.screen.title[0..term.screen.title_len];
        return term.name[0..term.name_len];
    }

    /// The row a screen boxstep draws has its footer on, or null: a terminal has none, looking
    /// back is a terminal still, and a window this short has no row to spare.
    fn footerRow(self: *const Host) ?usize {
        if (!self.keys_page and !self.covered()) return null;
        return if (self.termRows() > 3) self.termRows() - 1 else null;
    }

    /// The keys that move him, named after the prefix.
    /// INVARIANT: BOX-17 AC20. None that would do nothing.
    fn prefixKeys(self: *const Host, buf: *[5][]const u8) []const []const u8 {
        var parts: std.ArrayList([]const u8) = .initBuffer(buf);
        const map = keys_zig.active.global;
        if (keys_zig.hint(map.get(.page), "keys")) |hint| parts.appendAssumeCapacity(hint);
        if (keys_zig.hint(map.get(.threads), "threads")) |hint| parts.appendAssumeCapacity(hint);
        if (keys_zig.hint(map.get(.agents), "agents")) |hint| parts.appendAssumeCapacity(hint);
        const ready = self.counts();
        if (self.on_show != null or ready.pinned + ready.rest > 0) {
            if (keys_zig.hint(map.get(.next), "next")) |hint| parts.appendAssumeCapacity(hint);
        }
        if (self.canGoBack()) {
            if (keys_zig.hint(map.get(.back), "back")) |hint| parts.appendAssumeCapacity(hint);
        }
        return parts.items;
    }

    /// Draws what takes the footer's place until the next key: the line after the prefix, or
    /// that a pin has ended. True when it did.
    fn footerLine(self: *const Host, row: []Cell) bool {
        var parts: [5][]const u8 = undefined;
        if (self.prefix) {
            @memset(row, look.blank);
            row_zig.entries(row, 1, self.prefixKeys(&parts), look.of(.keys));
            return true;
        }
        if (self.notice_len == 0 or !self.notice_footed) return false;
        row_zig.sentence(row, self.notice[0..self.notice_len]);
        return true;
    }

    /// Fills the status row: the workspace in view and its terminals, the one in view in
    /// brackets, each agent's with a mark for what it is doing; and at the right edge how many
    /// things are ready for the operator, or the one he has stepped to. `row.zig` lays it out.
    fn statusLine(self: *const Host, row: []Cell) void {
        var said: [240]u8 = undefined;
        var place: [24]u8 = undefined;
        var right: row_zig.Right = .{};
        const active = self.terms[self.active];
        // INVARIANT: BOX-17 AC21. Where there is a footer, this line and the pin's take its place (`footerLine`).
        const footed = self.footerRow() != null;
        var parts: [5][]const u8 = undefined;
        if (self.prefix and !footed) return row_zig.line(row, self.prefixKeys(&parts));
        if (self.scroll != null)
            return row_zig.line(row, &.{ "looking back", "\u{2191}\u{2193} line", "PgUp PgDn page", "\u{2190} back" });
        if (self.notice_len > 0 and !(self.notice_footed and footed)) {
            // The sentence takes the right edge until the next key, and the left gives way for it.
            right = .{ .count = false, .said = self.notice[0..self.notice_len] };
        } else if (self.on_show) |shown| {
            const thing = shown.things[shown.at];
            right = .{
                .count = false,
                .said = std.fmt.bufPrint(&said, "{s}{s}", .{ if (thing.pinned) row_zig.pin_mark ++ " " else "", thing.said }) catch "",
                .pinned = if (thing.pinned) row_zig.pin_mark.len else 0,
                .about = thing.about,
                .place = std.fmt.bufPrint(&place, "  {d}/{d}", .{ shown.at + 1, shown.things.len }) catch "",
            };
        } else right = self.countsText(&said);

        var cells: [64]row_zig.Term = undefined;
        var n: usize = 0;
        for (self.terms) |term| {
            if (self.covered() or term.workspace != active.workspace or term.leaving or n == cells.len) continue;
            cells[n] = .{
                .name = self.nameOf(term),
                .mark = self.wordOf(term).mark(),
                .guessed = guessing(term),
                .here = term == active,
            };
            n += 1;
        }
        // A list is named where the workspace is, and an agent's view by its agent; a card is a
        // thread's, and reads as the threads list does.
        const where = if (self.listed) |kind| (switch (kind) {
            .agent => self.viewedName(),
            .roles, .places => "new agent",
            else => @tagName(kind),
        }) else if (self.card != null) "threads" else active.workspace.name.slice();
        _ = row_zig.draw(row, where, cells[0..n], right);
    }

    /// The right edge when nothing is on show: `◆` when anything is pinned, with how many
    /// pinned things are ready, then how many other things are. `?` when that is not known.
    /// INVARIANT: BOX-12 AC10. Empty only means nothing is pinned and nothing is ready.
    fn countsText(self: *const Host, buf: []u8) row_zig.Right {
        // Not known is no count of what is ready, and does not look like one.
        const unknown: row_zig.Right = .{ .said = "?", .count = false };
        const facts = self.facts orelse return unknown;
        if (self.facts_failed) return unknown;
        const n = self.counts();
        var out: std.ArrayList(u8) = .initBuffer(buf);
        if (facts.value.pins > 0 or n.pinned > 0) out.appendSliceBounded(row_zig.pin_mark) catch return unknown;
        if (n.pinned > 0) out.printBounded("{d}", .{n.pinned}) catch return unknown;
        const pinned = out.items.len;
        if (n.rest > 0) out.printBounded("{s}{d}", .{ if (pinned > 0) "  " else "", n.rest }) catch return unknown;
        return .{ .said = out.items, .pinned = pinned };
    }

    /// Makes the client's terminal show the terminal in view and the status line.
    fn draw(self: *Host) void {
        self.dirty = false;
        const cl = &(self.client orelse return);
        if (cl.shown.rows == 0 or self.terms.len == 0) return; // no size yet, or nothing to show
        const term = self.terms[self.active];
        const seen = &term.screen;
        const cols: usize = self.cols;

        const cells = alloc.alloc(Cell, @as(usize, self.rows) * cols) catch return;
        defer alloc.free(cells);
        @memset(cells, Cell{});
        // The terminal's rows. They are the window's size unless a resize ran out of memory.
        const grid = seen.grids[@intFromBool(seen.alt)];
        // Looking back, the window starts some lines up in the scrollback and runs on into the
        // live screen. Otherwise it starts at the live screen's first row.
        const kept = seen.history.count;
        if (self.scroll != null and seen.alt) self.scroll = null;
        const top = if (self.scroll) |at| @min(at, kept) else kept;
        var cursor: ?line_zig.Cursor = null;
        if (self.keys_page) {
            page_zig.draw(cells[0 .. @as(usize, self.termRows()) * cols], cols);
        } else if (self.listed) |kind| {
            var arena = std.heap.ArenaAllocator.init(alloc);
            defer arena.deinit();
            const model = self.listModel(arena.allocator(), kind);
            const state = &self.list_state[@backingInt(kind)];
            // INVARIANT: BOX-14 AC40. The row above the status row is the footer's (BOX-16): no row of a list is drawn on it.
            const mine: usize = self.footerRow() orelse self.termRows();
            @memset(cells[mine * cols .. @as(usize, self.termRows()) * cols], look.blank);
            list_zig.draw(arena.allocator(), cells[0 .. mine * cols], cols, model, state);
            var parts: [list_zig.footer_most][]const u8 = undefined;
            if (self.footerRow()) |row| row_zig.entries(cells[row * cols ..][0..cols], 1, list_zig.footer(arena.allocator(), model, state, &parts), look.of(.keys));
        } else if (self.card) |*card| {
            var arena = std.heap.ArenaAllocator.init(alloc);
            defer arena.deinit();
            cursor = card_zig.draw(arena.allocator(), cells[0 .. @as(usize, self.termRows()) * cols], cols, self.cardModel(arena.allocator()), &card.state);
        } else for (0..@min(self.termRows(), seen.rows)) |row| {
            const from = top + row;
            const source: []const Cell = if (from < kept) seen.history.line(from) else grid[(from - kept) * seen.cols ..][0..seen.cols];
            const n = @min(cols, source.len);
            @memcpy(cells[row * cols ..][0..n], source[0..n]);
            // A line from a wider window may have been cut through a wide character.
            if (n > 0 and cells[row * cols + n - 1].part == .head) cells[row * cols + n - 1] = .{};
        }
        if (self.footerRow()) |row| {
            // A line he types on may be on that row: its cursor goes with it until the next key.
            if (self.footerLine(cells[row * cols ..][0..cols]) and cursor != null and cursor.?.row == row) cursor = null;
        }
        if (self.termRows() < self.rows) {
            const row = cells[@as(usize, self.rows - 1) * cols ..];
            // The line after the prefix takes even this one's place, until the next key.
            if (self.naming != null and !self.prefix) {
                const asked = &self.naming.?;
                cursor = .{ .row = self.rows - 1, .col = row_zig.typing(row, asked.term.name[0..asked.term.name_len], asked.line.typed(), asked.line.at) };
            } else self.statusLine(row);
        }
        if (self.asking) |*asked| {
            var says: [80]u8 = undefined;
            const word = @tagName(asked.what);
            var lines: [3][]const u8 = undefined;
            lines[0] = std.fmt.bufPrint(&says, "{s} {s}?", .{ word, self.nameOf(asked.term) }) catch word;
            var n: usize = 1;
            switch (asked.what) {
                .close => if (asked.term.isAgents()) {
                    lines[n] = "its session ends";
                    n += 1;
                },
                .restart => {
                    // INVARIANT: BOX-22 AC11. What the host only guesses is not said as known.
                    const doing: []const u8 = if (asked.term.guessed) "it may be working" else switch (self.wordOf(asked.term)) {
                        .working => "it is working now",
                        .paused => "it is paused now",
                        else => "",
                    };
                    if (doing.len > 0) {
                        lines[n] = doing;
                        n += 1;
                    }
                    lines[n] = "a new session; its threads stay";
                    n += 1;
                },
            }
            box_zig.draw(cells[0 .. @as(usize, self.termRows()) * cols], cols, .{ .says = lines[0..n], .buttons = .{ "back", word } }, asked.state);
        }

        var modes = seen.modes;
        // The program's cursor is not on these lines. A line to type on has one of its own.
        if (self.over() != .nothing) modes.cursor_visible = cursor != null;
        if (self.covered() or self.asking != null or self.naming != null) {
            // Where the bare keys are a screen's or a line's of boxstep's, a paste must come marked as one, and a click must not come as bytes
            // that read as its keys, whatever the program under it asked for.
            modes.bracketed_paste = true;
            modes.mouse_press = false;
            modes.mouse_drag = false;
            modes.mouse_all = false;
        }

        look.paint(cells, &cl.looks);
        var out: render.Out = .{ .alloc = alloc };
        defer out.deinit();
        render.render(&out, &cl.shown, .{
            .rows = self.rows,
            .cols = self.cols,
            .cells = cells,
            .cursor_row = if (cursor) |at| @intCast(at.row) else @min(seen.cursor.row, self.rows - 1),
            .cursor_col = if (cursor) |at| @intCast(at.col) else @min(seen.cursor.col, self.cols - 1),
            .modes = modes,
            .cursor_shape = if (cursor != null) steady_underline else seen.cursor_shape,
            .title = label(term),
        });
        if (out.failed) return;
        var rest = out.slice();
        while (rest.len > 0) {
            const part = rest[0..@min(rest.len, 32 * 1024)]; // a message has a size limit
            if (!cl.send(.output, part)) return self.dropClient();
            rest = rest[part.len..];
        }
    }
};

/// A path with the home folder in it written as `~`.
fn shortened(arena: std.mem.Allocator, home: []const u8, path: []const u8) []const u8 {
    if (home.len < 2 or !std.mem.startsWith(u8, path, home)) return path;
    const rest = path[home.len..];
    if (rest.len > 0 and rest[0] != '/') return path;
    return std.fmt.allocPrint(arena, "~{s}", .{rest}) catch path;
}

/// Several skipped lines in one sentence for the row, which has no room for why.
fn skippedLines(arena: std.mem.Allocator, file: []const u8, skipped: []const style_zig.Skipped) error{OutOfMemory}![]const u8 {
    const most = 4;
    var out: std.ArrayList(u8) = .empty;
    try out.appendSlice(arena, "skipped lines ");
    for (skipped[0..@min(skipped.len, most)], 0..) |one, i| try out.print(arena, "{s}{d}", .{ if (i == 0) "" else ", ", one.line });
    if (skipped.len > most) try out.print(arena, " and {d} more", .{skipped.len - most});
    try out.print(arena, " of {s}: host.log says why", .{file});
    return out.items;
}

/// Writes a string as JSON: in quotes, with what JSON does not allow written as escapes.
fn jsonString(out: *render.Out, text: []const u8) void {
    out.add("\"");
    for (text) |byte| {
        switch (byte) {
            '"' => out.add("\\\""),
            '\\' => out.add("\\\\"),
            0x00...0x1f, 0x7f => out.fmt("\\u{x:0>4}", .{byte}),
            else => out.add(&.{byte}),
        }
    }
    out.add("\"");
}

test "a string as JSON" {
    var out: render.Out = .{ .alloc = std.testing.allocator };
    defer out.deinit();
    jsonString(&out, "a \"b\" \\ \n \x1b caf\xc3\xa9");
    try std.testing.expectEqualStrings("\"a \\\"b\\\" \\\\ \\u000a \\u001b caf\xc3\xa9\"", out.slice());
}

test "BOX-20 AC9: several skipped lines in one sentence" {
    var arena = std.heap.ArenaAllocator.init(std.testing.allocator);
    defer arena.deinit();
    const lines = [_]style_zig.Skipped{ .{ .line = 2, .why = "" }, .{ .line = 5, .why = "" }, .{ .line = 6, .why = "" }, .{ .line = 8, .why = "" }, .{ .line = 11, .why = "" }, .{ .line = 12, .why = "" } };
    try std.testing.expectEqualStrings("skipped lines 2, 5 of f: host.log says why", try skippedLines(arena.allocator(), "f", lines[0..2]));
    try std.testing.expectEqualStrings("skipped lines 2, 5, 6, 8 and 2 more of f: host.log says why", try skippedLines(arena.allocator(), "f", &lines));
}

test "a name that is safe to show and to type" {
    try std.testing.expect(validName("api-v2_x.y"));
    try std.testing.expect(!validName(""));
    try std.testing.expect(!validName(".hidden"));
    try std.testing.expect(!validName("two words"));
    try std.testing.expect(!validName("a/b"));
}

test "how long ago, as a row says it" {
    var arena = std.heap.ArenaAllocator.init(std.testing.allocator);
    defer arena.deinit();
    const a = arena.allocator();
    try std.testing.expectEqualStrings("asked 14m", ago(a, "asked", 1000, 1000 + 14 * 60 + 59));
    try std.testing.expectEqualStrings("ruled 1h", ago(a, "ruled", 1000, 1000 + 3600));
    try std.testing.expectEqualStrings("done 2d", ago(a, "done", 1000, 1000 + 2 * 86400 + 5));
    try std.testing.expectEqualStrings("asked <1m", ago(a, "asked", 1000, 1059));
    try std.testing.expectEqualStrings("asked <1m", ago(a, "asked", 1000, 990)); // a clock that disagrees
    try std.testing.expectEqualStrings("idle", ago(a, "idle", 0, 1000)); // since when is not known
}

fn testHost(overview: []const u8) !Host {
    var host: Host = .{ .state = try sys.Path.from("{s}", .{"/nonexistent"}) };
    host.facts = try std.json.parseFromSlice(Facts, alloc, overview, .{ .ignore_unknown_fields = true, .allocate = .alloc_always });
    return host;
}

test "the threads list: each thread in one section, in the status row's order" {
    var host = try testHost(
        \\{"version": 1, "pins": 2, "agents": [], "threads": [
        \\ {"agent": "dev", "number": "5", "kind": "ask", "title": "Which key?", "state": "asked", "since": 900, "ready": true},
        \\ {"agent": "docs", "number": "2", "kind": "ask", "title": "Keep it?", "state": "asked", "since": 100, "ready": true},
        \\ {"agent": "dev", "number": "9", "kind": "go", "title": "Push it", "state": "ruled", "since": 500},
        \\ {"agent": "dev", "number": "7", "kind": "ask", "title": "After five?", "state": "blocked", "since": 300},
        \\ {"agent": "dev", "number": "1", "kind": "ask", "title": "Bucket?", "state": "done", "since": 200},
        \\ {"agent": "qa", "number": "3", "kind": "ask", "title": "Older?", "state": "dropped", "since": 150},
        \\ {"agent": "qa", "number": "4", "kind": "go", "title": "Delete them", "state": "done", "since": 800, "pinned_at": 50, "pin": "thread", "ready": true},
        \\ {"agent": "ops", "number": "1", "kind": "ask", "title": "Scale?", "state": "asked", "since": 950, "pinned_at": 40, "pin": "agent", "ready": true},
        \\ {"agent": "dev", "number": "8", "kind": "ask", "title": "Later", "state": "some state of a later version", "since": 1}
        \\]}
    );
    defer host.facts.?.deinit();
    var arena = std.heap.ArenaAllocator.init(std.testing.allocator);
    defer arena.deinit();
    const model = host.threadsModel(arena.allocator());
    try std.testing.expectEqualStrings("threads", model.title);
    const want = [_]struct { []const u8, []const []const u8 }{
        .{ "\u{25c6} pinned", &.{ "ops #1", "qa #4" } }, // in the order pinned, whatever their state
        .{ "ready for you", &.{ "docs #2", "dev #5" } }, // the one that has asked longest first
        .{ "ruled, not done", &.{"dev #9"} },
        .{ "held up", &.{"dev #7"} },
        .{ "closed today", &.{ "qa #3", "dev #1" } },
    };
    try std.testing.expectEqual(want.len, model.sections.len);
    for (want, model.sections) |section, got| {
        try std.testing.expectEqualStrings(section[0], got.name);
        try std.testing.expectEqual(section[1].len, got.rows.len);
        for (section[1], got.rows) |who, row| try std.testing.expectEqualStrings(who, row.who);
    }
    const outcome = model.sections[0].rows[1];
    try std.testing.expect(!outcome.quiet and outcome.pinned and outcome.can_pin and !outcome.asks); // AC11: not yet seen
    const closed = model.sections[4].rows[0];
    try std.testing.expect(closed.quiet and !closed.pinned and !closed.can_pin); // the store pins nothing that has closed
    const held = model.sections[3].rows[0];
    try std.testing.expect(std.mem.startsWith(u8, held.when, "asked ") and !held.asks and !held.quiet); // the store's word is not shown
    try std.testing.expect(model.sections[1].rows[0].asks and model.sections[1].rows[0].can_pin);
    try std.testing.expectEqualStrings("go", model.sections[2].rows[0].kind);
    try std.testing.expectEqualStrings("no threads", model.empty);
}

test "a list that is not known does not say it is empty" {
    var host: Host = .{ .state = try sys.Path.from("{s}", .{"/nonexistent"}) };
    var arena = std.heap.ArenaAllocator.init(std.testing.allocator);
    defer arena.deinit();
    try std.testing.expectEqualStrings("", host.threadsModel(arena.allocator()).empty); // asked, and not yet answered
    host.facts_failed = true;
    try std.testing.expectEqualStrings("not known: host.log says why", host.threadsModel(arena.allocator()).empty);
    try std.testing.expectEqualStrings("not known: host.log says why", host.agentsModel(arena.allocator()).empty);
}

test "an agent the host holds no terminal of: asked by its threads, or no session, or not here" {
    var host = try testHost(
        \\{"version": 1, "pins": 1, "threads": [], "agents": [
        \\ {"handle": "docs", "session": null, "asked": 1, "asked_since": 100, "workspace": "docs-site"},
        \\ {"handle": "shop", "session": null, "asked": 0, "workspace": "errands"},
        \\ {"handle": "qa", "session": "q1", "asked": 0, "pinned_at": 7},
        \\ {"handle": "dev", "session": "s1", "asked": 2, "asked_since": 50}
        \\]}
    );
    defer host.facts.?.deinit();
    var arena = std.heap.ArenaAllocator.init(std.testing.allocator);
    defer arena.deinit();
    const model = host.agentsModel(arena.allocator());
    const pinned = model.sections[0].rows;
    try std.testing.expectEqual(@as(usize, 1), pinned.len);
    try std.testing.expectEqualStrings("qa", pinned[0].who);
    try std.testing.expectEqualStrings("not here", pinned[0].what);
    try std.testing.expect(pinned[0].pinned and pinned[0].can_pin and pinned[0].can_open); // its view opens
    const ready = model.sections[1].rows;
    try std.testing.expectEqual(@as(usize, 2), ready.len);
    try std.testing.expectEqualStrings("dev", ready[0].who); // its oldest thread has asked longest
    try std.testing.expectEqualStrings("docs", ready[1].who);
    try std.testing.expectEqualStrings("no session", ready[1].what);
    try std.testing.expectEqualStrings("docs-site", ready[1].tail);
    try std.testing.expect(std.mem.startsWith(u8, ready[1].when, "asked "));
    const rest = model.sections[2].rows;
    try std.testing.expectEqual(@as(usize, 1), rest.len);
    try std.testing.expectEqualStrings("shop", rest[0].who);
    try std.testing.expectEqualStrings("", rest[0].when); // it has no word, so no time
    try std.testing.expectEqual(@as(usize, 0), model.sections[3].rows.len);
}

test "an agent's view: those that ask oldest first, then an outcome not yet seen; none that closed; what it lacks on the first line" {
    var host = try testHost(
        \\{"version": 1, "pins": 2, "agents": [
        \\ {"handle": "docs", "session": null, "asked": 2, "asked_since": 200, "workspace": "docs-site"},
        \\ {"handle": "qa", "session": "q1", "asked": 1, "asked_since": 1}
        \\], "threads": [
        \\ {"agent": "docs", "number": "5", "kind": "go", "state": "done", "title": "e", "since": 10, "pinned_at": 5, "pin": "thread", "ready": true},
        \\ {"agent": "docs", "number": "2", "state": "asked", "title": "b", "since": 300, "ready": true},
        \\ {"agent": "docs", "number": "1", "state": "asked", "title": "a", "since": 200, "ready": true, "pinned_at": 900, "pin": "thread"},
        \\ {"agent": "docs", "number": "3", "kind": "go", "state": "ruled", "title": "c", "since": 50},
        \\ {"agent": "docs", "number": "4", "state": "blocked", "title": "d", "since": 60},
        \\ {"agent": "docs", "number": "6", "state": "done", "title": "f", "since": 70},
        \\ {"agent": "qa", "number": "1", "state": "asked", "title": "another's", "since": 1, "ready": true}
        \\]}
    );
    defer host.facts.?.deinit();
    var arena = std.heap.ArenaAllocator.init(std.testing.allocator);
    defer arena.deinit();
    host.viewed = list_zig.Id.of(.agent, "docs", 0);
    const model = host.viewModel(arena.allocator());
    try std.testing.expectEqualStrings("docs", model.title);
    try std.testing.expectEqualStrings("docs-site   no session", model.title_right);
    try std.testing.expectEqual(@as(usize, 5), model.sections.len);
    try std.testing.expectEqual(@as(usize, 1), model.sections[0].rows.len);
    const first = model.sections[0].rows[0];
    try std.testing.expectEqualStrings("start agent \u{2192}", first.who);
    try std.testing.expect(std.mem.startsWith(u8, first.when, "asked ") and first.can_open and first.can_pin);
    const ready = model.sections[1].rows;
    try std.testing.expectEqualStrings("ready for you", model.sections[1].name);
    try std.testing.expectEqual(@as(usize, 3), ready.len);
    try std.testing.expectEqualStrings("#1", ready[0].who); // a pin does not move it: oldest first
    try std.testing.expectEqualStrings("#2", ready[1].who);
    try std.testing.expectEqualStrings("#5", ready[2].who); // the outcome follows those that ask
    try std.testing.expect(ready[0].pinned and ready[0].asks and !ready[1].pinned and ready[2].pinned and !ready[2].asks);
    try std.testing.expectEqualStrings("docs#5", ready[2].id.text()); // the thread the threads list's row is
    try std.testing.expect(std.mem.startsWith(u8, ready[2].when, "done "));
    try std.testing.expectEqualStrings("ruled, not done", model.sections[2].name);
    try std.testing.expectEqual(@as(usize, 1), model.sections[2].rows.len);
    try std.testing.expectEqualStrings("go", model.sections[2].rows[0].kind);
    try std.testing.expectEqualStrings("held up", model.sections[3].name);
    try std.testing.expectEqualStrings("#4", model.sections[3].rows[0].who);
    try std.testing.expect(std.mem.startsWith(u8, model.sections[3].rows[0].when, "asked "));
    try std.testing.expectEqual(@as(usize, 0), model.sections[4].rows.len); // its workspace is not in this host

    host.viewed = list_zig.Id.of(.agent, "qa", 0);
    const other = host.viewModel(arena.allocator());
    try std.testing.expectEqualStrings("not here", other.title_right);
    try std.testing.expectEqual(@as(usize, 0), other.sections[0].rows.len); // it runs elsewhere: no way in, and no second one
    try std.testing.expectEqual(@as(usize, 1), other.sections[1].rows.len);

    host.viewed = list_zig.Id.of(.agent, "gone", 0);
    const none = host.viewModel(arena.allocator());
    try std.testing.expectEqualStrings("gone", none.title);
    try std.testing.expectEqualStrings("no longer listed", none.empty);
    for (none.sections) |section| try std.testing.expectEqual(@as(usize, 0), section.rows.len);
}

test "an agent with no session and nothing open has the row that starts it, and no other" {
    var host = try testHost(
        \\{"version": 1, "pins": 0, "threads": [], "agents": [{"handle": "shop", "session": null, "asked": 0, "workspace": "errands"}]}
    );
    defer host.facts.?.deinit();
    var arena = std.heap.ArenaAllocator.init(std.testing.allocator);
    defer arena.deinit();
    host.viewed = list_zig.Id.of(.agent, "shop", 0);
    const model = host.viewModel(arena.allocator());
    try std.testing.expectEqualStrings("start agent \u{2192}", model.sections[0].rows[0].who);
    try std.testing.expectEqualStrings("no session", model.sections[0].rows[0].when);
    for (model.sections[1..]) |section| try std.testing.expectEqual(@as(usize, 0), section.rows.len);
}

/// What a host of 0.5.0 wrote for a host that takes over, with these three numbers and pairs last.
fn resumeFile(out: *render.Out, active: i64, listing: i64, under: i64, pairs: []const [2][]const u8) void {
    handover.put(out, handover.format);
    handover.putNumber(out, 3); // the listening socket
    handover.putNumber(out, -1); // no client
    handover.put(out, "");
    handover.putNumber(out, 24);
    handover.putNumber(out, 80);
    handover.putNumber(out, -1);
    handover.putNumber(out, active);
    handover.putNumber(out, 1);
    handover.put(out, "work");
    handover.put(out, "/tmp");
    handover.putNumber(out, 1);
    handover.putNumber(out, 2);
    for ([_]struct { i64, []const u8 }{ .{ 1, "sh" }, .{ 2, "boxstep" } }) |term| {
        handover.putNumber(out, term[0]);
        handover.putNumber(out, 100 + term[0]); // its pid
        handover.putNumber(out, 10 + term[0]); // its descriptor
        handover.putNumber(out, 0);
        handover.put(out, term[1]);
        handover.put(out, "");
        handover.put(out, "unknown");
        handover.putNumber(out, 0);
        handover.putNumber(out, 23);
        handover.putNumber(out, 80);
        handover.put(out, "");
    }
    handover.putNumber(out, -1);
    handover.putNumber(out, listing);
    handover.putNumber(out, under);
    handover.putNumber(out, @intCast(pairs.len));
    for (pairs) |pair| {
        handover.put(out, pair[0]);
        handover.put(out, pair[1]);
    }
}

test "taking over from a host that ran its list in a terminal: the list is drawn, over the terminal it opened over" {
    var out: render.Out = .{ .alloc = std.testing.allocator };
    defer out.deinit();
    resumeFile(&out, 2, 2, 1, &.{ .{ "ready", "{}" }, .{ "list", "agents" }, .{ "before", "0" } });
    var host: Host = .{ .state = try sys.Path.from("{s}", .{"/nonexistent"}) };
    _ = try host.takeOver(out.slice());
    try std.testing.expectEqual(List.agents, host.listed.?);
    try std.testing.expectEqual(@as(u64, 2), host.leftover.?.pty.id); // hung up on once this host is in its place
    try std.testing.expectEqual(@as(u64, 1), host.terms[host.active].pty.id);
    try std.testing.expectEqual(@as(u64, 1), host.on.?.pty.id);
    try std.testing.expect(host.card == null and host.lastVisited(host.on) == null);
    try std.testing.expect(host.terms[1].leaving and !host.terms[0].leaving); // off the row until it has ended
}

test "taking over from a host with a card open, and from one with a list drawn" {
    var out: render.Out = .{ .alloc = std.testing.allocator };
    defer out.deinit();
    resumeFile(&out, 2, 0, 0, &.{ .{ "list", "" }, .{ "card", "2" }, .{ "card_from", "threads" }, .{ "on", "1" }, .{ "before", "0" } });
    var host: Host = .{ .state = try sys.Path.from("{s}", .{"/nonexistent"}) };
    _ = try host.takeOver(out.slice());
    try std.testing.expectEqual(List.threads, host.listed.?); // it did not say whose card: the list he came from
    try std.testing.expectEqual(@as(u64, 2), host.leftover.?.pty.id);
    try std.testing.expect(host.card == null and host.terms[1].leaving);
    try std.testing.expectEqual(@as(u64, 1), host.terms[host.active].pty.id);
    try std.testing.expectEqual(@as(u64, 1), host.on.?.pty.id);

    var ours: render.Out = .{ .alloc = std.testing.allocator };
    defer ours.deinit();
    resumeFile(&ours, 1, 0, 0, &.{ .{ "list", "" }, .{ "card", "0" }, .{ "card_thread", "dev#5" }, .{ "card_from", "threads" }, .{ "on", "1" }, .{ "before", "2" } });
    var same: Host = .{ .state = try sys.Path.from("{s}", .{"/nonexistent"}) };
    _ = try same.takeOver(ours.slice());
    try std.testing.expectEqualStrings("dev#5", same.card.?.id.text());
    try std.testing.expectEqual(List.threads, same.card.?.from.?);
    try std.testing.expect(same.listed == null and same.leftover == null and same.card.?.due);

    var drawn: render.Out = .{ .alloc = std.testing.allocator };
    defer drawn.deinit();
    resumeFile(&drawn, 1, 0, 0, &.{ .{ "list", "threads" }, .{ "card", "0" }, .{ "card_from", "" }, .{ "on", "1" }, .{ "before", "2" } });
    var other: Host = .{ .state = try sys.Path.from("{s}", .{"/nonexistent"}) };
    _ = try other.takeOver(drawn.slice());
    try std.testing.expectEqual(List.threads, other.listed.?);
    try std.testing.expect(other.card == null and other.leftover == null);
    try std.testing.expectEqual(@as(u64, 1), other.on.?.pty.id);
    try std.testing.expectEqual(@as(u64, 2), other.terms[other.lastVisited(other.on).?].pty.id);
}

test "taking over from a host with an agent's view drawn: the view of that agent, or the list when none is named" {
    var out: render.Out = .{ .alloc = std.testing.allocator };
    defer out.deinit();
    resumeFile(&out, 1, 0, 0, &.{ .{ "list", "agent" }, .{ "viewed", "dev" }, .{ "viewed_term", "2" }, .{ "on", "1" } });
    var host: Host = .{ .state = try sys.Path.from("{s}", .{"/nonexistent"}) };
    _ = try host.takeOver(out.slice());
    try std.testing.expectEqual(List.agent, host.listed.?);
    try std.testing.expectEqualStrings("dev", host.viewed.text());
    try std.testing.expectEqual(@as(u64, 2), host.viewed.also);
    try std.testing.expectEqual(list_zig.Id.Tag.agent, host.viewed.tag);

    var bare: render.Out = .{ .alloc = std.testing.allocator };
    defer bare.deinit();
    resumeFile(&bare, 1, 0, 0, &.{ .{ "list", "agent" }, .{ "on", "1" } });
    var other: Host = .{ .state = try sys.Path.from("{s}", .{"/nonexistent"}) };
    _ = try other.takeOver(bare.slice());
    try std.testing.expectEqual(List.agents, other.listed.?);
}

/// Runs the host until its last terminal closes. Returns that terminal's program's exit code.
/// `serve check FILE`: whether this program can read what another host wrote for it. It
/// touches nothing: the descriptors the file names are not open here.
pub fn check(file: [*:0]const u8) u8 {
    const bytes = sys.readFile(alloc, file) orelse return 1;
    var host: Host = .{ .state = sys.stateDir() catch return 1 };
    _ = host.takeOver(bytes) catch return 1;
    return 0;
}

pub fn serve(taking_over: bool) ServeError!u8 {
    const path = try sys.socketPath();
    var host: Host = .{ .state = try sys.stateDir() };
    sys.makeDirs(host.state.slice());
    sys.makeDirs(sys.dirOf(path.slice()));

    // Writing to a client that has gone away must be an error to handle, not a signal that ends
    // the host.
    var ignore: c.Sigaction = undefined;
    @memset(std.mem.asBytes(&ignore), 0);
    ignore.handler = .{ .handler = c.SIG.IGN };
    _ = c.sigaction(.PIPE, &ignore, null);

    var listener: c_int = undefined;
    if (taking_over) {
        // This process was the host before, and became this program. What that host knew is
        // in a file; what it had open is still open.
        const file = try host.resumePath();
        const bytes = sys.readFile(alloc, file.z()) orelse return error.BadResume;
        defer alloc.free(bytes);
        _ = c.unlink(file.z());
        listener = try host.takeOver(bytes);
        host.leaveLeftover();
        sys.closeOnExec(listener);
        if (host.client) |cl| sys.closeOnExec(cl.fd);
        for (host.terms) |term| sys.closeOnExec(term.pty.master);
        if (host.becoming_for >= 0) {
            _ = sendTo(host.becoming_for, .answer, "{\"upgraded\": true, \"version\": \"" ++ proto.version ++ "\"}");
            _ = c.close(host.becoming_for);
            host.becoming_for = -1;
        }
    } else listener = try listenOn(&path);
    defer {
        _ = c.close(listener);
        _ = c.unlink(path.z());
    }
    host.leaveOuter();

    var buf: [16 * 1024]u8 = undefined;
    var fds: []c.pollfd = &.{};
    defer alloc.free(fds);
    // A host started by a call has nothing in it until the call is handled. It ends when its
    // last terminal closes, so it must not end before it has had one.
    var had_terminal = taking_over;
    while (host.done == null) {
        host.tick();
        // What a finished run changed is shown now, not after the next thing to wake the loop.
        if (host.dirty) host.draw();
        // The listener, the client and a slot for each kind of run, then one for each caller, then
        // two for each terminal: what it prints, and what it is owed. A slot of -1 has nothing to watch, and poll skips it.
        const runs = 2;
        const fixed = runs + Job.kinds.len;
        const callers = host.callers.len;
        const owing = fixed + callers + host.terms.len;
        const count = owing + host.terms.len;
        if (fds.len < count) fds = alloc.realloc(fds, count) catch return error.SocketFailed;
        fds[0] = .{ .fd = listener, .events = c.POLL.IN, .revents = 0 };
        fds[1] = .{ .fd = if (host.client) |cl| cl.fd else -1, .events = c.POLL.IN, .revents = 0 };
        for (host.jobs, fds[runs..fixed]) |slot, *fd| fd.* = .{ .fd = if (slot) |job| job.fd else -1, .events = c.POLL.IN, .revents = 0 };
        for (host.callers, 0..) |caller, i| fds[fixed + i] = .{ .fd = caller.fd, .events = c.POLL.IN, .revents = 0 };
        for (host.terms, 0..) |term, i| {
            const over = if (term.again) |again| again.over else false;
            fds[fixed + callers + i] = .{ .fd = if (over) -1 else term.pty.master, .events = c.POLL.IN, .revents = 0 };
            fds[owing + i] = .{ .fd = if (term.owed.len > 0 and !over) term.pty.master else -1, .events = c.POLL.OUT, .revents = 0 };
        }
        // With nothing in it and no one asking, a host has no reason to stay.
        const idle = host.terms.len == 0 and host.client == null and callers == 0;
        const woke = sys.wait(fds[0..count], if (idle) 5000 else host.untilTick());
        if (woke < 0) continue; // cut short by a signal: ask again
        if (woke == 0 and idle) {
            if (!had_terminal) host.done = 0;
            continue;
        }

        for (host.terms, fds[owing..count]) |term, fd| if (fd.revents != 0) term.giveOwed();

        // Terminals first, last to first, so one that closes does not move those still to look at.
        var i = owing;
        while (i > fixed + callers and host.done == null) {
            i -= 1;
            if (fds[i].revents != 0) host.onTerminal(i - fixed - callers, &buf);
        }
        if (host.done != null) break;

        for (&host.jobs, fds[runs..fixed]) |*slot, fd| {
            const job = &(slot.* orelse continue);
            if (fd.revents != 0 and fd.fd >= 0 and job.fd == fd.fd) Host.hear(job);
        }

        if (fds[1].revents != 0 and host.client != null and host.client.?.fd == fds[1].fd) {
            const got = sys.readSome(fds[1].fd, &buf);
            if (got == null or got.?.len == 0) host.dropClient() else host.onClient(got.?);
        }

        // Callers the same way: one that is dealt with leaves the list.
        i = fixed + callers;
        while (i > fixed and host.done == null) {
            i -= 1;
            if (fds[i].revents == 0) continue;
            const got = sys.readSome(fds[i].fd, &buf);
            if (got == null or got.?.len == 0) {
                _ = c.close(fds[i].fd); // it hung up without a word
                host.forget(i - fixed);
            } else host.onCaller(i - fixed, got.?);
        }

        if (fds[0].revents != 0) {
            const fd = c.accept(listener, null, null);
            if (fd >= 0) {
                sys.closeOnExec(fd);
                host.addCaller(fd);
            }
        }

        if (host.terms.len > 0) had_terminal = true;
        // INVARIANT: a change in flight is never cut short, nor an answer of his: an upgrade waits for it.
        // INVARIANT: nor a restart: what is to run in the terminal is not written down for the next host.
        if (host.becoming != null and host.making == null and !host.renewing() and host.running(.change).* == null and host.changes_len == 0) {
            const to = host.becoming.?;
            const why = host.handOver(listener, &to); // comes back only when it could not
            if (host.becoming_for >= 0) {
                _ = sendTo(host.becoming_for, .refused, why);
                _ = c.close(host.becoming_for);
            }
            host.becoming = null;
            host.becoming_for = -1;
        }
        if (host.dirty) host.draw();
    }
    return host.done orelse 0;
}

test "consultations stay separate from threads and have no ruling controls" {
    var host = try testHost(
        \\{"version":1,"agents":[{"handle":"one"},{"handle":"two"},{"handle":"other"}],
        \\ "consultations":[{"key":"12345678901234567890123456789012","id":"check","requester":"one","recipient":"two","count":1,"state":"open"}]}
    );
    defer host.facts.?.deinit();
    var arena = std.heap.ArenaAllocator.init(std.testing.allocator);
    defer arena.deinit();
    for ([_][]const u8{ "one", "two" }) |handle| {
        host.viewed = list_zig.Id.of(.agent, handle, 0);
        const model = host.viewModel(arena.allocator());
        const section = model.sections[model.sections.len - 1];
        try std.testing.expectEqualStrings("consultations", section.name);
        const row = section.rows[0];
        try std.testing.expect(row.can_open and !row.can_pin and !row.asks);
        host.goIn(.agent, arena.allocator(), model, row);
        const detail = host.cardModel(arena.allocator());
        try std.testing.expect(!detail.asks and !detail.can_pin);
        host.leaveCard();
        try std.testing.expect(host.listed == .agent);
    }
    host.viewed = list_zig.Id.of(.agent, "other", 0);
    try std.testing.expectEqual(@as(usize, 5), host.viewModel(arena.allocator()).sections.len);
}
