//! One thread, whole, on a screen of its own: a first line, a rule, its text, and on the last row
//! the keys that work, the line he answers on, or both. It knows how a card is read and answered,
//! and nothing of where its text comes from or where an answer goes.
const std = @import("std");
const screen_zig = @import("screen.zig");
const Cell = screen_zig.Cell;
const row_zig = @import("row.zig");
const keys_zig = @import("keys.zig");
const wrap = @import("wrap.zig");
const line_zig = @import("line.zig");
const box_zig = @import("box.zig");
const look = @import("look.zig");

const rule = "\u{2500}"; // ─
/// INVARIANT: BOX-15 AC4. The most columns a line of the card takes, however wide the window is.
const widest = 77;
/// The rows of the first line and its rule.
const head = 2;

/// A piece of the card: text, with a label to its left when it has one. Its lines start at `indent`.
pub const Part = struct {
    label: []const u8 = "",
    text: []const u8,
    indent: usize = 0,
    /// A blank line stands before it.
    gap: bool = false,
    look: look.Look = .text,
};

pub const Model = struct {
    /// Whose thread it is and its number: `dev #5`.
    who: []const u8,
    kind: enum { go, ask } = .ask,
    /// The thread's state and how long, at the right of the first line.
    right: []const u8 = "",
    parts: []const Part = &.{},
    /// It can be answered, discussed and dropped now.
    asks: bool = false,
    can_pin: bool = false,
    pinned: bool = false,
};

pub const Mode = enum { reading, go, answer, discuss, drop };

pub const State = struct {
    /// The first line of the card on screen.
    top: usize = 0,
    /// The last line was on screen when it was last drawn.
    at_end: bool = false,
    /// It could be answered when it was last drawn.
    asked: bool = false,
    mode: Mode = .reading,
    /// What he had open was closed under him. INVARIANT: he may still be typing, so until he presses
    /// an arrow, enter or escape no letter is a key of the card's.
    cut_off: bool = false,
    box: box_zig.State = .{},
    /// What he has typed, kept until it is sent.
    answer: line_zig.State = .{},
    discuss: line_zig.State = .{},

    /// The line that is open to type on, or null.
    pub fn typing(self: *State) ?*line_zig.State {
        return switch (self.mode) {
            .answer => &self.answer,
            .discuss => &self.discuss,
            .reading, .go, .drop => null,
        };
    }

    /// Back to its first line, with what was typed kept: what is on screen is another text now.
    pub fn restart(self: *State) void {
        self.shut();
        self.top = 0;
        self.at_end = false;
    }

    /// Closes what is open on the card, for a reason that is not a key of his.
    pub fn shut(self: *State) void {
        if (self.mode != .reading) self.cut_off = true;
        self.mode = .reading;
    }
};

pub const Verb = enum { go, no, answer, discuss, drop };
pub const Act = union(enum) { none, back, pin, send: Verb };

/// Text as lines can hold it: a tab is blanks. Its own line breaks are kept.
fn tidy(alloc: std.mem.Allocator, text: []const u8) []const u8 {
    return std.mem.replaceOwned(u8, alloc, text, "\t", "    ") catch text;
}

const Line = struct { label: []const u8 = "", text: []const u8 = "", indent: usize = 0, look: look.Look = .text };

/// Every line of the card's text.
/// INVARIANT: BOX-15 AC4. Every word is on one of them.
fn linesOf(alloc: std.mem.Allocator, model: Model, cols: usize) []const Line {
    var out: std.ArrayList(Line) = .empty;
    const wide = @min(cols -| 2, widest);
    for (model.parts) |part| {
        if (part.gap) out.append(alloc, .{}) catch return out.items;
        const indent = @min(part.indent, wide / 2);
        var label = part.label;
        // A label too long for its place has a line of its own.
        if (part.indent > 0 and row_zig.cols(label) >= indent) {
            for (wrap.paragraph(alloc, label, @max(wide, 1))) |range| out.append(alloc, .{ .text = label[range.from..range.to], .look = part.look }) catch return out.items;
            label = "";
        }
        var texts = std.mem.splitScalar(u8, tidy(alloc, std.mem.trimEnd(u8, part.text, " \r\n")), '\n');
        while (texts.next()) |text| {
            for (wrap.paragraph(alloc, text, @max(wide - indent, 1))) |range| {
                out.append(alloc, .{ .label = label, .text = text[range.from..range.to], .indent = indent, .look = part.look }) catch return out.items;
                label = "";
            }
        }
    }
    return out.items;
}

