//! The status row: where the operator is, on the left, and what is ready for him, on the right.
//!
//! This only lays the row out. What the terminals are and what is ready is `loop.zig`'s to say.
const std = @import("std");
const screen_zig = @import("screen.zig");
const Cell = screen_zig.Cell;
const Attr = screen_zig.Attr;
const look = @import("look.zig");
const wrap = @import("wrap.zig");

pub const ready_mark = "\u{25cf}"; // ●
pub const moving_mark = "\u{25cb}"; // ○
pub const pin_mark = "\u{25c6}"; // ◆
const cut_mark = "\u{2026}"; // …

pub const Mark = enum { none, ready, moving };

/// One terminal of the workspace in view.
pub const Term = struct {
    name: []const u8,
    mark: Mark = .none,
    /// The mark is the host's guess, so it keeps a `?`.
    guessed: bool = false,
    /// It is the terminal in view.
    here: bool = false,
};

/// The right edge: the counts, or one thing on show with its place.
pub const Right = struct {
    said: []const u8 = "",
    /// A thing's title or task. It takes only the room left over.
    about: []const u8 = "",
    place: []const u8 = "",
    /// How much of `said`, from its start, is the pin's: the mark, and its number in a count.
    pinned: usize = 0,
    /// The rest of `said` is a count of what is ready for the operator, and has that look.
    count: bool = true,
};

const strip = look.of(.strip);
const empty: Cell = .{ .attr = strip };

/// The longest a name is shown at, and the shortest an `about` is worth showing at.
pub const longest = 24;
const least_about = 8;

pub fn cols(text: []const u8) usize {
    var n: usize = 0;
    var it = (std.unicode.Utf8View.init(text) catch return 0).iterator();
    while (it.nextCodepoint()) |char| n += wrap.colsOf(char);
    return n;
}

fn sign(term: Term) []const u8 {
    return switch (term.mark) {
        .ready => if (term.guessed) ready_mark ++ "? " else ready_mark ++ " ",
        .moving => if (term.guessed) moving_mark ++ "? " else moving_mark ++ " ",
        .none => if (term.guessed) "? " else "",
    };
}

fn cellCols(term: Term, cut: usize) usize {
    return 2 + cols(sign(term)) + @min(cols(term.name), cut);
}

fn leftCols(terms: []const Term, cut: usize) usize {
    var n: usize = 0;
    for (terms) |term| n += cellCols(term, cut);
    return n;
}

/// Fills the row. Returns the column after the last terminal drawn.
///
/// INVARIANT: BOX-12 AC24. The right edge is laid out first and the left gets what is left:
/// names are cut to one length, as far as one letter, and then terminals are left off.
pub fn draw(row: []Cell, workspace: []const u8, terms: []const Term, right: Right) usize {
    @memset(row, empty);
    const w = row.len;
    const ws_cols = @min(cols(workspace), longest);
    // A sentence longer than the window is cut where it shows, never run off the edge.
    const said_most = w -| 2 -| cols(right.place);
    const said_cols = @min(cols(right.said), said_most);
    const fixed = said_cols + cols(right.place);
    const room = w -| (ws_cols + 2) -| (if (fixed > 0) fixed + 2 else 0);
    var cut: usize = longest;
    while (cut > 1 and leftCols(terms, cut) > room) cut -= 1;

    const spare = room -| leftCols(terms, cut) -| 2;
    const about_cols = if (right.about.len > 0 and spare >= least_about) @min(cols(right.about), spare) else 0;
    const right_cols = if (fixed > 0) fixed + (if (about_cols > 0) about_cols + 2 else 0) + 1 else 0;
    const right_at = w -| right_cols;

    // At a width with no room for both, the workspace's name gives way too.
    var col = put(row, 1, workspace, look.of(.strip_name), @min(ws_cols, right_at -| 2));
    col += 1;
    for (terms) |term| {
        const n = cellCols(term, cut);
        // A blank stays between a bracket and the right edge.
        if (col + n + @intFromBool(term.here and fixed > 0) > right_at) break;
        const attr = if (term.here) look.of(.here) else strip;
        col = put(row, col, if (term.here) "[" else " ", attr, 1);
        const marked = switch (term.mark) {
            .ready => look.of(if (term.here) .here_ready else .strip_ready),
            .moving => look.of(if (term.here) .here_moving else .strip_moving),
            .none => attr,
        };
        col = put(row, col, sign(term), marked, w);
        col = put(row, col, term.name, attr, cut);
        col = put(row, col, if (term.here) "]" else " ", attr, 1);
    }
    if (fixed == 0) return col;

    const said_attr = if (right.count) look.of(.strip_ready) else strip;
    const whole = cols(right.said) <= said_cols;
    const most = if (whole) said_cols else said_cols -| 1;
    var at = put(row, right_at, right.said[0..right.pinned], look.of(.strip_pinned), most);
    at = put(row, at, right.said[right.pinned..], said_attr, most - (at - right_at));
    if (!whole) at = put(row, at, cut_mark, said_attr, 1);
    if (about_cols > 0) {
        at += 2;
        if (cols(right.about) > about_cols) {
            at = put(row, at, right.about, strip, about_cols - 1);
            at = put(row, at, cut_mark, strip, 1);
        } else at = put(row, at, right.about, strip, about_cols);
    }
    _ = put(row, at, right.place, strip, w);
    return col;
}

