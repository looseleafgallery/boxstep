//! Carrying a screen: the bytes that make an empty screen model hold what this one holds.
//!
//! This is the parser's work run backwards, and it is how a terminal's screen crosses from a
//! host to the host that replaces it (`handOver` and `takeOver` in loop.zig). The old host
//! writes each screen out with `write`; the new one feeds those bytes to a fresh screen through
//! its own parser. Nothing about how either host keeps a screen in memory has to match: what
//! passes between them is what a program could have printed, and both understand that.
//!
//! The order:
//!
//!   1. Put the screen in a known state and clear it.
//!   2. Print the scrollback and then the main grid, line after line. The scrollback scrolls
//!      off the top into the new screen's scrollback.
//!   3. If the program is on the alternate screen, switch to it and print that grid.
//!   4. Set the region, the modes, the saved cursor and last the cursor itself.
//!
//! What is not carried: what the alternate grid held the last time a program left it, and the
//! saved cursor of the grid not in use.
const std = @import("std");
const screen_zig = @import("screen.zig");
const Screen = screen_zig.Screen;
const Cell = screen_zig.Cell;
const Attr = screen_zig.Attr;
const Color = screen_zig.Color;
const Cursor = screen_zig.Cursor;

const Out = @import("render.zig").Out;

fn color(out: *Out, which: Color, base: u8) void {
    switch (which) {
        .default => {},
        .indexed => |n| if (n < 8) {
            out.fmt(";{d}", .{base + n});
        } else if (n < 16) {
            out.fmt(";{d}", .{base + 60 + n - 8});
        } else out.fmt(";{d};5;{d}", .{ base + 8, n }),
        .rgb => |v| out.fmt(";{d};2;{d};{d};{d}", .{ base + 8, v[0], v[1], v[2] }),
    }
}

/// Sets how characters are drawn: everything off, then on again what `attr` has.
fn attrs(out: *Out, attr: Attr) void {
    out.add("\x1b[0");
    const s = attr.style;
    if (s.bold) out.add(";1");
    if (s.dim) out.add(";2");
    if (s.italic) out.add(";3");
    if (s.underline) out.add(";4");
    if (s.blink) out.add(";5");
    if (s.inverse) out.add(";7");
    if (s.hidden) out.add(";8");
    if (s.strike) out.add(";9");
    color(out, attr.fg, 30);
    color(out, attr.bg, 40);
    out.add("m");
}

/// Writes cells as text, changing colours where they change. Leaves the colours set.
fn cells(out: *Out, row: []const Cell, current: *Attr) void {
    for (row) |cell| {
        if (cell.part == .tail) continue; // the head before it drew both columns
        if (!cell.attr.eql(current.*)) {
            attrs(out, cell.attr);
            current.* = cell.attr;
        }
        var buf: [4]u8 = undefined;
        const n = std.unicode.utf8Encode(cell.char, &buf) catch continue;
        out.add(buf[0..n]);
    }
}

/// A line without the blank cells at its end: the cleared screen already shows those.
fn trimmed(row: []const Cell, cols: usize) []const Cell {
    var len = @min(row.len, cols);
    while (len > 0 and row[len - 1].isBlank()) len -= 1;
    // A line from a wider window may be cut through a wide character: leave that one out.
    if (len > 0 and row[len - 1].part == .head) len -= 1;
    return row[0..len];
}

fn moveTo(out: *Out, row: u16, col: u16) void {
    out.fmt("\x1b[{d};{d}H", .{ row + 1, col + 1 });
}

/// Puts the cursor, its colours and its character sets where `cursor` has them. With `wrap`
/// it also recreates a cursor waiting past the last column, by printing that column again.
/// `base` is the row the terminal now counts from: the region's top in origin mode, else 0.
fn placeCursor(out: *Out, screen: *const Screen, which: usize, cursor: Cursor, wrap: bool, base: u16) void {
    if (wrap and cursor.pending_wrap) {
        const row = screen.rowOf(which, cursor.row);
        var from: usize = row.len - 1;
        if (row[from].part == .tail) from -= 1;
        moveTo(out, cursor.row -| base, @intCast(from));
        var current: Attr = .{};
        attrs(out, current);
        cells(out, row[from..], &current);
    } else moveTo(out, cursor.row -| base, cursor.col);
    attrs(out, cursor.attr);
    out.add(if (cursor.g0_drawing) "\x1b(0" else "\x1b(B");
    out.add(if (cursor.g1_drawing) "\x1b)0" else "\x1b)B");
    out.add(if (cursor.shifted) "\x0e" else "\x0f");
}

