//! The keys page: every key that works from anywhere, in the footer's words.
const std = @import("std");
const screen_zig = @import("screen.zig");
const Cell = screen_zig.Cell;
const keys = @import("keys.zig");
const row_zig = @import("row.zig");
const look = @import("look.zig");

const rule = "\u{2500}"; // ─
const back = "\u{2190} back"; // ← back
/// The column the second column of keys starts at.
const second = 16;

fn put(cells: []Cell, cols: usize, row: usize, col: usize, text: []const u8, which: look.Look) void {
    if ((row + 1) * cols > cells.len) return;
    _ = row_zig.put(cells[row * cols ..][0..cols], col, text, look.of(which), cols);
}

/// Fills `cells`, rows of `cols` columns, with the page. Its footer is on the last row, which is
/// the one directly above the status row.
pub fn draw(cells: []Cell, cols: usize) void {
    @memset(cells, look.blank);
    if (cols == 0 or cells.len < cols) return;
    const rows = cells.len / cols;
    put(cells, cols, 0, 1, "keys", .title);
    for (0..cols) |col| put(cells, cols, 1, col, rule, .rule);
    put(cells, cols, 2, 1, keys.how, .frame);
    for (keys.named, 3..) |pair, row| {
        put(cells, cols, row, 1, pair[0], .text);
        put(cells, cols, row, second, pair[1], .text);
    }
    @memset(cells[(rows - 1) * cols ..][0..cols], look.blank);
    put(cells, cols, rows - 1, 1, back, .keys);
}

test "the keys page as drawn: fourteen keys in seven lines, whole at 60 by 12" {
    const t = std.testing;
    // A window of 12 rows: the status row is its last, so the page has 11.
    var cells: [11 * 60]Cell = undefined;
    draw(&cells, 60);
    const ruled = comptime made: {
        var all: []const u8 = "";
        for (0..60) |_| all = all ++ rule;
        break :made all;
    };
    const want = [_][]const u8{
        " keys",
        ruled,
        " hold alt (option), or press alt+/ first",
        " i threads      k pin",
        " 1 agents       c shell",
        " n next         a agent",
        " b back         s restart",
        " q e terminals  x close",
        " v up           r rename",
        " → go to        ↑ look back",
        " ← back",
    };
    var buf: [60 * 4]u8 = undefined;
    for (want, 0..) |line, row| try t.expectEqualStrings(line, screen_zig.cellsText(cells[row * 60 ..][0..60], &buf));
}

test "on a taller window the footer stays on the last row" {
    var cells: [23 * 80]Cell = undefined;
    draw(&cells, 80);
    var buf: [80 * 4]u8 = undefined;
    try std.testing.expectEqualStrings(" → go to        ↑ look back", screen_zig.cellsText(cells[9 * 80 ..][0..80], &buf));
    try std.testing.expectEqualStrings("", screen_zig.cellsText(cells[10 * 80 ..][0..80], &buf));
    try std.testing.expectEqualStrings(" ← back", screen_zig.cellsText(cells[22 * 80 ..][0..80], &buf));
}

test "BOX-19 AC16, AC17: the looks of the keys page" {
    var cells: [11 * 60]Cell = undefined;
    draw(&cells, 60);
    var buf: [60]look.Look = undefined;
    for ([_]look.Look{ .title, .rule, .frame, .text }, 0..) |want, row| try std.testing.expectEqualSlices(look.Look, &.{want}, look.seen(cells[row * 60 ..][0..60], &buf));
    try std.testing.expectEqualSlices(look.Look, &.{.keys}, look.seen(cells[10 * 60 ..], &buf));
}