/// A line that takes the row's place: its parts, three blanks apart.
/// INVARIANT: BOX-17 AC59. A part is never cut: what does not fit is left off whole, from the end.
pub fn line(row: []Cell, parts: []const []const u8) void {
    @memset(row, empty);
    entries(row, 1, parts, strip);
}

/// The line a terminal is renamed on, in the row's place. Returns the column its cursor is in.
/// INVARIANT: BOX-17 AC58. At 60 columns the longest name typed is whole, beside the longest it
/// had. The keys give way first, then the name it had.
pub fn typing(row: []Cell, name: []const u8, typed: []const u8, at: usize) usize {
    @memset(row, empty);
    const word = "rename ";
    const colon = ":  ";
    const most = @min(longest, row.len -| (1 + word.len + colon.len + longest + 1));
    var col = put(row, 1, word, strip, row.len);
    col = put(row, col, name, strip, most);
    col = put(row, col, colon, strip, row.len);
    const cursor = @min(col + cols(typed[0..at]), row.len -| 1);
    col = put(row, col, typed, strip, row.len) + 1;
    const apart = 4;
    for ([_][]const u8{ "enter rename", "\u{2191} back" }) |part| {
        if (col + apart + cols(part) + 1 > row.len) break;
        col = put(row, col + apart, part, strip, row.len);
    }
    return cursor;
}

/// The blanks between two entries of a line of keys.
pub const between = 3;

/// Writes a line of keys from column `from`: the footer of a drawn screen, or a line in the
/// row's place. INVARIANT: BOX-16 AC16. No word is cut: an entry that does not fit is left off
/// whole, the first one too, and so are those after it.
pub fn entries(row: []Cell, from: usize, parts: []const []const u8, attr: Attr) void {
    var col = from;
    for (parts, 0..) |part, i| {
        const gap: usize = if (i == 0) 0 else between;
        if (col + gap + cols(part) + 1 > row.len) break;
        col = put(row, col + gap, part, attr, row.len);
    }
}

/// Writes one sentence in a footer's place, cut short and marked when the row is too narrow.
pub fn sentence(row: []Cell, text: []const u8) void {
    const said = look.of(.title);
    @memset(row, look.blank);
    const room = row.len -| 2;
    if (cols(text) <= room) {
        _ = put(row, 1, text, said, room);
        return;
    }
    const end = put(row, 1, text, said, room -| 1);
    _ = put(row, end, cut_mark, said, 1);
}

