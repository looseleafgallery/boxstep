//! A box in the middle of the screen that asks him to choose between two things. It is for what
//! can't be undone, and it does not know what that is.
const std = @import("std");
const screen_zig = @import("screen.zig");
const Cell = screen_zig.Cell;
const row_zig = @import("row.zig");
const look = @import("look.zig");

const how = "\u{2190}\u{2192} choose   enter select";
const margin = 2;

pub const Model = struct {
    says: []const []const u8,
    /// INVARIANT: the first is the one that changes nothing: it is the one the box opens on.
    buttons: [2][]const u8,
};

pub const State = struct { chosen: u1 = 0 };

/// What a key did: nothing, or the button that was selected.
pub fn key(state: *State, bytes: []const u8) ?u1 {
    const turns = [_][]const u8{ "\x1b[C", "\x1bOC", "\x1b[D", "\x1bOD", "\t" };
    for (turns) |turn| {
        if (std.mem.eql(u8, bytes, turn)) state.chosen = 1 - state.chosen;
    }
    if (std.mem.eql(u8, bytes, "\x1b")) return 0;
    return if (std.mem.eql(u8, bytes, "\r")) state.chosen else null;
}

/// Draws the box over what is in `cells`, rows of `cols` columns.
pub fn draw(cells: []Cell, cols: usize, model: Model, state: State) void {
    if (cols == 0) return;
    const rows = cells.len / cols;
    const frame = look.of(.frame);
    var wide = row_zig.cols(how);
    for (model.says) |line| wide = @max(wide, row_zig.cols(line));
    wide = @max(wide, row_zig.cols(model.buttons[0]) + row_zig.cols(model.buttons[1]) + 12);
    const w = @min(wide + 2 * margin + 2, cols);
    const h = model.says.len + 7;
    const left = (cols - w) / 2;
    const top = (rows -| h) / 2;
    for (0..@min(h, rows)) |y| {
        const row = cells[(top + y) * cols ..][left..][0..w];
        @memset(row, look.blank);
        const edge = y == 0 or y == h - 1;
        if (edge) for (1..w - 1) |x| {
            _ = row_zig.put(row, x, "\u{2500}", frame, 1);
        };
        _ = row_zig.put(row, 0, if (y == 0) "\u{250c}" else if (edge) "\u{2514}" else "\u{2502}", frame, 1);
        _ = row_zig.put(row, w - 1, if (y == 0) "\u{2510}" else if (edge) "\u{2518}" else "\u{2502}", frame, 1);
        const inside = row[1..w -| 1];
        if (y >= 2 and y < 2 + model.says.len) _ = row_zig.put(inside, margin, model.says[y - 2], look.of(if (y == 2) .title else .text), cols);
        if (y == h - 2) _ = row_zig.put(inside, margin, how, look.of(.keys), cols);
        if (y == h - 4) {
            var at: usize = margin;
            for (model.buttons, 0..) |name, i| {
                const on = state.chosen == i;
                const attr = look.of(if (on) .here else .text);
                at = row_zig.put(inside, at, if (on) "[ " else "  ", attr, cols);
                at = row_zig.put(inside, at, name, attr, cols);
                at = row_zig.put(inside, at, if (on) " ]" else "  ", attr, cols) + 4;
            }
        }
    }
}

const t = std.testing;

fn drawn(comptime rows: usize, comptime cols: usize, state: State, buf: *[rows][cols * 4]u8) [rows][]const u8 {
    var cells: [rows * cols]Cell = @splat(.{ .char = '.' });
    draw(&cells, cols, .{ .says = &.{ "drop qa #4?", "without a ruling" }, .buttons = .{ "back", "drop" } }, state);
    var out: [rows][]const u8 = undefined;
    for (&out, 0..) |*line, row| line.* = screen_zig.cellsText(cells[row * cols ..][0..cols], &buf[row]);
    return out;
}

test "BOX-15 AC29, AC30: the box as drawn, whole at 60 by 12, with the card round it" {
    var buf: [11][240]u8 = undefined; // a window of 12 rows, the last the status row's
    const side: *const [15]u8 = &@as([15]u8, @splat('.'));
    const got = drawn(11, 60, .{}, &buf);
    const want = [_][]const u8{
        "┌────────────────────────────┐",
        "│                            │",
        "│  drop qa #4?               │",
        "│  without a ruling          │",
        "│                            │",
        "│  [ back ]      drop        │",
        "│                            │",
        "│  ←→ choose   enter select  │",
        "└────────────────────────────┘",
    };
    try t.expect(std.mem.indexOfNone(u8, got[0], ".") == null and std.mem.indexOfNone(u8, got[10], ".") == null);
    for (want, got[1..10]) |line, row| {
        try t.expectEqualStrings(side ++ "", row[0..15]);
        try t.expectEqualStrings(line, row[15 .. row.len - 15]);
    }
    try t.expect(std.mem.indexOf(u8, drawn(11, 60, .{ .chosen = 1 }, &buf)[6], "│    back      [ drop ]      │") != null);
    _ = drawn(4, 12, .{}, @ptrCast(&buf)); // a window too small for it
}

test "AC30: it opens on back; left, right and tab choose, enter selects, escape is back, and nothing else does anything" {
    var s: State = .{};
    for ([_][]const u8{ "d", "y", " ", "\x1b[A", "\x1b[B", "k" }) |bytes| try t.expect(key(&s, bytes) == null and s.chosen == 0);
    try t.expectEqual(@as(?u1, 0), key(&s, "\r"));
    for ([_][]const u8{ "\x1b[C", "\t", "\x1b[D" }, [_]u1{ 1, 0, 1 }) |bytes, now| {
        try t.expect(key(&s, bytes) == null);
        try t.expectEqual(now, s.chosen);
    }
    try t.expectEqual(@as(?u1, 0), key(&s, "\x1b"));
    try t.expectEqual(@as(?u1, 1), key(&s, "\r"));
}

test "BOX-19 AC3, AC15, AC16: the look of each part of the box, and none for danger" {
    var cells: [11 * 60]Cell = undefined;
    var buf: [60]look.Look = undefined;
    for ([_]u1{ 0, 1 }) |chosen| {
        draw(&cells, 60, .{ .says = &.{ "drop qa #4?", "without a ruling" }, .buttons = .{ "back", "drop" } }, .{ .chosen = chosen });
        const want = [_][]const look.Look{
            &.{.frame},                                                                                  &.{.frame}, &.{ .frame, .title, .frame }, &.{ .frame, .text, .frame }, &.{.frame},
            if (chosen == 0) &.{ .frame, .here, .text, .frame } else &.{ .frame, .text, .here, .frame }, &.{.frame}, &.{ .frame, .keys, .frame },  &.{.frame},
        };
        for (want, 1..) |line, row| try t.expectEqualSlices(look.Look, line, look.seen(cells[row * 60 ..][15..45], &buf));
    }
}
