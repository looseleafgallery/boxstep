//! A line to type on: a label, what was typed, a cursor in it, and the keys that end it. It takes
//! the rows it needs, upward from the last. It does not know what it is for.
const std = @import("std");
const screen_zig = @import("screen.zig");
const Cell = screen_zig.Cell;
const row_zig = @import("row.zig");
const look = @import("look.zig");
const width = @import("width.zig");
const wrap = @import("wrap.zig");

/// The most bytes a line holds.
pub const longest = 4000;
/// The blanks between a line and its keys, when both are on one row.
const apart = 8;

pub const State = struct {
    buf: [longest]u8 = undefined,
    len: usize = 0,
    /// Where the next character goes.
    /// INVARIANT: never inside a character.
    at: usize = 0,
    /// The bytes that have come of a character that is not whole yet.
    part: [4]u8 = undefined,
    part_len: u8 = 0,

    pub fn typed(self: *const State) []const u8 {
        return self.buf[0..self.len];
    }

    /// Whether there is anything on it but blanks.
    pub fn blank(self: *const State) bool {
        return std.mem.trim(u8, self.typed(), " ").len == 0;
    }

    pub fn left(self: *State) void {
        while (self.at > 0) {
            self.at -= 1;
            if (self.buf[self.at] & 0xc0 != 0x80) return;
        }
    }

    pub fn right(self: *State) void {
        if (self.at == self.len) return;
        self.at += 1;
        while (self.at < self.len and self.buf[self.at] & 0xc0 == 0x80) self.at += 1;
    }

    /// Takes the character before the cursor off the line.
    fn rubOut(self: *State) void {
        const end = self.at;
        self.left();
        std.mem.copyForwards(u8, self.buf[self.at..], self.buf[end..self.len]);
        self.len -= end - self.at;
    }

    /// What was typed or pasted, a byte or many at a time. A line is one line: a break or a tab in
    /// it is a blank. INVARIANT: no control or format character is ever on it: it is typed into a
    /// terminal, where one can act as a key.
    pub fn typeIn(self: *State, bytes: []const u8) void {
        for (bytes) |byte| {
            if (byte == 0x7f or byte == 0x08) {
                self.part_len = 0;
                self.rubOut();
                continue;
            }
            if (byte & 0xc0 != 0x80) self.part_len = 0; // the start of a character
            if (self.part_len == self.part.len) continue;
            self.part[self.part_len] = byte;
            self.part_len += 1;
            const whole = std.unicode.utf8ByteSequenceLength(self.part[0]) catch {
                self.part_len = 0;
                continue;
            };
            if (self.part_len < whole) continue;
            const char = std.unicode.utf8Decode(self.part[0..whole]) catch 0;
            self.part_len = 0;
            if (char == '\r' or char == '\n' or char == '\t') self.put(" ") else if (width.shows(char)) self.put(self.part[0..whole]);
        }
    }

    fn put(self: *State, char: []const u8) void {
        if (self.len + char.len > self.buf.len) return;
        std.mem.copyBackwards(u8, self.buf[self.at + char.len ..][0 .. self.len - self.at], self.buf[self.at..self.len]);
        @memcpy(self.buf[self.at..][0..char.len], char);
        self.at += char.len;
        self.len += char.len;
    }
};

pub const Model = struct {
    label: []const u8,
    /// How much of the label, from its start, is said: the rest of it is keys. Null for all.
    said: ?usize = null,
    /// Null for a line that only asks for a key.
    state: ?*const State = null,
    keys: []const []const u8,
};

pub const Cursor = struct { row: usize, col: usize };

/// How a line lies in a window: the rows it takes, and what is on them.
pub const Laid = struct {
    text: []const u8,
    lines: []const wrap.Range,
    /// The first of `lines` that is shown, when there is no room for them all.
    first: usize = 0,
    /// How many of them are shown.
    shown: usize,
    /// The keys are on a row of their own under it.
    under: bool,
    cursor: ?struct { line: usize, col: usize } = null,

    pub fn rows(self: Laid) usize {
        return self.shown + @intFromBool(self.under);
    }
};

/// Lays the line out in `cols` columns and at most `most` rows.
pub fn lay(alloc: std.mem.Allocator, model: Model, cols: usize, most: usize) Laid {
    const typed: []const u8 = if (model.state) |state| state.typed() else "";
    const text = std.mem.concat(alloc, u8, &.{ model.label, typed }) catch model.label;
    var keys_w: usize = 0;
    for (model.keys, 0..) |key, i| keys_w += row_zig.cols(key) + @as(usize, if (i > 0) row_zig.between else 0);
    // A blank before it, the cursor's own column, and a blank at the edge.
    const one_row = 1 + row_zig.cols(text) + 1 + apart + keys_w + 1 <= cols;
    const lines = wrap.paragraph(alloc, text, if (one_row) cols else @max(cols -| 2, 1));
    var laid: Laid = .{ .text = text, .lines = lines, .shown = lines.len, .under = !one_row };
    if (model.state) |state| {
        const at = model.label.len + state.at;
        var line = lines.len - 1;
        while (line > 0 and lines[line].from > at) line -= 1;
        laid.cursor = .{ .line = line, .col = row_zig.cols(text[lines[line].from..at]) };
    }
    const room = @max(most -| @intFromBool(laid.under), 1);
    if (laid.shown > room) {
        laid.shown = room;
        const line = if (laid.cursor) |cursor| cursor.line else 0;
        laid.first = @min(line -| (room - 1), lines.len - room);
    }
    return laid;
}

