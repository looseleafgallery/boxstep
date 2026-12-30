//! A list the host draws: a name, a rule, sections of rows, a cursor that stays on a thing, and
//! find. It does not know what it lists: the threads list, the agents list and an agent's view
//! are this list with other rows.
const keys = @import("keys.zig");
const std = @import("std");
const screen_zig = @import("screen.zig");
const Cell = screen_zig.Cell;
const Attr = screen_zig.Attr;
const row_zig = @import("row.zig");
const look = @import("look.zig");

const rule = "\u{2500}"; // ─
const cut_mark = "\u{2026}"; // …
const cursor_mark = ">";
const more = "more below";
const nothing = "nothing matches";
const find_label = "find: ";

/// What a row is, so the cursor can stay on it while rows move. It owns its bytes: what a row
/// was built from is freed at every answer from the store.
pub const Id = struct {
    tag: Tag = .none,
    key: [64]u8 = @splat(0),
    len: u8 = 0,
    /// A second way to know it, or 0: an agent's terminal, so the cursor stays through the answer
    /// in which the store first names the agent.
    also: u64 = 0,

    pub const Tag = enum(u8) {
        none,
        thread,
        agent,
        workspace,
        action,
        terminal,
        /// The way to a new agent, and the rows of the lists behind it: a role, a shell with no
        /// agent, a workspace to start in, the way to any folder, a folder, and starting in it.
        new,
        role,
        identity,
        workspace_default,
        shell,
        place,
        more,
        folder,
        start,
        exchange,
        request,
    };

    /// For a name that may not fit in `key`: known by its hash.
    pub fn hashed(tag: Tag, name: []const u8) Id {
        return .{ .tag = tag, .also = std.hash.Wyhash.hash(0, name) | 1 };
    }

    pub fn of(tag: Tag, key: []const u8, also: u64) Id {
        var id: Id = .{ .tag = tag, .also = also };
        const n = @min(key.len, id.key.len);
        @memcpy(id.key[0..n], key[0..n]);
        id.len = @intCast(n);
        return id;
    }

    pub fn text(self: *const Id) []const u8 {
        return self.key[0..self.len];
    }

    pub fn same(a: Id, b: Id) bool {
        return a.named(b) or (a.tag != .none and a.tag == b.tag and a.also != 0 and a.also == b.also);
    }

    fn named(a: Id, b: Id) bool {
        return a.tag != .none and a.tag == b.tag and a.len > 0 and std.mem.eql(u8, a.key[0..a.len], b.key[0..b.len]);
    }
};

/// One row: who, what kind, what, its state and time, then facts. Any part may be empty.
pub const Row = struct {
    id: Id,
    who: []const u8,
    kind: []const u8 = "",
    /// The part that is cut short when the window is narrow.
    what: []const u8 = "",
    when: []const u8 = "",
    tail: []const u8 = "",
    /// What find looks in.
    finds: [2][]const u8 = .{ "", "" },
    /// The name that, typed whole, selects this row whatever else matches.
    name: []const u8 = "",
    /// It is over: nothing he has to read.
    quiet: bool = false,
    can_pin: bool = false,
    pinned: bool = false,
    can_open: bool = false,
    /// Right on it starts something, and the footer says so.
    starts: bool = false,
    /// What the key that restarts does to the agent it stands for: nothing, or this.
    session: enum { none, start, restart } = .none,
    /// It asks something of the operator. See `State.came_from`.
    asks: bool = false,
};

pub const Section = struct {
    /// Empty for rows that stand above any section.
    name: []const u8 = "",
    /// How its name looks: as what its rows mean, or as frame.
    look: look.Look = .frame,
    rows: []const Row = &.{},
};

pub const Model = struct {
    title: []const u8,
    /// What the first line says at its right edge, or nothing.
    title_right: []const u8 = "",
    sections: []const Section,
    /// What it says when it has no rows at all.
    empty: []const u8 = "",
    /// The most columns `what` grows to, so the time sits beside it in a wide window.
    what_most: usize = 56,
    /// It has a find line. An agent's view has none.
    can_find: bool = true,
};

/// What the operator has done in a list: where the cursor is, what he typed to find.
pub const State = struct {
    cursor: Id = .{},
    /// He has done nothing in it yet: the cursor is on the first row, whatever rows arrive.
    /// INVARIANT: BOX-14 AC24. A list's rows may come after it is opened, and it still opens on its first.
    fresh: bool = true,
    /// Where the cursor's row was among the rows, for when the row itself has gone.
    at: usize = 0,
    /// The first line of rows on screen.
    top: usize = 0,
    /// The line the cursor was drawn on, so it stays there when rows arrive above it.
    line: ?usize = null,
    moved: bool = true,
    /// Typing on the find line.
    finding: bool = false,
    filter: [48]u8 = @splat(0),
    filter_len: u8 = 0,
    /// The row he went into and came back from, until he next moves. While it is set and that
    /// row stops asking, the cursor takes the next row that asks: the row that took its place.
    came_from: ?Id = null,

    pub fn typed(self: *const State) []const u8 {
        return self.filter[0..self.filter_len];
    }
};

const Ref = struct { section: usize, row: usize };

fn matches(row: Row, typed: []const u8) bool {
    if (typed.len == 0) return true;
    for (row.finds) |text| {
        if (std.ascii.findIgnoreCase(text, typed) != null) return true;
    }
    return false;
}

fn count(model: Model, typed: []const u8) usize {
    var n: usize = 0;
    for (model.sections) |section| {
        for (section.rows) |row| n += @intFromBool(matches(row, typed));
    }
    return n;
}

/// The rows the filter leaves, in order.
fn refs(alloc: std.mem.Allocator, model: Model, typed: []const u8) []Ref {
    const left = alloc.alloc(Ref, count(model, typed)) catch return &.{};
    var n: usize = 0;
    for (model.sections, 0..) |section, s| {
        for (section.rows, 0..) |row, r| {
            if (!matches(row, typed)) continue;
            left[n] = .{ .section = s, .row = r };
            n += 1;
        }
    }
    return left;
}

