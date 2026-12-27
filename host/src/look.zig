//! How boxstep's own text looks. What draws a screen says what a thing means; this file alone says
//! which color and weight that is, in the window it is shown in.
//!
//! INVARIANT: BOX-19 AC1, AC2. A look is one of six meanings: ready for the operator, moving, quiet,
//! pinned, here, or boxstep's own frame and keys. What is new on screen takes the look of its
//! meaning. The ones named `strip` and `here` are a meaning on another background, not another meaning.
const std = @import("std");
const screen_zig = @import("screen.zig");
const sys = @import("sys.zig");
const Attr = screen_zig.Attr;
const Cell = screen_zig.Cell;
const Color = screen_zig.Color;

pub const Look = enum(u8) {
    /// A program drew it: its colors are its own.
    none,
    text,
    // 1 to 4
    ready,
    moving,
    quiet,
    pinned,
    /// 5: the row under the cursor, the button enter would select, the terminal in view.
    here,
    here_ready,
    here_moving,
    // 6: section names and a box's frame, keys, titles and what was just said, the line under a header
    frame,
    keys,
    title,
    rule,
    // the status row
    strip,
    strip_name,
    strip_ready,
    strip_moving,
    strip_pinned,
};

pub fn of(which: Look) Attr {
    return .{ .look = which };
}

/// A place on a screen boxstep draws with nothing in it.
pub const blank: Cell = .{ .attr = .{ .look = .text } };

const Rgb = [3]u8;

pub const Palette = struct {
    background: Rgb = hex("000000"),
    text: Rgb = hex("acb9d9"),
    ready: Rgb = hex("c8a662"),
    moving: Rgb = hex("9df0f0"),
    quiet: Rgb = hex("6e7583"),
    pinned: Rgb = hex("9e81c9"),
    here: Rgb = hex("33415e"),
    here_text: Rgb = hex("e1d5ff"),
    frame: Rgb = hex("8c94a3"),
    keys: Rgb = hex("78a9ff"),
    title: Rgb = hex("73d0ff"),
    rule: Rgb = hex("3a4150"),
    strip: Rgb = hex("1c1c1c"),
    strip_text: Rgb = hex("8c94a3"),
    strip_name: Rgb = hex("acb9d9"),
};

fn hex(comptime text: *const [6]u8) Rgb {
    var out: Rgb = undefined;
    _ = std.fmt.hexToBytes(&out, text) catch unreachable;
    return out;
}

/// The colors a window can show: none of these, the nearest of the 256 numbered ones, or any.
pub const Colors = enum(u8) { none, numbered, any };

/// What a terminal says of itself in its environment. `NO_COLOR` is the operator's own wish.
pub fn colorsOf(term: []const u8, colorterm: []const u8, no_color: []const u8) Colors {
    if (no_color.len > 0 or std.mem.eql(u8, term, "dumb")) return .none;
    if (std.mem.eql(u8, colorterm, "truecolor") or std.mem.eql(u8, colorterm, "24bit")) return .any;
    // These show any color, and over ssh `COLORTERM` is not there to say so.
    for ([_][]const u8{ "direct", "ghostty", "kitty", "alacritty" }) |name| {
        if (std.mem.indexOf(u8, term, name) != null) return .any;
    }
    return if (std.mem.indexOf(u8, term, "256color") != null) .numbered else .none;
}

/// What the terminal this process was started from can show.
pub fn colorsHere() Colors {
    return colorsOf(sys.env("TERM") orelse "", sys.env("COLORTERM") orelse "", sys.env("NO_COLOR") orelse "");
}

/// Every look, worked out for one window.
pub const Table = std.EnumArray(Look, Attr);

pub fn table(palette: Palette, colors: Colors) Table {
    var out: Table = .initFill(.{});
    for (std.enums.values(Look)) |which| out.set(which, if (colors == .none) plain(which) else colored(which, palette, colors));
    return out;
}