/// Writes text into a row from `col`, stopping at the row's end or after `most` columns.
/// Returns the column after it. INVARIANT: what an agent or a program wrote goes through here, so
/// no control or format character reaches a cell.
pub fn put(row: []Cell, col: usize, text: []const u8, attr: Attr, most: usize) usize {
    var at = col;
    var it = (std.unicode.Utf8View.init(text) catch return at).iterator();
    while (it.nextCodepoint()) |char| {
        const n = wrap.colsOf(char);
        if (n == 0) continue;
        if (at + n > row.len or at + n - col > most) break;
        row[at] = .{ .char = char, .part = if (n == 2) .head else .single, .attr = attr };
        if (n == 2) row[at + 1] = .{ .part = .tail, .attr = attr };
        at += n;
    }
    return at;
}

fn shown(comptime n: usize, workspace: []const u8, terms: []const Term, right: Right) ![]const u8 {
    const S = struct {
        var buf: [n * 4]u8 = undefined;
    };
    var row: [n]Cell = undefined;
    _ = draw(&row, workspace, terms, right);
    try std.testing.expect(row[0].attr.look == .strip);
    return screen_zig.cellsText(&row, &S.buf);
}

fn sp(comptime n: usize) *const [n]u8 {
    return &@as([n]u8, @splat(' '));
}

const errands = [_]Term{ .{ .name = "shop", .mark = .moving, .here = true }, .{ .name = "zsh" } };
const looseleaf = [_]Term{
    .{ .name = "dev", .mark = .moving },
    .{ .name = "reviewer", .mark = .ready, .here = true },
    .{ .name = "qa", .mark = .ready },
    .{ .name = "zsh" },
};

fn lined(comptime n: usize, parts: []const []const u8) ![]const u8 {
    const S = struct {
        var buf: [n * 4]u8 = undefined;
    };
    var row: [n]Cell = undefined;
    line(&row, parts);
    try std.testing.expect(row[0].attr.look == .strip and row[n - 1].attr.look == .strip);
    return screen_zig.cellsText(&row, &S.buf);
}

test "a line in the row's place is whole at 60 columns, and loses whole parts from the end" {
    const t = std.testing;
    const after_prefix = [_][]const u8{ "? keys", "i threads", "1 agents", "n next", "b back" };
    try t.expectEqualStrings(" ? keys   i threads   1 agents   n next   b back", try lined(60, &after_prefix));
    try t.expectEqualStrings(" ? keys   i threads   1 agents   n next", try lined(47, &after_prefix));
    try t.expectEqualStrings(" ? keys   i threads", try lined(30, &after_prefix));
    try t.expectEqualStrings(" ? keys", try lined(8, &after_prefix));
    try t.expectEqualStrings("", try lined(7, &after_prefix)); // no word is cut, the first neither
    const looking = [_][]const u8{ "looking back", "\u{2191}\u{2193} line", "PgUp PgDn page", "\u{2190} back" };
    try t.expectEqualStrings(" looking back   ↑↓ line   PgUp PgDn page   ← back", try lined(60, &looking));
}

test "BOX-17 AC34, AC58, AC59: the line a shell is renamed on, whole at 60 columns with the longest names" {
    const t = std.testing;
    var buf: [80 * 4]u8 = undefined;
    var row: [80]Cell = undefined;
    try t.expectEqual(@as(usize, 14), typing(&row, "zsh", "", 0));
    try t.expectEqualStrings(" rename zsh:       enter rename    \u{2191} back", screen_zig.cellsText(&row, &buf));
    try t.expectEqual(@as(usize, 16), typing(&row, "zsh", "logs", 2));
    try t.expectEqualStrings(" rename zsh:  logs     enter rename    \u{2191} back", screen_zig.cellsText(&row, &buf));
    const long: []const u8 = &@as([longest]u8, @splat('n'));
    try t.expectEqual(@as(usize, 59), typing(row[0..60], long, long, longest));
    try t.expectEqualStrings(" rename " ++ long ++ ":  " ++ long, screen_zig.cellsText(row[0..60], &buf));
    _ = typing(row[0..36], "zsh", "logs", 4); // a key that does not fit is left off whole
    try t.expectEqualStrings(" rename :  logs     enter rename", screen_zig.cellsText(row[0..36], &buf));
    for (0..36) |n| _ = typing(row[0..n], long, long, longest);
}