fn rowOf(model: Model, ref: Ref) Row {
    return model.sections[ref.section].rows[ref.row];
}

fn indexOf(model: Model, shown: []const Ref, id: Id) ?usize {
    // By name first: a terminal may hold another agent by now.
    for (shown, 0..) |ref, i| {
        if (rowOf(model, ref).id.named(id)) return i;
    }
    for (shown, 0..) |ref, i| {
        if (rowOf(model, ref).id.same(id)) return i;
    }
    return null;
}

/// Puts the cursor where it belongs among the rows as they are now.
/// INVARIANT: BOX-14 AC26. The cursor stays on the same thing when rows move.
fn settle(model: Model, state: *State, shown: []const Ref) void {
    if (shown.len == 0) return;
    if (state.fresh) {
        state.at = 0;
        state.cursor = rowOf(model, shown[0]).id;
        return;
    }
    if (state.came_from) |from| {
        const there = indexOf(model, shown, from);
        if (there == null or !rowOf(model, shown[there.?]).asks) {
            var to: usize = 0;
            for (shown, 0..) |ref, i| {
                const row = rowOf(model, ref);
                if (i >= state.at and row.asks and !row.id.same(from)) {
                    to = i;
                    break;
                }
            }
            state.cursor = rowOf(model, shown[to]).id;
            state.came_from = null;
            state.moved = true;
        }
    }
    const i = indexOf(model, shown, state.cursor) orelse @min(state.at, shown.len - 1);
    state.at = i;
    state.cursor = rowOf(model, shown[i]).id;
}

/// The row under the cursor, or null in a list with none.
pub fn current(alloc: std.mem.Allocator, model: Model, state: *State) ?Row {
    const shown = refs(alloc, model, state.typed());
    if (shown.len == 0) return null;
    settle(model, state, shown);
    return rowOf(model, shown[state.at]);
}

/// Whether there is anything to find: rows, or what was typed before and left none.
pub fn canFind(model: Model, state: *const State) bool {
    return model.can_find and (state.filter_len > 0 or count(model, "") > 0);
}

/// The most keys a list's footer names.
pub const footer_most = 6;

/// The keys that work now, on the row under the cursor, as the footer names them.
/// INVARIANT: BOX-16 AC4. A letter it does not name does nothing, and `listKey` holds to that.
pub fn footer(alloc: std.mem.Allocator, model: Model, state: *State, buf: *[footer_most][]const u8) []const []const u8 {
    const row = current(alloc, model, state);
    var parts: std.ArrayList([]const u8) = .initBuffer(buf);
    if (state.finding) parts.appendAssumeCapacity("type to find");
    if (row != null) parts.appendAssumeCapacity("\u{2191}\u{2193} move");
    if (row != null and row.?.can_open) parts.appendAssumeCapacity(if (row.?.starts) "\u{2192} start" else "\u{2192} open");
    parts.appendAssumeCapacity(if (state.finding or state.filter_len > 0) "\u{2190} clear" else "\u{2190} back");
    if (state.finding) return parts.items; // his letters are what he types
    const map = keys.active.list;
    if (row != null and row.?.can_pin) {
        if (if (row.?.pinned) keys.hint(map.get(.pin), "unpin") else keys.hint(map.get(.pin), "pin")) |label| parts.appendAssumeCapacity(label);
    }
    // INVARIANT: BOX-22 AC6, AC7.
    if (row != null) switch (row.?.session) {
        .none => {},
        .start => if (keys.hint(map.get(.restart), "start")) |label| parts.appendAssumeCapacity(label),
        .restart => if (keys.hint(map.get(.restart), "restart")) |label| parts.appendAssumeCapacity(label),
    };
    if (canFind(model, state)) {
        if (keys.hint(map.get(.find), "find")) |label| parts.appendAssumeCapacity(label);
    }
    return parts.items;
}

/// Up or down by rows: section names and blank lines are not stops, and the ends are.
pub fn move(alloc: std.mem.Allocator, model: Model, state: *State, by: isize) void {
    const shown = refs(alloc, model, state.typed());
    if (shown.len == 0) return;
    settle(model, state, shown);
    state.fresh = false;
    const to = std.math.clamp(@as(isize, @intCast(state.at)) + by, 0, @as(isize, @intCast(shown.len - 1)));
    state.at = @intCast(to);
    state.cursor = rowOf(model, shown[state.at]).id;
    state.came_from = null;
    state.moved = true;
}

/// He goes into the row under the cursor. When he is back the cursor is on it, unless it has
/// stopped asking by then: see `State.came_from`.
pub fn wentIn(alloc: std.mem.Allocator, model: Model, state: *State) void {
    const row = current(alloc, model, state) orelse return;
    state.fresh = false;
    state.came_from = if (row.asks) row.id else null;
}

/// Starts typing on the find line. What was typed before is still there.
pub fn find(state: *State) void {
    state.finding = true;
}

/// Adds what was typed to the find line, and narrows to it. A name typed whole selects its row.
pub fn typeIn(alloc: std.mem.Allocator, model: Model, state: *State, bytes: []const u8) void {
    for (bytes) |byte| {
        if (byte == 0x7f or byte == 0x08) {
            if (state.filter_len > 0) state.filter_len -= 1;
        } else if (byte >= 0x20 and byte < 0x7f and state.filter_len < state.filter.len) {
            state.filter[state.filter_len] = byte;
            state.filter_len += 1;
        }
    }
    const shown = refs(alloc, model, state.typed());
    state.fresh = false;
    state.moved = true;
    state.came_from = null;
    for (shown, 0..) |ref, i| {
        if (state.filter_len > 0 and std.ascii.eqlIgnoreCase(rowOf(model, ref).name, state.typed())) {
            state.at = i;
            state.cursor = rowOf(model, ref).id;
            return;
        }
    }
    if (indexOf(model, shown, state.cursor) == null) {
        state.at = 0;
        state.cursor = .{};
    }
}