/// Draws a line laid out by `lay` on the last of the rows in `cells`. Returns where the cursor is.
pub fn draw(cells: []Cell, cols: usize, model: Model, laid: Laid) ?Cursor {
    const rows = if (cols == 0) 0 else cells.len / cols;
    if (rows < laid.rows()) return null;
    const top = rows - laid.rows();
    @memset(cells[top * cols ..], look.blank);
    const keys = look.of(.keys);
    const said = model.said orelse laid.text.len;
    var end: usize = 1;
    for (laid.lines[laid.first..][0..laid.shown], top..) |line, row| {
        const split = std.math.clamp(said, line.from, line.to);
        end = row_zig.put(cells[row * cols ..][0..cols], 1, laid.text[line.from..split], look.of(.title), cols);
        end = row_zig.put(cells[row * cols ..][0..cols], end, laid.text[split..line.to], keys, cols);
    }
    const last = cells[(rows - 1) * cols ..][0..cols];
    if (laid.under) row_zig.entries(last, 1, model.keys, keys) else row_zig.entries(last, end + 1 + apart, model.keys, keys);
    const cursor = laid.cursor orelse return null;
    if (cursor.line < laid.first or cursor.line >= laid.first + laid.shown) return null;
    return .{ .row = top + cursor.line - laid.first, .col = @min(1 + cursor.col, cols - 1) };
}

// ---- tests

const t = std.testing;

fn drawn(arena: *std.heap.ArenaAllocator, comptime rows: usize, comptime cols: usize, model: Model) !struct { []const []const u8, ?Cursor } {
    const alloc = arena.allocator();
    const cells = try alloc.alloc(Cell, rows * cols);
    @memset(cells, Cell{});
    const cursor = draw(cells, cols, model, lay(alloc, model, cols, rows));
    const out = try alloc.alloc([]const u8, rows);
    for (out, 0..) |*line, row| line.* = screen_zig.cellsText(cells[row * cols ..][0..cols], try alloc.alloc(u8, cols * 4));
    return .{ out, cursor };
}

test "typing, left and right, and rubbing out, by whole characters" {
    var s: State = .{};
    s.typeIn("caf\xc3");
    try t.expectEqualStrings("caf", s.typed()); // the rest of the character has not come
    s.typeIn("\xa9s");
    try t.expectEqualStrings("café", s.typed()[0..5]);
    s.left();
    s.left();
    s.typeIn("-");
    try t.expectEqualStrings("caf-és", s.typed());
    s.right();
    s.typeIn("\x7f");
    try t.expectEqualStrings("caf-s", s.typed());
    for (0..9) |_| s.left();
    s.typeIn("\x7f"); // nothing before it
    try t.expectEqualStrings("caf-s", s.typed());
    for (0..9) |_| s.right();
    try t.expectEqual(s.len, s.at);
}

test "no control or format character is ever on the line, and a break in what is pasted is a blank" {
    var s: State = .{};
    s.typeIn("a\r\nb\tc\x03\x1bd\xe2\x80\xaee\xe2\x81\xa6f\xff\xc3g");
    try t.expectEqualStrings("a  b cdefg", s.typed());
    s = .{};
    try t.expect(s.blank());
    s.typeIn("  ");
    try t.expect(s.blank());
}

test "a line is full at its size, and what does not fit is not cut through" {
    var s: State = .{};
    for (0..longest - 1) |_| s.typeIn("a");
    s.typeIn("é");
    try t.expectEqual(longest - 1, s.len);
    s.typeIn("b");
    try t.expectEqual(longest, s.len);
}

test "BOX-15 AC14, AC19: beside its keys while it fits, then wrapped with the keys on a row under it" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var s: State = .{};
    const model: Model = .{ .label = "dev #5:  ", .state = &s, .keys = &.{ "enter send", "↑ back" } };
    const empty, const start = try drawn(&arena, 5, 80, model);
    try t.expectEqualStrings(" dev #5:           enter send   ↑ back", empty[4]);
    try t.expectEqual(Cursor{ .row = 4, .col = 10 }, start.?);
    s.typeIn("b");
    try t.expectEqualStrings(" dev #5:  b         enter send   ↑ back", (try drawn(&arena, 5, 80, model))[0][4]);
    s.typeIn(", but cap it per token too so one noisy integration cannot use the whole account limit, and tell me how you would test that before you build it");
    const long, const end = try drawn(&arena, 5, 80, model);
    try t.expectEqualDeep(@as([]const []const u8, &.{
        "",
        " dev #5:  b, but cap it per token too so one noisy integration cannot use the",
        " whole account limit, and tell me how you would test that before you build it",
        " enter send   ↑ back",
    }), long[1..]);
    try t.expectEqual(Cursor{ .row = 3, .col = 77 }, end.?);
    for (0..3) |_| s.left();
    try t.expectEqual(Cursor{ .row = 3, .col = 74 }, (try drawn(&arena, 5, 80, model))[1].?);
}

test "a line with more rows than there is room for shows those round the cursor" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var s: State = .{};
    s.typeIn("one two three four five six seven");
    const model: Model = .{ .label = "", .state = &s, .keys = &.{"↑ back"} };
    const at_end, _ = try drawn(&arena, 3, 12, model);
    try t.expectEqualDeep(@as([]const []const u8, &.{ " five six", " seven", " ↑ back" }), at_end);
    for (0..40) |_| s.left();
    const at_start, const cursor = try drawn(&arena, 3, 12, model);
    try t.expectEqualDeep(@as([]const []const u8, &.{ " one two", " three four", " ↑ back" }), at_start);
    try t.expectEqual(Cursor{ .row = 0, .col = 1 }, cursor.?);
}