/// How the card lies in a window now: what is on screen of it, and the line under it.
const Laid = struct {
    lines: []const Line,
    /// The rows there are for them.
    room: usize,
    top: usize,
    at_end: bool,
    foot: ?struct { model: line_zig.Model, laid: line_zig.Laid } = null,
};

fn keysOf(state: *const State) []const []const u8 {
    return switch (state.mode) {
        .discuss => if (state.discuss.blank()) &.{ "enter asks it to explain again", "\u{2191} back" } else &.{ "enter send", "\u{2191} back" },
        else => &.{ "enter send", "\u{2191} back" },
    };
}

fn lay(alloc: std.mem.Allocator, model: Model, state: *const State, rows: usize, cols: usize) Laid {
    const lines = linesOf(alloc, model, cols);
    const body = rows -| head;
    var laid: Laid = .{ .lines = lines, .room = @max(body -| 1, 1), .top = 0, .at_end = false };
    const label: ?[]const u8 = switch (state.mode) {
        .reading, .drop => null,
        .go => std.fmt.allocPrint(alloc, "go {s}?    g go    n no    \u{2191} back", .{model.who}) catch null,
        .answer => std.fmt.allocPrint(alloc, "{s}:  ", .{model.who}) catch null,
        .discuss => std.fmt.allocPrint(alloc, "discuss {s}:  ", .{model.who}) catch null,
    };
    if (label) |said| {
        const line: line_zig.Model = switch (state.mode) {
            .go => .{ .label = said, .said = "go ?".len + model.who.len, .keys = &.{} },
            else => .{ .label = said, .state = if (state.mode == .answer) &state.answer else &state.discuss, .keys = keysOf(state) },
        };
        // INVARIANT: BOX-15 AC20. A line of the card stays in view over it.
        const under = line_zig.lay(alloc, line, cols, @max(body -| 1, 1));
        laid.foot = .{ .model = line, .laid = under };
        laid.room = @max(body -| under.rows(), 1);
    }
    const last = lines.len -| laid.room;
    // Once he has answered, the end is where that is said, so a card read to its end stays there.
    const stays = state.mode != .reading or (state.at_end and state.asked and !model.asks);
    laid.top = if (stays) last else @min(state.top, last);
    laid.at_end = laid.top == last;
    return laid;
}

/// Takes the state to what is on screen now, so that a key acts on what he saw.
fn settle(model: Model, state: *State, laid: Laid) void {
    state.top = laid.top;
    // `asked` holds until he has left the end, so the card stays there through every answer from the store.
    if (model.asks or !laid.at_end) state.asked = model.asks;
    state.at_end = laid.at_end;
}

/// The keys that work now, as the footer names them. INVARIANT: BOX-16 AC4. A key it does not
/// name does nothing, and `key` holds to that.
fn footer(model: Model, state: *const State, at_end: bool, buf: *[5][]const u8) []const []const u8 {
    if (state.mode != .reading) return &.{};
    var n: usize = 0;
    const add = struct {
        fn add(to: *[5][]const u8, count: *usize, part: []const u8) void {
            to[count.*] = part;
            count.* += 1;
        }
    }.add;
    if (!at_end) add(buf, &n, "\u{2193} more");
    if (at_end and model.asks) add(buf, &n, "\u{2192} answer");
    add(buf, &n, "\u{2190} back");
    if (state.cut_off) return buf[0..n];
    if (at_end and model.asks) {
        if (keys_zig.hint(keys_zig.active.card.get(.discuss), "discuss")) |label| add(buf, &n, label);
        if (keys_zig.hint(keys_zig.active.card.get(.drop), "drop")) |label| add(buf, &n, label);
    }
    if (model.can_pin) {
        const pin = keys_zig.active.card.get(.pin);
        if (if (model.pinned) keys_zig.hint(pin, "unpin") else keys_zig.hint(pin, "pin")) |label| add(buf, &n, label);
    }
    return buf[0..n];
}