/// He acted on the row under the cursor, so the cursor is on that thing from here on.
pub fn acted(state: *State) void {
    state.fresh = false;
}

/// Left or escape. True when it cleared what was typed; false when there was nothing to clear,
/// and the list is what he leaves.
pub fn out(state: *State) bool {
    if (!state.finding and state.filter_len == 0) return false;
    state.finding = false;
    state.filter_len = 0;
    state.moved = true;
    return true;
}

/// Going into a row ends the typing and keeps what was typed.
pub fn enter(state: *State) void {
    state.finding = false;
}

fn put(cells: []Cell, cols: usize, row: usize, col: usize, text: []const u8, attr: Attr, most: usize) void {
    if ((row + 1) * cols > cells.len or col >= cols) return;
    _ = row_zig.put(cells[row * cols ..][0..cols], col, text, attr, most);
}

/// Text in `most` columns: whole when it fits, else cut short and ending in a mark.
fn fit(cells: []Cell, cols: usize, row: usize, col: usize, text: []const u8, attr: Attr, most: usize) void {
    if (most == 0) return;
    if (row_zig.cols(text) <= most) return put(cells, cols, row, col, text, attr, most);
    if ((row + 1) * cols > cells.len or col >= cols) return;
    const line = cells[row * cols ..][0..cols];
    const end = row_zig.put(line, col, text, attr, most - 1);
    _ = row_zig.put(line, end, cut_mark, attr, 1);
}

/// Marks the row the cursor is on: `>`, and one look from there to the end of its text.
fn mark(row: []Cell, attr: Attr) void {
    var end = row.len;
    while (end > 1 and row[end - 1].attr.look != attr.look) end -= 1;
    if (end > 1) for (row[1..end]) |*cell| {
        cell.attr = attr;
    };
    _ = row_zig.put(row, 1, cursor_mark, attr, 1);
}

const Line = union(enum) { blank, name: usize, row: usize };

/// Where the rows start and how many lines of them show, so the cursor's line is on screen and
/// the list moves no further than that.
fn window(top_was: usize, cursor: usize, lines: usize, height: usize) struct { top: usize, body: usize } {
    if (lines <= height) return .{ .top = 0, .body = lines };
    if (height < 2) return .{ .top = cursor, .body = height };
    var top = @min(top_was, lines - height);
    if (cursor < top) top = cursor;
    var body = if (top + height < lines) height - 1 else height;
    if (cursor >= top + body) {
        top = cursor + 2 - height;
        if (top + height >= lines) {
            top = lines - height;
            body = height;
        } else body = height - 1;
    }
    return .{ .top = top, .body = body };
}

/// Fills `cells`, rows of `cols` columns, with the list. The caller leaves out the rows that
/// are not the list's: the footer's and the status row's.
/// INVARIANT: BOX-14 AC40. Nothing is drawn outside `cells`.
pub fn draw(alloc: std.mem.Allocator, cells: []Cell, cols: usize, model: Model, state: *State) void {
    const text_look = look.of(.text);
    @memset(cells, look.blank);
    if (cols == 0 or cells.len < cols) return;
    const rows = cells.len / cols;
    put(cells, cols, 0, 1, model.title, look.of(.title), cols);
    // The right of the first line gives way whole when the two do not fit: the name is never cut for it.
    const right_w = row_zig.cols(model.title_right);
    if (right_w > 0 and 1 + row_zig.cols(model.title) + 2 + right_w + 1 <= cols) put(cells, cols, 0, cols - 1 - right_w, model.title_right, text_look, cols);
    for (0..cols) |col| put(cells, cols, 1, col, rule, look.of(.rule), cols);
    var y: usize = 2;
    if (state.finding or state.filter_len > 0) {
        var buf: [80]u8 = undefined;
        const text = std.fmt.bufPrint(&buf, "{s}{s}{s}", .{ find_label, state.typed(), if (state.finding) "_" else "" }) catch find_label;
        put(cells, cols, 2, 1, text, text_look, cols);
        y = 4;
    }
    if (rows <= y) return;
    const shown = refs(alloc, model, state.typed());
    if (shown.len == 0) {
        put(cells, cols, y, 1, if (state.filter_len > 0) nothing else model.empty, text_look, cols);
        return;
    }
    settle(model, state, shown);

    // The lines of rows: each section's name, its rows, and a blank line between sections.
    const lines = alloc.alloc(Line, shown.len + 2 * model.sections.len) catch return;
    var n: usize = 0;
    var cursor_line: usize = 0;
    var last: ?usize = null;
    for (shown, 0..) |ref, i| {
        if (last == null or last.? != ref.section) {
            if (last != null) {
                lines[n] = .blank;
                n += 1;
            }
            if (model.sections[ref.section].name.len > 0) {
                lines[n] = .{ .name = ref.section };
                n += 1;
            }
            last = ref.section;
        }
        if (i == state.at) cursor_line = n;
        lines[n] = .{ .row = i };
        n += 1;
    }

    // Rows that arrived above the cursor move the list, not the cursor's place on screen.
    var top = state.top;
    if (!state.moved) {
        if (state.line) |was| {
            if (cursor_line > was) top += cursor_line - was else top -|= was - cursor_line;
        }
    }
    if (state.at == 0) top = 0;
    const win = window(top, cursor_line, n, rows - y);
    state.top = win.top;
    state.line = cursor_line;
    state.moved = false;

    var who_w: usize = 0;
    var kind_w: usize = 0;
    var what_w: usize = 0;
    var when_w: usize = 0;
    var tail_w: usize = 0;
    for (shown) |ref| {
        const row = rowOf(model, ref);
        // A row that is a name alone has nothing beside it to line up, and moves no column.
        if (row.kind.len + row.what.len + row.when.len + row.tail.len > 0) who_w = @max(who_w, row_zig.cols(row.who));
        kind_w = @max(kind_w, row_zig.cols(row.kind));
        what_w = @max(what_w, row_zig.cols(row.what));
        when_w = @max(when_w, row_zig.cols(row.when));
        tail_w = @max(tail_w, row_zig.cols(row.tail));
    }
    const kind_at = 3 + who_w + 3;
    const what_at = kind_at + if (kind_w > 0) kind_w + 2 else 0;
    const after = (if (when_w > 0) 2 + when_w else 0) + (if (tail_w > 0) 3 + tail_w else 0);
    what_w = @min(@min(what_w, model.what_most), cols -| (what_at + after));
    const when_at = what_at + what_w + 2;
    const tail_at = when_at + when_w + 3;

    for (lines[win.top..][0..win.body], y..) |line, at| {
        switch (line) {
            .blank => {},
            .name => |s| put(cells, cols, at, 1, model.sections[s].name, look.of(model.sections[s].look), cols),
            .row => |i| {
                const row = rowOf(model, shown[i]);
                const attr = look.of(if (i == state.at) .here else if (row.quiet) .quiet else .text);
                put(cells, cols, at, 3, row.who, attr, cols);
                put(cells, cols, at, kind_at, row.kind, attr, cols);
                fit(cells, cols, at, what_at, row.what, attr, what_w);
                put(cells, cols, at, when_at, row.when, attr, cols);
                put(cells, cols, at, tail_at, row.tail, attr, cols);
                if (i == state.at) mark(cells[at * cols ..][0..cols], attr);
            },
        }
    }
    if (win.top + win.body < n) put(cells, cols, y + win.body, 1, more, look.of(.frame), cols);
}