fn mode(out: *Out, number: u16, on: bool) void {
    out.fmt("\x1b[?{d}{c}", .{ number, @as(u8, if (on) 'h' else 'l') });
}

/// Writes the bytes that bring a fresh screen of the same size to where `screen` is.
pub fn write(out: *Out, screen: *const Screen) void {
    const rows = screen.rows;
    const cols: usize = screen.cols;

    // 1. A known state: no colours, cursor hidden while drawing, no region, the main screen.
    out.add("\x1b[0m\x1b[?25l\x1b[?1049l\x1b[r\x1b[?6l\x1b[?7h\x1b(B\x1b)B\x0f\x1b[H\x1b[2J");

    // 2. The scrollback, then the main grid. Each line ends by going to the start of the next,
    // so once the screen is full every further line pushes one off the top.
    var current: Attr = .{};
    const h = &screen.history;
    for (0..h.count) |i| {
        cells(out, trimmed(h.line(i), cols), &current);
        if (!current.eql(.{})) attrs(out, .{}); // so the new line comes in plain
        current = .{};
        out.add("\r\n");
    }
    for (0..rows) |row| {
        cells(out, trimmed(screen.rowOf(0, @intCast(row)), cols), &current);
        if (!current.eql(.{})) attrs(out, .{});
        current = .{};
        if (row + 1 < rows) out.add("\r\n");
    }

    // 3. The alternate screen. Entering it saves the cursor, so the main grid's saved cursor
    // goes in place first; then each row is drawn where it belongs.
    if (screen.alt) {
        placeCursor(out, screen, 0, screen.saved[0], false, 0);
        out.add("\x1b[?1049h\x1b[0m\x1b[H\x1b[2J");
        current = .{};
        for (0..rows) |row| {
            const line = trimmed(screen.rowOf(1, @intCast(row)), cols);
            if (line.len == 0) continue;
            moveTo(out, @intCast(row), 0);
            cells(out, line, &current);
        }
    }

    // 4. The saved cursor of the grid in use, then the region and origin mode, which change
    // what a row number means, then the cursor, then the settings.
    const which: usize = @intFromBool(screen.alt);
    placeCursor(out, screen, which, screen.saved[which], false, 0);
    out.add("\x1b7");
    out.fmt("\x1b[{d};{d}r", .{ screen.top + 1, screen.bottom + 1 });
    if (screen.cursor.origin) mode(out, 6, true);
    placeCursor(out, screen, which, screen.cursor, true, if (screen.cursor.origin) screen.top else 0);
    const m = screen.modes;
    if (!m.autowrap) mode(out, 7, false);
    mode(out, 1, m.app_cursor);
    out.add(if (m.app_keypad) "\x1b=" else "\x1b>");
    mode(out, 2004, m.bracketed_paste);
    mode(out, 1000, m.mouse_press);
    mode(out, 1002, m.mouse_drag);
    mode(out, 1003, m.mouse_all);
    mode(out, 1006, m.mouse_sgr);
    mode(out, 1004, m.focus_events);
    out.fmt("\x1b[{d} q", .{screen.cursor_shape});
    if (screen.title_len > 0) out.fmt("\x1b]2;{s}\x07", .{screen.title[0..screen.title_len]});
    if (m.cursor_visible) mode(out, 25, true);
}

// ---- tests

const testing = std.testing;
const vt = @import("vt.zig");

fn same(a: *const Screen, b: *const Screen) !void {
    try testing.expectEqual(a.rows, b.rows);
    try testing.expectEqual(a.cols, b.cols);
    for (0..2) |which| {
        // What the alternate grid held the last time it was left is not carried: programs
        // clear it as they enter.
        if (which == 1 and !a.alt) continue;
        for (a.grids[which], b.grids[which], 0..) |x, y, i| {
            if (!std.meta.eql(x, y)) {
                std.debug.print("grid {d} differs at row {d} col {d}: {any} and {any}\n", .{ which, i / a.cols, i % a.cols, x, y });
                return error.TestExpectedEqual;
            }
        }
    }
    try testing.expectEqual(a.alt, b.alt);
    try testing.expectEqual(a.cursor, b.cursor);
    try testing.expectEqual(a.saved[@intFromBool(a.alt)], b.saved[@intFromBool(a.alt)]);
    try testing.expectEqual(a.top, b.top);
    try testing.expectEqual(a.bottom, b.bottom);
    try testing.expectEqual(a.modes, b.modes);
    try testing.expectEqual(a.cursor_shape, b.cursor_shape);
    try testing.expectEqualStrings(a.title[0..a.title_len], b.title[0..b.title_len]);
    try testing.expectEqual(a.history.count, b.history.count);
    for (0..a.history.count) |i| {
        try testing.expectEqualSlices(Cell, a.history.line(i), b.history.line(i));
    }
}