/// Draws the card in `cells`, rows of `cols` columns: every row but the status row. Returns where
/// the cursor is, when there is a line to type on.
pub fn draw(alloc: std.mem.Allocator, cells: []Cell, cols: usize, model: Model, state: *State) ?line_zig.Cursor {
    @memset(cells, look.blank);
    if (cols == 0 or cells.len < cols) return null;
    const rows = cells.len / cols;
    const laid = lay(alloc, model, state, rows, cols);
    settle(model, state, laid);

    const first = cells[0..cols];
    const kind_at = row_zig.put(first, 1, model.who, look.of(.title), cols) + 3;
    const end = row_zig.put(first, kind_at, @tagName(model.kind), look.of(.title), cols);
    const right_w = row_zig.cols(model.right);
    if (right_w > 0 and end + 2 + right_w + 1 <= cols) _ = row_zig.put(first, cols - 1 - right_w, model.right, look.of(.text), cols);
    if (rows > 1) for (0..cols) |col| {
        _ = row_zig.put(cells[cols..][0..cols], col, rule, look.of(.rule), 1);
    };
    for (laid.lines[laid.top..][0..@min(laid.room, laid.lines.len - laid.top)], head..) |line, y| {
        if (y >= rows) break;
        const row = cells[y * cols ..][0..cols];
        _ = row_zig.put(row, 1, line.label, look.of(line.look), cols);
        _ = row_zig.put(row, 1 + line.indent, line.text, look.of(line.look), @min(cols -| 2, widest) - line.indent);
    }
    if (rows <= head) return null;
    if (laid.foot) |foot| {
        const at = line_zig.draw(cells[head * cols ..], cols, foot.model, foot.laid) orelse return null;
        return .{ .row = head + at.row, .col = at.col };
    }
    var buf: [5][]const u8 = undefined;
    row_zig.entries(cells[(rows - 1) * cols ..][0..cols], 1, footer(model, state, laid.at_end, &buf), look.of(.keys));
    if (state.mode == .drop) {
        const what = std.fmt.allocPrint(alloc, "drop {s}?", .{model.who}) catch return null;
        box_zig.draw(cells, cols, .{ .says = &.{ what, "without a ruling" }, .buttons = .{ "back", "drop" } }, state.box);
    }
    return null;
}

/// A key, on a card in `rows` rows of `cols` columns, as `draw` was given them.
/// INVARIANT: BOX-15 AC9, AC13, I-A. Nothing is sent but from a line or a box he opened at the
/// card's end, by the key that line or box names.
pub fn key(alloc: std.mem.Allocator, model: Model, state: *State, rows: usize, cols: usize, bare: keys_zig.Bare, bytes: []const u8) Act {
    const laid = lay(alloc, model, state, rows, cols);
    settle(model, state, laid);
    const escape = std.mem.eql(u8, bytes, "\x1b");
    const enter = std.mem.eql(u8, bytes, "\r");
    switch (state.mode) {
        .reading => {},
        .drop => {
            const button = box_zig.key(&state.box, bytes) orelse return .none;
            state.mode = .reading;
            return if (button == 1) .{ .send = .drop } else .none;
        },
        .go => {
            if (bare == .up or escape) state.mode = .reading;
            const verb: Verb = if (std.mem.eql(u8, bytes, "g")) .go else if (std.mem.eql(u8, bytes, "n")) .no else return .none;
            state.mode = .reading;
            return .{ .send = verb };
        },
        .answer, .discuss => {
            const line = state.typing().?;
            if (bare == .up or escape) {
                state.mode = .reading;
            } else if (enter) {
                if (state.mode == .answer and line.blank()) return .none;
                const verb: Verb = if (state.mode == .answer) .answer else .discuss;
                state.mode = .reading;
                return .{ .send = verb };
            } else if (bare == .in) {
                line.right();
            } else if (bare == .out) {
                line.left();
            } else if (bare == .other and bytes.len > 0 and bytes[0] != 0x1b) line.typeIn(bytes);
            return .none;
        },
    }
    if (state.cut_off) {
        if (bare == .other) return .none;
        state.cut_off = false;
        if (enter) return .none;
    }
    const last = laid.lines.len -| laid.room;
    switch (bare) {
        .up => state.top = laid.top -| 1,
        .down => state.top = @min(laid.top + 1, last),
        .page_up => state.top = laid.top -| laid.room,
        .page_down => state.top = @min(laid.top + laid.room, last),
        .out => return .back,
        .in => if (!laid.at_end) {
            state.top = @min(laid.top + laid.room, last);
        } else if (model.asks) {
            state.mode = if (model.kind == .go) .go else .answer;
        },
        .other => switch (keys_zig.onCard(if (bytes.len == 1) bytes[0] else 0) orelse return .none) {
            .pin => return if (model.can_pin) .pin else .none,
            .discuss => if (laid.at_end and model.asks) {
                state.mode = .discuss;
            },
            .drop => if (laid.at_end and model.asks) {
                state.box = .{};
                state.mode = .drop;
            },
        },
    }
    // He moved, or opened something: where he is now is his own doing.
    state.at_end = false;
    return .none;
}