// ---- tests

const t = std.testing;

fn thread(who: []const u8, kind: []const u8, what: []const u8, when: []const u8) Row {
    var handle = who;
    if (std.mem.indexOfScalar(u8, who, ' ')) |space| handle = who[0..space];
    return .{ .id = Id.of(.thread, who, 0), .who = who, .kind = kind, .what = what, .when = when, .finds = .{ handle, what }, .can_pin = true, .can_open = true, .asks = std.mem.startsWith(u8, when, "asked") };
}

fn agent(name: []const u8, what: []const u8, when: []const u8, tail: []const u8) Row {
    var place = tail;
    if (std.mem.indexOfScalar(u8, tail, ' ')) |space| place = tail[0..space];
    return .{ .id = Id.of(.agent, name, 0), .who = name, .what = what, .when = when, .tail = tail, .finds = .{ name, place }, .name = name, .can_pin = true, .can_open = true };
}

const threads_model: Model = .{ .title = "threads", .empty = "no threads", .sections = &.{
    .{ .name = "\u{25c6} pinned", .rows = &.{thread("qa #4", "go", "Delete the stale test fixtures", "done 1m")} },
    .{ .name = "ready for you", .rows = &.{
        thread("docs #2", "ask", "Keep the old install page or redirect?", "asked 1h"),
        thread("reviewer #7", "go", "Merge PR 212 once CI is green", "asked 14m"),
        thread("dev #5", "ask", "Which key should the rate limit use?", "asked 9m"),
    } },
    .{ .name = "ruled, not done", .rows = &.{thread("dev.2 #9", "go", "Push the upload fix branch", "ruled 6m")} },
    .{ .name = "closed today", .rows = &.{thread("dev #1", "ask", "Token bucket or sliding window?", "done 2h")} },
} };

const agents_model: Model = .{ .title = "agents", .what_most = 48, .sections = &.{
    .{ .name = "ready for you", .rows = &.{
        agent("docs", "no session", "asked 1h", "docs-site"),
        agent("reviewer", "Review PR 212", "asked 14m", "looseleaf"),
        agent("dev.2", "Fix the flaky upload test", "ready 4m", "uploads"),
        agent("qa", "Run the upload suite", "paused 2m", "looseleaf"),
    } },
    .{ .name = "the rest", .rows = &.{
        agent("dev", "Add rate limiting to the API", "working 9m", "looseleaf"),
        agent("shop", "Compare three standing desks", "working 5m", "errands   here"),
    } },
    .{ .name = "no agent", .rows = &.{.{ .id = Id.of(.workspace, "scratch", 0), .who = "scratch", .finds = .{ "scratch", "" }, .can_open = true }} },
} };

/// The list as a window of `rows` by `cols` shows it, one line of text a row.
fn drawn(arena: *std.heap.ArenaAllocator, comptime rows: usize, comptime cols: usize, model: Model, state: *State) ![]const []const u8 {
    const alloc = arena.allocator();
    const cells = try alloc.alloc(Cell, rows * cols);
    draw(alloc, cells, cols, model, state);
    const out_lines = try alloc.alloc([]const u8, rows);
    for (out_lines, 0..) |*line, row| {
        const buf = try alloc.alloc(u8, cols * 4);
        line.* = screen_zig.cellsText(cells[row * cols ..][0..cols], buf);
    }
    return out_lines;
}

fn expectLines(want: []const []const u8, got: []const []const u8) !void {
    for (want, 0..) |line, i| try t.expectEqualStrings(line, if (i < got.len) got[i] else "(no such row)");
    for (got[want.len..]) |line| try t.expectEqualStrings("", line);
}

/// The footer as a window of `cols` columns shows it, without its first blank.
fn expectFooter(want: []const u8, comptime cols: usize, model: Model, state: *State) !void {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var parts: [footer_most][]const u8 = undefined;
    var row: [cols]Cell = @splat(.{});
    row_zig.entries(&row, 1, footer(arena.allocator(), model, state, &parts), .{});
    var buf: [cols * 4]u8 = undefined;
    const got = screen_zig.cellsText(&row, &buf);
    try t.expectEqualStrings(want, if (got.len > 0) got[1..] else got);
}