test "a sentence in a footer's place is whole, or cut short with a mark" {
    const t = std.testing;
    var buf: [60 * 4]u8 = undefined;
    var row: [60]Cell = undefined;
    const ended = "dev #5 is done. You have seen it, so its pin has ended.";
    sentence(&row, ended);
    try t.expectEqualStrings(" " ++ ended, screen_zig.cellsText(&row, &buf));
    sentence(row[0..20], ended);
    try t.expectEqualStrings(" dev #5 is done. Y…", screen_zig.cellsText(row[0..20], &buf));
}

test "the row at 80 columns: where he is, and the counts at the right edge" {
    const t = std.testing;
    try t.expectEqualStrings(" errands [○ shop] zsh", try shown(80, "errands", &errands, .{}));
    try t.expectEqualStrings(" errands [○ shop] zsh" ++ sp(57) ++ "6", try shown(80, "errands", &errands, .{ .said = "6" }));
    try t.expectEqualStrings(" errands [○ shop] zsh" ++ sp(53) ++ "◆2  4", try shown(80, "errands", &errands, .{ .said = "◆2  4" }));
}

fn dots(comptime n: usize) *const [n]u8 {
    return &@as([n]u8, @splat('.'));
}

/// The looks of the characters of a row, one letter each, in place of the characters.
fn looks(row: []const Cell, buf: []u8) []const u8 {
    for (row, buf[0..row.len]) |cell, *out| out.* = switch (cell.attr.look) {
        .strip => '.',
        .strip_name => 'n',
        .strip_ready => 'r',
        .strip_moving => 'm',
        .strip_pinned => 'p',
        .here => 'H',
        .here_ready => 'R',
        .here_moving => 'M',
        else => '?',
    };
    return buf[0..row.len];
}

test "BOX-19 AC6, AC11 to AC18: the look of each part of the row" {
    const t = std.testing;
    var row: [60]Cell = undefined;
    var buf: [60]u8 = undefined;
    _ = draw(&row, "looseleaf", &looseleaf, .{ .said = "◆2  4", .pinned = "◆2".len });
    //                       looseleaf  ○ dev [● reviewer] ● qa  zsh              ◆2  4
    try t.expectEqualStrings(".nnnnnnnnn..mm....HRRHHHHHHHHH.rr" ++ dots(21) ++ "pprrr.", looks(&row, &buf));
    var moved = looseleaf;
    moved[0].here = true;
    moved[1].here = false;
    _ = draw(row[0..24], "looseleaf", moved[0..1], .{});
    try t.expectEqualStrings(".nnnnnnnnn.HMMHHHH......", looks(row[0..24], &buf));
    // One thing on show is no count: only the pin's mark has a look.
    _ = draw(row[0..30], "w", &.{}, .{ .said = "◆ qa #4 asked", .pinned = "◆".len, .count = false, .place = "  1/6" });
    try t.expectEqualStrings(".n" ++ dots(9) ++ "p" ++ dots(18), looks(row[0..30], &buf));
    _ = draw(row[0..12], "w", &.{}, .{ .said = "◆ qa #4 asked and more", .pinned = "◆".len, .count = false });
    try t.expectEqualStrings("p", looks(row[1..2], &buf)); // cut short, it keeps it
}

test "a thing on show takes the right edge, its title in the room left over" {
    const t = std.testing;
    try t.expectEqualStrings(
        " errands [○ shop] zsh" ++ sp(8) ++ "◆ qa #4 asked  Delete the stale test fixtures  1/6",
        try shown(80, "errands", &errands, .{ .said = "◆ qa #4 asked", .about = "Delete the stale test fixtures", .place = "  1/6", .count = false }),
    );
    try t.expectEqualStrings(
        " errands [○ shop] zsh  docs #2 asked  Keep the old install page or redire…  3/6",
        try shown(80, "errands", &errands, .{ .said = "docs #2 asked", .about = "Keep the old install page or redirect it to the new one", .place = "  3/6", .count = false }),
    );
}