// ---- tests

const t = std.testing;

const go: Model = .{ .who = "reviewer #7", .kind = .go, .right = "asked 14m ago", .asks = true, .can_pin = true, .parts = &.{
    .{ .text = "Merge PR 212 once CI is green" },
    .{ .gap = true, .text = "On a go: I merge looseleafgallery/api#212 (head 4c1e9ab) into main with a merge commit, then delete the branch." },
    .{ .gap = true, .text = "Why now: dev #5 and docs #2 both wait on this landing.\n\nChecked: review round 3 has no open findings. CI was green on 4c1e9ab at 17:21Z.\n" },
    .{ .gap = true, .label = "holds up", .indent = 11, .text = "dev #5, docs #2" },
    .{ .label = "version", .indent = 11, .text = "2" },
} };

const ask: Model = .{ .who = "dev #5", .right = "asked 9m ago", .asks = true, .can_pin = true, .pinned = true, .parts = &.{
    .{ .text = "Which key should the rate limit use?" },
    .{ .gap = true, .label = "a", .indent = 4, .text = "The API token. One limit per integration. A customer with five integrations gets five times the limit." },
    .{ .label = "b", .indent = 4, .text = "The account." },
    .{ .gap = true, .label = "holds up", .indent = 11, .text = "dev #6" },
} };

fn drawn(arena: *std.heap.ArenaAllocator, comptime rows: usize, comptime cols: usize, model: Model, state: *State) ![]const []const u8 {
    const alloc = arena.allocator();
    const cells = try alloc.alloc(Cell, rows * cols);
    _ = draw(alloc, cells, cols, model, state);
    const out = try alloc.alloc([]const u8, rows);
    for (out, 0..) |*line, row| line.* = screen_zig.cellsText(cells[row * cols ..][0..cols], try alloc.alloc(u8, cols * 4));
    return out;
}

fn press(arena: *std.heap.ArenaAllocator, comptime rows: usize, comptime cols: usize, model: Model, state: *State, bytes: []const u8) Act {
    var act: Act = .none;
    var rest = bytes;
    while (rest.len > 0) {
        const typed = keys_zig.bare(rest);
        act = key(arena.allocator(), model, state, rows, cols, typed.key, rest[0..typed.len]);
        rest = rest[typed.len..];
    }
    return act;
}

const up = "\x1b[A";
const down = "\x1b[B";
const right = "\x1b[C";
const left = "\x1b[D";

const ruled_80 = made: {
    var all: []const u8 = "";
    for (0..80) |_| all = all ++ rule;
    break :made all;
};

test "BOX-15 AC1 to AC4: a go as drawn, at its end" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var s: State = .{};
    const got = try drawn(&arena, 20, 80, go, &s);
    const want = [_][]const u8{
        " reviewer #7   go                                                 asked 14m ago",
        ruled_80,
        " Merge PR 212 once CI is green",
        "",
        " On a go: I merge looseleafgallery/api#212 (head 4c1e9ab) into main with a",
        " merge commit, then delete the branch.",
        "",
        " Why now: dev #5 and docs #2 both wait on this landing.",
        "",
        " Checked: review round 3 has no open findings. CI was green on 4c1e9ab at",
        " 17:21Z.",
        "",
        " holds up   dev #5, docs #2",
        " version    2",
        "",
    };
    for (want, got[0..want.len]) |line, row| try t.expectEqualStrings(line, row);
    try t.expectEqualStrings(" → answer   ← back   c discuss   d drop   k pin", got[19]);
}