fn xs(comptime n: usize) []const u8 {
    var all: []const u8 = "";
    for (0..n) |_| all = all ++ "x";
    return all;
}

/// An agent's view's first line at 80 columns: its name, and its workspace ending a column from the edge.
const view_first = made: {
    var all: []const u8 = " qa";
    for (0..67) |_| all = all ++ " ";
    break :made all ++ "looseleaf";
};

const ruled80 = made: {
    var all: []const u8 = "";
    for (0..80) |_| all = all ++ rule;
    break :made all;
};

test "the threads list: a name, a rule, sections in order, a blank line between, the cursor on the first row" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var state: State = .{};
    try expectLines(&.{
        " threads",
        ruled80,
        " \u{25c6} pinned",
        " > qa #4         go   Delete the stale test fixtures          done 1m",
        "",
        " ready for you",
        "   docs #2       ask  Keep the old install page or redirect?  asked 1h",
        "   reviewer #7   go   Merge PR 212 once CI is green           asked 14m",
        "   dev #5        ask  Which key should the rate limit use?    asked 9m",
        "",
        " ruled, not done",
        "   dev.2 #9      go   Push the upload fix branch              ruled 6m",
        "",
        " closed today",
        "   dev #1        ask  Token bucket or sliding window?         done 2h",
    }, try drawn(&arena, 22, 80, threads_model, &state));
}

const view_model: Model = .{ .title = "qa", .title_right = "looseleaf", .can_find = false, .sections = &.{
    .{ .rows = &.{.{ .id = Id.of(.action, "go", 0), .who = "go to agent \u{2192}", .what = "Run the upload suite", .when = "paused 2m", .can_pin = true, .can_open = true }} },
    .{ .name = "ready for you", .rows = &.{
        .{ .id = Id.of(.thread, "qa#4", 0), .who = "#4", .kind = "go", .what = "Delete the stale test fixtures", .when = "asked 3h", .can_pin = true, .can_open = true, .asks = true },
    } },
    .{ .name = "ruled, not done", .rows = &.{} },
    .{ .name = "terminals", .rows = &.{.{ .id = Id.of(.terminal, "", 7), .who = "zsh \u{2192}", .can_open = true }} },
} };

test "an agent's view is the same list: its name and its place, the way in, then its threads in the list's columns" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var state: State = .{};
    try expectLines(&.{
        view_first,
        ruled80,
        " > go to agent \u{2192}       Run the upload suite            paused 2m",
        "",
        " ready for you",
        "   #4              go  Delete the stale test fixtures  asked 3h",
        "",
        " terminals",
        "   zsh \u{2192}",
    }, try drawn(&arena, 22, 80, view_model, &state));
    move(arena.allocator(), view_model, &state, 2);
    try t.expectEqual(Id.Tag.terminal, current(arena.allocator(), view_model, &state).?.id.tag);
    try expectFooter("↑↓ move   → open   ← back", 60, view_model, &state); // a shell: nothing to pin
    move(arena.allocator(), view_model, &state, -1);
    try expectFooter("↑↓ move   → open   ← back   k pin", 60, view_model, &state); // BOX-16 AC9: and no find
}

test "the right of the first line is drawn whole or not at all" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var state: State = .{};
    var model = view_model;
    model.title_right = "docs-site   no session";
    try t.expectEqualStrings(" qa   docs-site   no session", (try drawn(&arena, 6, 29, model, &state))[0]);
    try t.expectEqualStrings(" qa", (try drawn(&arena, 6, 27, model, &state))[0]);
}

test "the agents list is the same list with other rows" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var state: State = .{};
    try expectLines(&.{
        " agents",
        ruled80,
        " ready for you",
        " > docs       no session                    asked 1h     docs-site",
        "   reviewer   Review PR 212                 asked 14m    looseleaf",
        "   dev.2      Fix the flaky upload test     ready 4m     uploads",
        "   qa         Run the upload suite          paused 2m    looseleaf",
        "",
        " the rest",
        "   dev        Add rate limiting to the API  working 9m   looseleaf",
        "   shop       Compare three standing desks  working 5m   errands   here",
        "",
        " no agent",
        "   scratch",
    }, try drawn(&arena, 22, 80, agents_model, &state));
}

test "up and down move by rows, pass section names and blank lines, and stop at the ends" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    const alloc = arena.allocator();
    var state: State = .{};
    move(alloc, threads_model, &state, -1);
    try t.expectEqualStrings("qa #4", current(alloc, threads_model, &state).?.who);
    move(alloc, threads_model, &state, 1);
    try t.expectEqualStrings("docs #2", current(alloc, threads_model, &state).?.who);
    const lines = try drawn(&arena, 22, 80, threads_model, &state);
    try t.expectEqualStrings("   qa #4         go   Delete the stale test fixtures          done 1m", lines[3]);
    try t.expectEqualStrings(" > docs #2       ask  Keep the old install page or redirect?  asked 1h", lines[6]);
    for (0..9) |_| move(alloc, threads_model, &state, 1);
    try t.expectEqualStrings("dev #1", current(alloc, threads_model, &state).?.who);
}

test "a narrow window cuts the title short and keeps the state and the time" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var state: State = .{};
    const lines = try drawn(&arena, 22, 50, threads_model, &state);
    try t.expectEqualStrings(" > qa #4         go   Delete the stale…  done 1m", lines[3]);
    try t.expectEqualStrings("   reviewer #7   go   Merge PR 212 onc…  asked 14m", lines[7]);
    for (lines) |line| try t.expect(row_zig.cols(line) <= 50);
}