/// The test that matters: draw something, carry it into a fresh screen of the same size, and
/// the fresh one must hold exactly what the first did.
fn expectRoundTrip(rows: u16, cols: u16, input: []const u8) !void {
    var first = try Screen.init(testing.allocator, rows, cols);
    defer first.deinit();
    var parser: vt.Parser = .{};
    parser.feed(&first, input);

    var out: Out = .{ .alloc = testing.allocator };
    defer out.deinit();
    write(&out, &first);
    try testing.expect(!out.failed);

    var second = try Screen.init(testing.allocator, rows, cols);
    defer second.deinit();
    var again: vt.Parser = .{};
    again.feed(&second, out.slice());
    try same(&first, &second);
}

test "plain text and the cursor" {
    try expectRoundTrip(4, 10, "one\r\ntwo\r\n$ ");
}

test "colours and styles" {
    try expectRoundTrip(3, 30, "\x1b[1;31mred\x1b[0m plain \x1b[4;38;5;200;48;2;1;2;3mfancy\x1b[m\r\n\x1b[97;100mbright\x1b[2;3;5;7;8;9mall");
}

test "a line painted in a background colour" {
    try expectRoundTrip(3, 8, "\x1b[44m\x1b[2J\x1b[2;2Hhi\x1b[0m\x1b[3;1H");
}

test "the scrollback comes along" {
    try expectRoundTrip(3, 8, "1\r\n2\r\n\x1b[32m3\x1b[m\r\n4\r\n5\r\n6");
}

test "a full line and a cursor waiting to wrap" {
    try expectRoundTrip(3, 4, "abcd\r\nefgh");
    try expectRoundTrip(2, 4, "ab\xe4\xb8\xad");
}

test "wide characters" {
    try expectRoundTrip(3, 7, "a\xe4\xb8\xad\xf0\x9f\x98\x80b\r\n\xe4\xb8\xad");
}

test "the alternate screen, with the main one kept under it" {
    try expectRoundTrip(4, 12, "shell$ vi\r\n\x1b[?1049h\x1b[H\x1b[7mstatus\x1b[m\x1b[3;2Htext\x1b[2;5H");
}

test "back from the alternate screen" {
    try expectRoundTrip(4, 12, "shell$ vi\r\n\x1b[?1049h\x1b[Hedit\x1b[?1049l$ ");
}

test "a scrolling region, origin mode and a saved cursor" {
    try expectRoundTrip(6, 10, "a\r\nb\r\nc\x1b[2;4r\x1b[3;3H\x1b[35m\x1b7\x1b[m\x1b[4;2Hx");
    try expectRoundTrip(6, 10, "a\r\nb\r\nc\x1b[2;5r\x1b[?6h\x1b[2;3Hx");
}

test "modes, the title, the cursor's shape and the character sets" {
    try expectRoundTrip(3, 10, "\x1b[?25l\x1b[?1h\x1b=\x1b[?2004h\x1b[?1002;1006h\x1b[?1004h\x1b[?7l\x1b]0;a title\x07\x1b[6 q\x1b(0lqk\x1b)0\x0e");
}

test "a narrower window than a scrollback line cuts the line" {
    var first = try Screen.init(testing.allocator, 2, 8);
    defer first.deinit();
    var parser: vt.Parser = .{};
    parser.feed(&first, "abcdefgh\r\n2\r\n3");
    try first.resize(2, 4);
    var out: Out = .{ .alloc = testing.allocator };
    defer out.deinit();
    write(&out, &first);
    var second = try Screen.init(testing.allocator, 2, 4);
    defer second.deinit();
    var again: vt.Parser = .{};
    again.feed(&second, out.slice());
    var buf: [32]u8 = undefined;
    try testing.expectEqual(1, second.history.count);
    try testing.expectEqualStrings("abcd", screen_zig.cellsText(second.history.line(0), &buf));
    try testing.expectEqualStrings("3", second.text(1, &buf));
}