test "the terminal in view is in brackets and the others keep its room" {
    const t = std.testing;
    try t.expectEqualStrings(" looseleaf  ○ dev [● reviewer] ● qa  zsh" ++ sp(14) ++ "◆2  4", try shown(60, "looseleaf", &looseleaf, .{ .said = "◆2  4" }));
    var moved = looseleaf;
    moved[1].here = false;
    moved[3].here = true;
    try t.expectEqualStrings(" looseleaf  ○ dev  ● reviewer  ● qa [zsh]" ++ sp(13) ++ "◆2  4", try shown(60, "looseleaf", &moved, .{ .said = "◆2  4" }));
}

test "a guess keeps its ?, with a mark or alone" {
    const guessed = [_]Term{
        .{ .name = "qa", .mark = .moving, .guessed = true, .here = true },
        .{ .name = "dev", .mark = .ready, .guessed = true },
        .{ .name = "shop", .guessed = true },
    };
    try std.testing.expectEqualStrings(" w [○? qa] ●? dev  ? shop", try shown(40, "w", &guessed, .{}));
}

test "the left gives way: names cut to one length, the marks kept, the right edge whole" {
    const t = std.testing;
    try t.expectEqualStrings(" looseleaf  ○ dev [● revi] ● qa  zsh  ◆2  4", try shown(44, "looseleaf", &looseleaf, .{ .said = "◆2  4" }));
    try t.expectEqualStrings(" looseleaf  ○ d [● r] ● q  z   ◆2  4", try shown(37, "looseleaf", &looseleaf, .{ .said = "◆2  4" }));
    // Narrower still: terminals are left off before the right edge is touched.
    const narrow = try shown(30, "looseleaf", &looseleaf, .{ .said = "◆2  4" });
    try t.expect(std.mem.endsWith(u8, narrow, "◆2  4"));
    try t.expect(std.mem.startsWith(u8, narrow, " looseleaf  ○ d [● r]"));
}

test "at a width too small for both, the right edge is whole and the name gives way" {
    try std.testing.expectEqualStrings(" loos dev #1 asked  1/4", try shown(24, "looseleaf", &looseleaf, .{ .said = "dev #1 asked", .place = "  1/4", .count = false }));
}

test "a terminal that would touch the right edge is left off" {
    try std.testing.expectEqualStrings(" work  ○ d dev #1 is done.", try shown(27, "work", &looseleaf, .{ .said = "dev #1 is done.", .count = false }));
    try std.testing.expectEqualStrings(" work  ○ d [● r] dev #1 is done.", try shown(33, "work", &looseleaf, .{ .said = "dev #1 is done.", .count = false }));
    try std.testing.expectEqualStrings(" work  ○ d" ++ sp(6) ++ "dev #1 is done.", try shown(32, "work", &looseleaf, .{ .said = "dev #1 is done.", .count = false }));
    try std.testing.expectEqualStrings(" work dev #1 is done.", try shown(22, "work", &looseleaf, .{ .said = "dev #1 is done.", .count = false }));
}

test "a sentence longer than the window is cut with a mark, inside the window" {
    try std.testing.expectEqualStrings(" dev #1 is done. You…", try shown(22, "work", &looseleaf, .{ .said = "dev #1 is done. You have seen it.", .count = false }));
}

test "a title with under eight columns of room is left out, and the left gives no more for it" {
    const t = std.testing;
    try t.expectEqualStrings(
        " looseleaf  ○ dev [● reviewer] ● qa  zsh    ◆ qa #4 asked  1/6",
        try shown(63, "looseleaf", &looseleaf, .{ .said = "◆ qa #4 asked", .about = "Delete the stale test fixtures", .place = "  1/6", .count = false }),
    );
}

test "no control or format character reaches a cell, from any screen boxstep draws" {
    var row: [20]Cell = @splat(.{});
    const end = put(&row, 0, "a\x1b[2Jb\u{202e}c\u{2066}d\u{ad}e\u{61c}f", .{}, 20);
    var buf: [80]u8 = undefined;
    try std.testing.expectEqualStrings("a[2Jbcdef", screen_zig.cellsText(&row, &buf));
    try std.testing.expectEqual(end, cols("a\x1b[2Jb\u{202e}c\u{2066}d\u{ad}e\u{61c}f"));
}