test "in a wide window the title stops growing, so the time sits beside it" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var state: State = .{};
    const lines = try drawn(&arena, 22, 200, threads_model, &state);
    try t.expectEqualStrings(" > qa #4         go   Delete the stale test fixtures          done 1m", lines[3]);
    const long: Model = .{ .title = "threads", .sections = &.{.{ .name = "ready for you", .rows = &.{thread("dev #1", "ask", comptime xs(70), "asked 1m")} }} };
    var other: State = .{};
    try t.expectEqualStrings(" > dev #1   ask  " ++ comptime xs(55) ++ cut_mark ++ "  asked 1m", (try drawn(&arena, 5, 200, long, &other))[3]);
}

test "find narrows as he types, keeps the sections, and a name typed whole selects its row" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    const alloc = arena.allocator();
    var state: State = .{};
    find(&state);
    typeIn(alloc, agents_model, &state, "dev");
    try expectLines(&.{
        " agents",
        ruled80,
        " find: dev_",
        "",
        " ready for you",
        "   dev.2   Fix the flaky upload test     ready 4m     uploads",
        "",
        " the rest",
        " > dev     Add rate limiting to the API  working 9m   looseleaf",
    }, try drawn(&arena, 22, 80, agents_model, &state));
    // By where it works, too; and a letter taken back widens it again.
    typeIn(alloc, agents_model, &state, "\x7f\x7f\x7flooseleaf");
    try t.expectEqualStrings("dev", current(alloc, agents_model, &state).?.who);
    try t.expectEqualStrings(" > dev        Add rate limiting to the API  working 9m   looseleaf", (try drawn(&arena, 22, 80, agents_model, &state))[9]);
    // Up and down still move while he types.
    move(alloc, agents_model, &state, -1);
    try t.expectEqualStrings("qa", current(alloc, agents_model, &state).?.who);
}

test "nothing matches is said as a section's name is, and left clears what was typed before it leaves" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    const alloc = arena.allocator();
    var state: State = .{};
    find(&state);
    typeIn(alloc, agents_model, &state, "zzz");
    try expectLines(&.{ " agents", ruled80, " find: zzz_", "", " nothing matches" }, try drawn(&arena, 22, 80, agents_model, &state));
    try t.expect(out(&state));
    try t.expectEqualStrings(" ready for you", (try drawn(&arena, 22, 80, agents_model, &state))[2]);
    try t.expect(!out(&state));
}

test "what was typed stays while he is inside a row, and the cursor is on that row when he is back" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    const alloc = arena.allocator();
    var state: State = .{};
    find(&state);
    typeIn(alloc, agents_model, &state, "loose");
    move(alloc, agents_model, &state, 1);
    enter(&state);
    wentIn(alloc, agents_model, &state);
    const lines = try drawn(&arena, 22, 80, agents_model, &state);
    try t.expectEqualStrings(" find: loose", lines[2]);
    try t.expectEqualStrings(" > qa         Run the upload suite          paused 2m    looseleaf", lines[6]);
    try t.expect(out(&state)); // the filter first
    try t.expect(!out(&state)); // then the list
}

test "the footer names the keys that work on the row under the cursor, and no word of it is cut" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    const alloc = arena.allocator();
    var state: State = .{};
    var pinned = thread("dev #1", "ask", "Which?", "asked 2h");
    pinned.pinned = true;
    var closed = thread("dev #2", "ask", "Why?", "done 2h");
    closed.can_pin = false;
    const model: Model = .{ .title = "threads", .sections = &.{.{ .name = "all", .rows = &.{ pinned, closed } }} };
    try expectFooter("↑↓ move   → open   ← back   k unpin   / find", 60, model, &state); // AC5, AC10, AC17
    try expectFooter("↑↓ move   → open   ← back   k unpin", 45, model, &state); // AC16
    try expectFooter("↑↓ move   → open", 25, model, &state);
    move(alloc, model, &state, 1);
    try expectFooter("↑↓ move   → open   ← back   / find", 60, model, &state); // AC6
    find(&state);
    try expectFooter("type to find   ↑↓ move   → open   ← clear", 60, model, &state); // AC8, AC17
    typeIn(alloc, model, &state, "which");
    enter(&state); // into a row and back: still narrowed, and not typing
    try expectFooter("↑↓ move   → open   ← clear   k unpin   / find", 60, model, &state);
    find(&state);
    typeIn(alloc, model, &state, "zz");
    try expectFooter("type to find   ← clear", 60, model, &state);
    enter(&state);
    try expectFooter("← clear   / find", 60, model, &state);
    try t.expect(out(&state));
    try expectFooter("↑↓ move   → open   ← back   k unpin   / find", 60, model, &state);
}

test "BOX-22 AC6, AC7: a row whose agent can be started or restarted says so, after the pin's word and before find" {
    const rows = [_]Row{
        .{ .id = Id.of(.agent, "dev", 0), .who = "dev", .can_pin = true, .can_open = true, .session = .restart },
        .{ .id = Id.of(.agent, "docs", 0), .who = "docs", .can_pin = true, .can_open = true, .session = .start },
        .{ .id = Id.of(.workspace, "scratch", 0), .who = "scratch", .can_open = true },
    };
    const model: Model = .{ .title = "agents", .sections = &.{.{ .rows = &rows }} };
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var state: State = .{};
    try expectFooter("\u{2191}\u{2193} move   \u{2192} open   \u{2190} back   k pin   s restart   / find", 60, model, &state);
    move(arena.allocator(), model, &state, 1);
    try expectFooter("\u{2191}\u{2193} move   \u{2192} open   \u{2190} back   k pin   s start   / find", 60, model, &state);
    move(arena.allocator(), model, &state, 1);
    try expectFooter("\u{2191}\u{2193} move   \u{2192} open   \u{2190} back   / find", 60, model, &state);
}