test "AC2, AC4: an ask's options hang by their letters; the text is as wide in a wider window, and whole in a narrow one" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var s: State = .{};
    const got = try drawn(&arena, 20, 80, ask, &s);
    try t.expectEqualStrings(" a   The API token. One limit per integration. A customer with five", got[4]);
    try t.expectEqualStrings("     integrations gets five times the limit.", got[5]);
    try t.expectEqualStrings(" b   The account.", got[6]);
    const wide = try drawn(&arena, 20, 140, ask, &s);
    for (got[2..], wide[2..]) |a, b| try t.expectEqualStrings(a, b);
    try t.expect(std.mem.endsWith(u8, wide[0], "asked 9m ago") and row_zig.cols(wide[0]) == 139);
    try t.expectEqual(@as(usize, 140), row_zig.cols(wide[1]));
    const narrow = try drawn(&arena, 24, 40, ask, &s);
    var words: std.ArrayList(u8) = .empty;
    for (narrow[2..22]) |line| {
        try t.expect(row_zig.cols(line) <= 39);
        var it = std.mem.tokenizeScalar(u8, line, ' ');
        while (it.next()) |word| try words.print(arena.allocator(), "{s} ", .{word});
    }
    try t.expectEqualStrings("Which key should the rate limit use? a The API token. One limit per integration. A customer with five integrations gets five times the limit. b The account. holds up dev #6 ", words.items);
}

test "AC6 to AC10: lines left below, then the end; only there is an answer, a discuss or a drop offered" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var s: State = .{};
    try t.expectEqualStrings(" ↓ more   ← back   k pin", (try drawn(&arena, 9, 80, go, &s))[8]);
    try t.expectEqual(Act.none, press(&arena, 9, 80, go, &s, "cdgn"));
    try t.expectEqual(Mode.reading, s.mode);
    try t.expectEqual(Act.pin, press(&arena, 9, 80, go, &s, "k"));
    _ = press(&arena, 9, 80, go, &s, down);
    try t.expectEqualStrings("", (try drawn(&arena, 9, 80, go, &s))[2]);
    _ = press(&arena, 9, 80, go, &s, up ++ up);
    try t.expectEqual(@as(usize, 0), s.top);
    _ = press(&arena, 9, 80, go, &s, right); // six lines on: the next screenful, or what is left
    try t.expectEqual(@as(usize, 6), s.top);
    try t.expectEqual(Mode.reading, s.mode);
    const end = try drawn(&arena, 9, 80, go, &s);
    try t.expectEqualStrings(" version    2", end[7]);
    try t.expectEqualStrings(" → answer   ← back   c discuss   d drop   k pin", end[8]);
    _ = press(&arena, 9, 80, go, &s, down);
    try t.expectEqual(@as(usize, 6), s.top); // the end is a stop
}

test "AC11 to AC13, AC17: a go's question, and the two keys that answer it" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var s: State = .{};
    _ = press(&arena, 20, 80, go, &s, "\r");
    try t.expectEqualStrings(" go reviewer #7?    g go    n no    ↑ back", (try drawn(&arena, 20, 80, go, &s))[19]);
    try t.expectEqual(Act.none, press(&arena, 20, 80, go, &s, "yk cd\r" ++ left ++ right ++ down));
    try t.expectEqual(Mode.go, s.mode);
    for ([_][]const u8{ up, "\x1b" }) |leaves| {
        s.mode = .go;
        try t.expectEqual(Act.none, press(&arena, 20, 80, go, &s, leaves));
        try t.expectEqual(Mode.reading, s.mode);
    }
    s.mode = .go;
    try t.expectEqual(Act{ .send = .go }, press(&arena, 20, 80, go, &s, "g"));
    s.mode = .go;
    try t.expectEqual(Act{ .send = .no }, press(&arena, 20, 80, go, &s, "n"));
}