/// Gives each cell boxstep drew its look. A program's cells stay as they are.
pub fn paint(cells: []Cell, looks: *const Table) void {
    for (cells) |*cell| {
        if (cell.attr.look != .none) cell.attr = looks.get(cell.attr.look);
    }
}

/// INVARIANT: BOX-19 AC21. With no color there are three weights and the reversed row, and the marks,
/// words and places say the rest.
fn plain(which: Look) Attr {
    return .{ .style = switch (which) {
        .none, .text => .{},
        .here, .here_ready, .here_moving, .title => .{ .bold = true },
        .ready, .moving, .pinned, .quiet, .frame, .keys, .rule => .{ .dim = true },
        .strip, .strip_ready, .strip_moving, .strip_pinned => .{ .inverse = true },
        .strip_name => .{ .inverse = true, .bold = true },
    } };
}

fn colored(which: Look, p: Palette, colors: Colors) Attr {
    const fg, const bg, const bold = switch (which) {
        .none => return .{},
        .text => .{ p.text, p.background, false },
        .ready => .{ p.ready, p.background, true },
        .moving => .{ p.moving, p.background, false },
        .quiet => .{ p.quiet, p.background, false },
        .pinned => .{ p.pinned, p.background, true },
        .here => .{ p.here_text, p.here, true },
        .here_ready => .{ p.ready, p.here, true },
        .here_moving => .{ p.moving, p.here, false },
        .frame => .{ p.frame, p.background, false },
        .keys => .{ p.keys, p.background, false },
        .title => .{ p.title, p.background, true },
        .rule => .{ p.rule, p.background, false },
        .strip => .{ p.strip_text, p.strip, false },
        .strip_name => .{ p.strip_name, p.strip, true },
        .strip_ready => .{ p.ready, p.strip, true },
        .strip_moving => .{ p.moving, p.strip, false },
        .strip_pinned => .{ p.pinned, p.strip, true },
    };
    return .{ .fg = color(fg, colors), .bg = color(bg, colors), .style = .{ .bold = bold } };
}

fn color(rgb: Rgb, colors: Colors) Color {
    return if (colors == .any) .{ .rgb = rgb } else .{ .indexed = nearest(rgb) };
}

/// The numbered color closest to one. The first sixteen are left out: every terminal has its own.
fn nearest(rgb: Rgb) u8 {
    var best: u8 = 16;
    var least: u32 = std.math.maxInt(u32);
    for (16..256) |n| {
        var far: u32 = 0;
        for (rgb, numbered(@intCast(n))) |a, b| {
            const d = @as(i32, a) - b;
            far += @intCast(d * d);
        }
        if (far < least) {
            least = far;
            best = @intCast(n);
        }
    }
    return best;
}

/// What 16 to 255 are on every terminal: a cube of six steps a side, then 24 greys.
fn numbered(n: u8) Rgb {
    if (n >= 232) return @splat(8 + 10 * (n - 232));
    const steps = [6]u8{ 0, 95, 135, 175, 215, 255 };
    const at = n - 16;
    return .{ steps[at / 36], steps[at / 6 % 6], steps[at % 6] };
}

// ---- tests

/// For the tests of what draws: the look of the first cell of each stretch that has one of its own.
pub fn seen(row: []const Cell, buf: []Look) []const Look {
    var n: usize = 0;
    for (row) |cell| {
        if (cell.char == ' ' or (n > 0 and buf[n - 1] == cell.attr.look)) continue;
        buf[n] = cell.attr.look;
        n += 1;
    }
    return buf[0..n];
}

const t = std.testing;

fn light(which: Color) f64 {
    const rgb = switch (which) {
        .rgb => |v| v,
        .indexed => |n| numbered(n),
        .default => unreachable,
    };
    var sum: f64 = 0;
    for (rgb, [3]f64{ 0.2126, 0.7152, 0.0722 }) |part, weight| {
        const v = @as(f64, @floatFromInt(part)) / 255;
        sum += weight * if (v <= 0.04045) v / 12.92 else std.math.pow(f64, (v + 0.055) / 1.055, 2.4);
    }
    return sum;
}