test "an empty list says so, and a section with no rows is not shown" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var state: State = .{};
    const none: Model = .{ .title = "threads", .empty = "no threads", .sections = &.{.{ .name = "ready for you", .rows = &.{} }} };
    try expectLines(&.{ " threads", ruled80, " no threads" }, try drawn(&arena, 22, 80, none, &state));
    try expectFooter("← back", 60, none, &state); // BOX-16 AC7
    try t.expect(!canFind(none, &state));
    const some: Model = .{ .title = "threads", .sections = &.{
        .{ .name = "ready for you", .rows = &.{} },
        .{ .name = "closed today", .rows = &.{thread("dev #1", "ask", "Which?", "done 2h")} },
    } };
    try expectLines(&.{ " threads", ruled80, " closed today", " > dev #1   ask  Which?  done 2h" }, try drawn(&arena, 22, 80, some, &state));
    try expectFooter("↑↓ move   → open   ← back   k pin   / find", 60, some, &state);
}

fn numbered(alloc: std.mem.Allocator, comptime n: usize) ![]Row {
    const rows = try alloc.alloc(Row, n);
    for (rows, 1..) |*row, i| {
        const who = try std.fmt.allocPrint(alloc, "dev #{d}", .{i});
        row.* = thread(who, "ask", "Which?", "asked 1m");
    }
    return rows;
}

test "a long list moves only as far as it must, says more below, and draws nothing past its last line" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    const alloc = arena.allocator();
    const long: Model = .{ .title = "threads", .sections = &.{.{ .name = "ready for you", .rows = try numbered(alloc, 12) }} };
    var state: State = .{};
    // Eight lines: the name, the rule, and six of the list's own.
    try expectLines(&.{
        " threads",
        ruled80,
        " ready for you",
        " > dev #1    ask  Which?  asked 1m",
        "   dev #2    ask  Which?  asked 1m",
        "   dev #3    ask  Which?  asked 1m",
        "   dev #4    ask  Which?  asked 1m",
        " more below",
    }, try drawn(&arena, 8, 80, long, &state));
    for (0..3) |_| move(alloc, long, &state, 1);
    try t.expectEqualStrings(" > dev #4    ask  Which?  asked 1m", (try drawn(&arena, 8, 80, long, &state))[6]);
    move(alloc, long, &state, 1); // one past the last on screen: the list moves one line
    try expectLines(&.{
        " threads",
        ruled80,
        "   dev #1    ask  Which?  asked 1m",
        "   dev #2    ask  Which?  asked 1m",
        "   dev #3    ask  Which?  asked 1m",
        "   dev #4    ask  Which?  asked 1m",
        " > dev #5    ask  Which?  asked 1m",
        " more below",
    }, try drawn(&arena, 8, 80, long, &state));
    move(alloc, long, &state, -1); // back up inside what is on screen: nothing moves
    try t.expectEqualStrings(" > dev #4    ask  Which?  asked 1m", (try drawn(&arena, 8, 80, long, &state))[5]);
    for (0..20) |_| move(alloc, long, &state, 1);
    try expectLines(&.{
        " threads",
        ruled80,
        "   dev #7    ask  Which?  asked 1m",
        "   dev #8    ask  Which?  asked 1m",
        "   dev #9    ask  Which?  asked 1m",
        "   dev #10   ask  Which?  asked 1m",
        "   dev #11   ask  Which?  asked 1m",
        " > dev #12   ask  Which?  asked 1m",
    }, try drawn(&arena, 8, 80, long, &state));
    for (0..20) |_| move(alloc, long, &state, -1); // the first row brings its section's name back
    try t.expectEqualStrings(" ready for you", (try drawn(&arena, 8, 80, long, &state))[2]);
}

test "the cursor stays on the same thing when rows move, and takes the row at its place when its own has gone" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    const alloc = arena.allocator();
    const before: Model = .{ .title = "threads", .sections = &.{.{ .name = "ready for you", .rows = &.{
        thread("dev #1", "ask", "One?", "asked 3m"), thread("dev #2", "ask", "Two?", "asked 2m"), thread("dev #3", "ask", "Three?", "asked 1m"),
    } }} };
    var state: State = .{};
    move(alloc, before, &state, 1);
    // He pins it: it is in another section, above, and the cursor went with it.
    const pinned: Model = .{ .title = "threads", .sections = &.{
        .{ .name = "\u{25c6} pinned", .rows = &.{thread("dev #2", "ask", "Two?", "asked 2m")} },
        .{ .name = "ready for you", .rows = &.{ thread("dev #1", "ask", "One?", "asked 3m"), thread("dev #3", "ask", "Three?", "asked 1m") } },
    } };
    try t.expectEqualStrings("dev #2", current(alloc, pinned, &state).?.who);
    // It closes and is gone from the list: the cursor is on the row now at its place.
    const gone: Model = .{ .title = "threads", .sections = &.{.{ .name = "ready for you", .rows = &.{ thread("dev #1", "ask", "One?", "asked 3m"), thread("dev #3", "ask", "Three?", "asked 1m") } }} };
    try t.expectEqualStrings("dev #1", current(alloc, gone, &state).?.who);
}