test "AC14 to AC20: an ask's line; what is typed is kept; the card's end stays over it" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var s: State = .{};
    _ = press(&arena, 8, 80, ask, &s, right ++ right);
    try t.expectEqual(Mode.answer, s.mode);
    try t.expectEqual(Act.none, press(&arena, 8, 80, ask, &s, "\r  \r")); // an empty line sends nothing
    _ = press(&arena, 8, 80, ask, &s, "\x7f\x7fkd" ++ left ++ "c" ++ right);
    try t.expectEqualStrings("kcd", s.answer.typed()); // the card's letters are the line's here
    try t.expectEqual(Act.none, press(&arena, 8, 80, ask, &s, up));
    try t.expectEqual(Mode.reading, s.mode);
    _ = press(&arena, 8, 80, ask, &s, right);
    try t.expectEqualStrings(" dev #5:  kcd         enter send   ↑ back", (try drawn(&arena, 8, 80, ask, &s))[7]);
    for (0..30) |_| s.answer.typeIn(" word");
    const long = try drawn(&arena, 8, 80, ask, &s);
    try t.expectEqualStrings(" holds up   dev #6", long[3]); // three rows of it and its keys, and the card's last line above
    try t.expect(std.mem.startsWith(u8, long[4], " dev #5:  kcd word"));
    try t.expectEqualStrings(" enter send   ↑ back", long[7]);
    try t.expectEqual(Act{ .send = .answer }, press(&arena, 8, 80, ask, &s, "\r"));
}

test "AC23 to AC25: a discuss asks for the fixed thing, or for what he types" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var s: State = .{};
    _ = press(&arena, 20, 80, ask, &s, "c");
    try t.expectEqualStrings(" discuss dev #5:           enter asks it to explain again   ↑ back", (try drawn(&arena, 20, 80, ask, &s))[19]);
    _ = press(&arena, 20, 80, ask, &s, "why not a?");
    try t.expectEqualStrings(" discuss dev #5:  why not a?         enter send   ↑ back", (try drawn(&arena, 20, 80, ask, &s))[19]);
    try t.expectEqual(Act{ .send = .discuss }, press(&arena, 20, 80, ask, &s, "\r"));
    s.discuss = .{};
    _ = press(&arena, 20, 80, ask, &s, "c");
    try t.expectEqual(Act{ .send = .discuss }, press(&arena, 20, 80, ask, &s, "\r"));
}

test "AC29, AC30: a drop is asked in a box, whole at 60 by 12, and the footer is empty" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var s: State = .{};
    _ = press(&arena, 11, 60, ask, &s, "d");
    try t.expectEqual(Mode.drop, s.mode);
    const got = try drawn(&arena, 11, 60, ask, &s);
    try t.expect(std.mem.indexOf(u8, got[3], "│  drop dev #5?              │") != null);
    try t.expect(std.mem.indexOf(u8, got[8], "←→ choose   enter select") != null);
    try t.expectEqualStrings("", got[10]);
    try t.expectEqual(Act.none, press(&arena, 11, 60, ask, &s, "\r")); // back
    try t.expectEqual(Mode.reading, s.mode);
    try t.expectEqual(Act{ .send = .drop }, press(&arena, 11, 60, ask, &s, "d\t\r"));
}

test "AC31, AC32, AC36, AC37: once answered the end stays in view, and only the pin and back are left" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var s: State = .{};
    _ = try drawn(&arena, 9, 80, go, &s);
    _ = press(&arena, 9, 80, go, &s, right);
    _ = try drawn(&arena, 9, 80, go, &s);
    try t.expectEqual(Act{ .send = .go }, press(&arena, 9, 80, go, &s, right ++ "g"));
    var ruled = go;
    ruled.asks = false;
    _ = try drawn(&arena, 9, 80, ruled, &s); // sent, and nothing recorded yet
    ruled.parts = go.parts ++ &[_]Part{.{ .label = "recorded", .indent = 11, .text = "go 7@2" }};
    const got = try drawn(&arena, 9, 80, ruled, &s);
    try t.expectEqualStrings(" recorded   go 7@2", got[7]);
    try t.expectEqualStrings(" ← back   k pin", got[8]);
    try t.expectEqual(Act.none, press(&arena, 9, 80, ruled, &s, right ++ "cd"));
    try t.expectEqual(Mode.reading, s.mode);
    ruled.can_pin = false;
    try t.expectEqualStrings(" ← back", (try drawn(&arena, 9, 80, ruled, &s))[8]);
    try t.expectEqual(Act.none, press(&arena, 9, 80, ruled, &s, "k"));
    try t.expectEqual(Act.back, press(&arena, 9, 80, ruled, &s, left));
}