fn contrast(attr: Attr) f64 {
    const a = light(attr.fg);
    const b = light(attr.bg);
    return (@max(a, b) + 0.05) / (@min(a, b) + 0.05);
}

test "BOX-19 AC17, AC19: what he has to read is at least 4.5 to 1, in any color and in the numbered ones" {
    for ([_]Colors{ .any, .numbered }) |colors| {
        const looks = table(.{}, colors);
        for (std.enums.values(Look)) |which| {
            const least: f64 = switch (which) {
                .none, .rule => continue, // a line, not text
                .here_ready => 4.0, // a mark, not text
                else => 4.5,
            };
            const got = contrast(looks.get(which));
            if (@round(got * 10) / 10 < least) {
                std.debug.print("{s} in {s}: {d:.2}\n", .{ @tagName(which), @tagName(colors), got });
                return error.TestUnexpectedResult;
            }
        }
    }
}

test "BOX-19 AC2: with color, no two meanings share a look" {
    for ([_]Colors{ .any, .numbered }) |colors| {
        const looks = table(.{}, colors);
        const all = std.enums.values(Look);
        for (all, 0..) |a, i| for (all[i + 1 ..]) |b| try t.expect(!looks.get(a).eql(looks.get(b)));
    }
}

test "AC21: with no color there is none, and bold, dim and reversed are where the ticket says" {
    const looks = table(.{}, .none);
    for (std.enums.values(Look)) |which| {
        const attr = looks.get(which);
        try t.expect(attr.fg == .default and attr.bg == .default);
        const name = @tagName(which);
        try t.expectEqual(std.mem.startsWith(u8, name, "strip"), attr.style.inverse);
        try t.expectEqual(which == .title or which == .strip_name or std.mem.startsWith(u8, name, "here"), attr.style.bold);
    }
    try t.expect(looks.get(.quiet).style.dim and looks.get(.keys).style.dim and !looks.get(.text).style.dim);
}

test "the numbered colors are those of the mock" {
    const looks = table(.{}, .numbered);
    const want = [_]struct { Look, u8, u8 }{
        .{ .text, 146, 16 },  .{ .ready, 179, 16 }, .{ .moving, 159, 16 }, .{ .quiet, 243, 16 },  .{ .pinned, 140, 16 },
        .{ .here, 189, 238 }, .{ .keys, 111, 16 },  .{ .title, 81, 16 },   .{ .strip, 246, 234 },
    };
    for (want) |one| {
        try t.expectEqual(Color{ .indexed = one[1] }, looks.get(one[0]).fg);
        try t.expectEqual(Color{ .indexed = one[2] }, looks.get(one[0]).bg);
    }
}

test "AC22: what a terminal says of itself" {
    try t.expectEqual(Colors.any, colorsOf("xterm-256color", "truecolor", ""));
    try t.expectEqual(Colors.any, colorsOf("xterm-ghostty", "", ""));
    try t.expectEqual(Colors.numbered, colorsOf("xterm-256color", "", ""));
    for ([_][]const u8{ "xterm", "vt100", "linux", "dumb", "" }) |term| try t.expectEqual(Colors.none, colorsOf(term, "", ""));
    try t.expectEqual(Colors.none, colorsOf("xterm-256color", "truecolor", "1"));
}

test "AC23: a program's cells keep their colors" {
    const red: Attr = .{ .fg = .{ .indexed = 1 } };
    var cells = [_]Cell{ .{ .char = 'a', .attr = red }, .{}, .{ .char = 'b', .attr = of(.keys) } };
    paint(&cells, &table(.{}, .any));
    try t.expect(cells[0].attr.eql(red) and cells[1].attr.eql(.{}));
    try t.expect(cells[2].attr.look == .none and cells[2].attr.fg == .rgb);
}