test "back from a thread he ruled, the cursor is on the next that asks, and with none on the first row" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    const alloc = arena.allocator();
    const asking: Model = .{ .title = "threads", .sections = &.{.{ .name = "ready for you", .rows = &.{
        thread("dev #1", "ask", "One?", "asked 3m"), thread("dev #2", "ask", "Two?", "asked 2m"), thread("dev #3", "ask", "Three?", "asked 1m"),
    } }} };
    var state: State = .{};
    move(alloc, asking, &state, 1);
    wentIn(alloc, asking, &state); // he went into #2 and is back: on it, as long as it asks
    try t.expectEqualStrings("dev #2", current(alloc, asking, &state).?.who);
    // The store says it was ruled, some time later: the row that took its place.
    const ruled: Model = .{ .title = "threads", .sections = &.{
        .{ .name = "ready for you", .rows = &.{ thread("dev #1", "ask", "One?", "asked 3m"), thread("dev #3", "ask", "Three?", "asked 1m") } },
        .{ .name = "ruled, not done", .rows = &.{thread("dev #2", "ask", "Two?", "ruled 0m")} },
    } };
    try t.expectEqualStrings("dev #3", current(alloc, ruled, &state).?.who);
    // And the same from the last one that asks: the list's first row.
    wentIn(alloc, ruled, &state);
    const last: Model = .{ .title = "threads", .sections = &.{
        .{ .name = "ready for you", .rows = &.{thread("dev #1", "ask", "One?", "asked 3m")} },
        .{ .name = "ruled, not done", .rows = &.{ thread("dev #2", "ask", "Two?", "ruled 1m"), thread("dev #3", "ask", "Three?", "ruled 0m") } },
    } };
    try t.expectEqualStrings("dev #1", current(alloc, last, &state).?.who);
    // Once he has moved, a row he was in is a row like any other: the cursor follows it.
    var moved: State = .{};
    move(alloc, asking, &moved, 1);
    wentIn(alloc, asking, &moved);
    move(alloc, asking, &moved, 1);
    move(alloc, asking, &moved, -1);
    try t.expectEqualStrings("dev #2", current(alloc, ruled, &moved).?.who);
}

test "the cursor stays on an agent by its name when its terminal is another agent's now" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    const alloc = arena.allocator();
    const before: Model = .{ .title = "agents", .sections = &.{.{ .name = "the rest", .rows = &.{
        .{ .id = Id.of(.agent, "qa", 3), .who = "qa" },
        .{ .id = Id.of(.agent, "dev", 7), .who = "dev" },
    } }} };
    const after: Model = .{ .title = "agents", .sections = &.{.{ .name = "the rest", .rows = &.{
        .{ .id = Id.of(.agent, "qa", 7), .who = "qa" },
        .{ .id = Id.of(.agent, "dev", 9), .who = "dev" },
    } }} };
    var state: State = .{};
    move(alloc, before, &state, 1);
    try t.expectEqualStrings("dev", current(alloc, before, &state).?.who);
    try t.expectEqualStrings("dev", current(alloc, after, &state).?.who);
}

test "a list nobody has touched is on its first row, whatever rows arrive above it" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    const alloc = arena.allocator();
    // The agents list before the store has answered: only what the host knows by itself.
    const early: Model = .{ .title = "agents", .sections = &.{.{ .name = "no agent", .rows = &.{.{ .id = Id.of(.workspace, "scratch", 0), .who = "scratch" }} }} };
    var state: State = .{};
    try t.expectEqualStrings("scratch", current(alloc, early, &state).?.who);
    try t.expectEqualStrings("docs", current(alloc, agents_model, &state).?.who); // AC24
    // Once he has acted on a row, the cursor is on that thing (AC26).
    var held: State = .{};
    _ = current(alloc, early, &held);
    acted(&held);
    try t.expectEqualStrings("scratch", current(alloc, agents_model, &held).?.who);
}

test "rows that arrive above the cursor do not move it on the screen" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    const alloc = arena.allocator();
    const rows = try numbered(alloc, 12);
    const long: Model = .{ .title = "threads", .sections = &.{.{ .name = "ready for you", .rows = rows[2..] }} };
    var state: State = .{};
    for (0..6) |_| move(alloc, long, &state, 1);
    const was = try drawn(&arena, 8, 80, long, &state);
    try t.expectEqualStrings(" > dev #9    ask  Which?  asked 1m", was[6]);
    const more_rows: Model = .{ .title = "threads", .sections = &.{.{ .name = "ready for you", .rows = rows }} };
    try t.expectEqualStrings(" > dev #9    ask  Which?  asked 1m", (try drawn(&arena, 8, 80, more_rows, &state))[6]);
}

test "an agent the store has just named is the row its terminal was" {
    const unnamed = Id.of(.agent, "", 7);
    try t.expect(unnamed.same(Id.of(.agent, "dev", 7)));
    try t.expect(!unnamed.same(Id.of(.agent, "", 8)));
    try t.expect(!Id.of(.agent, "", 0).same(Id.of(.agent, "", 0)));
    try t.expect(!Id.of(.thread, "dev#1", 0).same(Id.of(.agent, "dev#1", 0)));
}

test "BOX-19 AC11 to AC17: the looks of a list, and one look for the row the cursor is on" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var old = thread("docs #1", "go", "Publish the page", "done 2h");
    old.quiet = true;
    const model: Model = .{ .title = "threads", .title_right = "right", .sections = &.{
        .{ .name = "ready for you", .look = .ready, .rows = &.{thread("dev #5", "ask", "Which key", "asked 9m")} },
        .{ .name = "closed today", .rows = &.{old} },
    } };
    var cells: [9 * 80]Cell = undefined;
    var buf: [80]look.Look = undefined;
    var s: State = .{};
    draw(arena.allocator(), &cells, 80, model, &s);
    const want = [_][]const look.Look{ &.{ .title, .text }, &.{.rule}, &.{.ready}, &.{.here}, &.{}, &.{.frame}, &.{.quiet} };
    for (want, 0..) |line, row| try t.expectEqualSlices(look.Look, line, look.seen(cells[row * 80 ..][0..80], &buf));
    // The blanks between its parts too, from the mark to the end of its text and no further.
    var text: [320]u8 = undefined;
    const end = row_zig.cols(screen_zig.cellsText(cells[3 * 80 ..][0..80], &text));
    for (cells[3 * 80 ..][0..80], 0..) |cell, col| try t.expectEqual(@as(look.Look, if (col > 0 and col < end) .here else .text), cell.attr.look);
    move(arena.allocator(), model, &s, 1); // a closed row under the cursor has that look, and no other
    draw(arena.allocator(), &cells, 80, model, &s);
    try t.expectEqualSlices(look.Look, &.{.here}, look.seen(cells[6 * 80 ..][0..80], &buf));
}