test "text added to a card he has read to its end is below it, unread, and not answered over" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var s: State = .{};
    _ = press(&arena, 9, 80, go, &s, right);
    _ = try drawn(&arena, 9, 80, go, &s);
    var more = go;
    more.parts = go.parts ++ &[_]Part{.{ .gap = true, .text = "added 1m ago\nOne more thing." }};
    try t.expectEqualStrings(" ↓ more   ← back   k pin", (try drawn(&arena, 9, 80, more, &s))[8]);
    try t.expectEqual(Act.none, press(&arena, 9, 80, more, &s, "c"));
    try t.expectEqual(Mode.reading, s.mode);
}

test "what he goes on typing when his line is closed under him is no key of the card's" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var s: State = .{};
    _ = press(&arena, 20, 80, ask, &s, right ++ "be");
    s.restart(); // the thread was revised
    try t.expectEqualStrings(" → answer   ← back", (try drawn(&arena, 20, 80, ask, &s))[19]);
    try t.expectEqual(Act.none, press(&arena, 20, 80, ask, &s, "cause d k\r"));
    try t.expectEqual(Mode.reading, s.mode);
    try t.expectEqualStrings("be", s.answer.typed());
    try t.expectEqual(Act.pin, press(&arena, 20, 80, ask, &s, "k"));
    s.restart(); // nothing was open
    try t.expectEqual(Act.pin, press(&arena, 20, 80, ask, &s, "k"));
}

test "a window too small for a card is drawn without going past it" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    inline for (.{ .{ 1, 1 }, .{ 1, 80 }, .{ 2, 10 }, .{ 3, 5 }, .{ 4, 3 }, .{ 5, 20 } }) |size| {
        for ([_]Mode{ .reading, .go, .answer, .discuss, .drop }) |mode| {
            var s: State = .{ .mode = mode };
            s.answer.typeIn("some words to answer with");
            _ = try drawn(&arena, size[0], size[1], ask, &s);
            _ = press(&arena, size[0], size[1], ask, &s, down ++ right);
        }
    }
}

test "AC39: no word the card says of itself tells the operator he is late" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    for ([_]Mode{ .reading, .go, .answer, .discuss, .drop }) |mode| {
        var s: State = .{ .mode = mode };
        for (try drawn(&arena, 20, 80, .{ .who = "dev #5", .asks = true, .can_pin = true, .kind = if (mode == .go) .go else .ask }, &s)) |line| {
            for ([_][]const u8{ "waiting", "blocked", "needs" }) |word| try t.expect(std.ascii.findIgnoreCase(line, word) == null);
        }
    }
}

test "BOX-19 AC13, AC16: the looks of a card, of the line under it and of its keys" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var s: State = .{};
    var cells: [12 * 80]Cell = undefined;
    var buf: [80]look.Look = undefined;
    const model: Model = .{ .who = "qa #4", .kind = .go, .right = "asked 2m ago", .asks = true, .parts = &.{
        .{ .text = "Delete the fixtures", .look = .title },
        .{ .text = "They are stale." },
        .{ .label = "holds up", .indent = 11, .text = "dev #6", .look = .quiet },
    } };
    _ = draw(arena.allocator(), &cells, 80, model, &s);
    for ([_][]const look.Look{ &.{ .title, .text }, &.{.rule}, &.{.title}, &.{.text}, &.{.quiet} }, 0..) |want, row|
        try t.expectEqualSlices(look.Look, want, look.seen(cells[row * 80 ..][0..80], &buf));
    const last = cells[11 * 80 ..];
    try t.expectEqualSlices(look.Look, &.{.keys}, look.seen(last, &buf));
    s.mode = .go; // go qa #4?    g go    n no    ↑ back
    _ = draw(arena.allocator(), &cells, 80, model, &s);
    try t.expectEqualSlices(look.Look, &.{ .title, .keys }, look.seen(last, &buf));
    try t.expect(last[9].char == '?' and last[9].attr.look == .title and last[14].char == 'g' and last[14].attr.look == .keys);
    s.mode = .discuss;
    s.discuss.typeIn("why?");
    _ = draw(arena.allocator(), &cells, 80, model, &s);
    try t.expectEqualSlices(look.Look, &.{ .title, .keys }, look.seen(last, &buf));
}
