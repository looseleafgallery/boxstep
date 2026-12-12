//! The renderer: keeps a real terminal showing what the host wants shown.
//!
//! From this stage the client's terminal never sees a program's own bytes. The host decides
//! what the whole screen should look like (a "frame": the active terminal's grid, with the
//! status line under it) and the renderer makes the client's terminal match.
//!
//! It does that by remembering what the client's terminal shows now (`Shown`) and comparing it
//! with the frame. Where a row differs it moves the cursor there and rewrites the part that
//! changed. Where nothing differs it writes nothing. After a keystroke that is a handful of
//! bytes; after switching terminals it is most of the screen; either way it is the same code.
//! This is how every full-screen program draws, from vim to tmux.
//!
//! A terminal that has just attached is `fresh`: nothing is known about it, so it is reset,
//! cleared, and then drawn as if it showed a blank screen.
const std = @import("std");
const screen_zig = @import("screen.zig");
const Cell = screen_zig.Cell;
const Attr = screen_zig.Attr;
const Color = screen_zig.Color;
const Modes = screen_zig.Modes;

/// Bytes that grow as they are added to.
pub const Out = struct {
    alloc: std.mem.Allocator,
    bytes: []u8 = &.{},
    len: usize = 0,
    /// Set when memory ran out. What was written is then not whole and must not be used.
    failed: bool = false,

    pub fn deinit(self: *Out) void {
        self.alloc.free(self.bytes);
    }

    pub fn slice(self: *const Out) []const u8 {
        return self.bytes[0..self.len];
    }

    pub fn add(self: *Out, more: []const u8) void {
        if (self.failed) return;
        if (self.len + more.len > self.bytes.len) {
            const room = @max(self.bytes.len * 2, self.len + more.len, 4096);
            self.bytes = self.alloc.realloc(self.bytes, room) catch {
                self.failed = true;
                return;
            };
        }
        @memcpy(self.bytes[self.len..][0..more.len], more);
        self.len += more.len;
    }

    pub fn fmt(self: *Out, comptime format: []const u8, args: anytype) void {
        var buf: [64]u8 = undefined;
        self.add(std.fmt.bufPrint(&buf, format, args) catch unreachable);
    }
};

/// What the whole screen should show.
pub const Frame = struct {
    rows: u16,
    cols: u16,
    /// `rows * cols` cells, row after row.
    cells: []const Cell,
    cursor_row: u16,
    cursor_col: u16,
    /// The settings of the terminal in view. Those that change what the real terminal sends
    /// (the arrow keys' form, mouse reports, paste markers) are passed on to it, so the program
    /// gets the input it asked for.
    modes: Modes,
    cursor_shape: u8 = 0,
    title: []const u8 = "",
};

/// What the client's terminal shows now, as far as the host knows.
pub const Shown = struct {
    alloc: std.mem.Allocator,
    rows: u16 = 0,
    cols: u16 = 0,
    cells: []Cell = &.{},
    /// Nothing is known about the terminal: the next render resets it and draws everything.
    fresh: bool = true,
    cursor_row: u16 = 0,
    cursor_col: u16 = 0,
    modes: Modes = .{},
    cursor_shape: u8 = 0,
    title: [256]u8 = undefined,
    title_len: usize = 0,

    pub fn deinit(self: *Shown) void {
        self.alloc.free(self.cells);
    }

    /// The window changed size. Its contents are no longer known.
    pub fn resize(self: *Shown, rows: u16, cols: u16) !void {
        const cells = try self.alloc.alloc(Cell, @as(usize, rows) * cols);
        self.alloc.free(self.cells);
        self.cells = cells;
        self.rows = rows;
        self.cols = cols;
        self.fresh = true;
    }
};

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

/// Writes cells as text, changing colours where they change.
fn writeCells(out: *Out, row: []const Cell, current: *Attr) void {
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

fn moveTo(out: *Out, row: u16, col: u16) void {
    out.fmt("\x1b[{d};{d}H", .{ row + 1, col + 1 });
}

fn mode(out: *Out, number: u16, on: bool) void {
    out.fmt("\x1b[?{d}{c}", .{ number, @as(u8, if (on) 'h' else 'l') });
}

/// Puts a terminal in the state the renderer assumes: nothing switched on, cursor hidden.
/// A client also sends this as it leaves, so the shell it returns to gets a plain terminal.
pub const reset = "\x1b[0m\x1b[r\x1b[?6l\x1b[?7h\x1b(B\x1b)B\x0f\x1b[?1l\x1b>\x1b[?2004l" ++
    "\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?1004l\x1b[0 q\x1b[?25l";

/// Writes to `out` what turns the terminal `shown` describes into `frame`, and updates `shown`
/// to say so. Writes nothing when they already agree.
pub fn render(out: *Out, shown: *Shown, frame: Frame) void {
    if (shown.rows != frame.rows or shown.cols != frame.cols) return; // the caller resizes first
    const cols: usize = frame.cols;
    const before = out.len;
    // Tells the terminal to hold what follows and show it in one go, where it knows how. One
    // that does not ignores it.
    out.add("\x1b[?2026h");
    const header = out.len;

    if (shown.fresh) {
        out.add(reset);
        out.add("\x1b[H\x1b[2J");
        @memset(shown.cells, Cell{});
        shown.modes = .{ .cursor_visible = false };
        shown.cursor_shape = 0;
        shown.title_len = 0;
        shown.fresh = false;
    }

    var hidden = !shown.modes.cursor_visible;
    var current: Attr = .{};
    var drew = false;
    for (0..frame.rows) |row| {
        const want = frame.cells[row * cols ..][0..cols];
        const have = shown.cells[row * cols ..][0..cols];
        // The part of the row that differs, from its first changed cell to its last.
        var first: usize = 0;
        while (first < cols and std.meta.eql(want[first], have[first])) first += 1;
        if (first == cols) continue;
        var last: usize = cols - 1;
        while (last > first and std.meta.eql(want[last], have[last])) last -= 1;
        // Never start or stop in the middle of a wide character, in either picture.
        while (first > 0 and (want[first].part == .tail or have[first].part == .tail)) first -= 1;
        while (last + 1 < cols and (want[last + 1].part == .tail or have[last + 1].part == .tail)) last += 1;

        if (!hidden) {
            // A cursor left visible while text is written is seen jumping about.
            out.add("\x1b[?25l");
            hidden = true;
        }
        if (!drew) attrs(out, current);
        drew = true;
        moveTo(out, @intCast(row), @intCast(first));
        writeCells(out, want[first .. last + 1], &current);
        @memcpy(have[first .. last + 1], want[first .. last + 1]);
    }
    if (drew and !current.eql(.{})) attrs(out, .{});

    const m = frame.modes;
    const s = &shown.modes;
    if (m.app_cursor != s.app_cursor) mode(out, 1, m.app_cursor);
    if (m.app_keypad != s.app_keypad) out.add(if (m.app_keypad) "\x1b=" else "\x1b>");
    if (m.bracketed_paste != s.bracketed_paste) mode(out, 2004, m.bracketed_paste);
    if (m.mouse_press != s.mouse_press) mode(out, 1000, m.mouse_press);
    if (m.mouse_drag != s.mouse_drag) mode(out, 1002, m.mouse_drag);
    if (m.mouse_all != s.mouse_all) mode(out, 1003, m.mouse_all);
    if (m.mouse_sgr != s.mouse_sgr) mode(out, 1006, m.mouse_sgr);
    if (m.focus_events != s.focus_events) mode(out, 1004, m.focus_events);
    if (frame.cursor_shape != shown.cursor_shape) out.fmt("\x1b[{d} q", .{frame.cursor_shape});
    if (!std.mem.eql(u8, frame.title, shown.title[0..shown.title_len])) {
        out.add("\x1b]2;");
        out.add(frame.title);
        out.add("\x07");
        shown.title_len = @min(frame.title.len, shown.title.len);
        @memcpy(shown.title[0..shown.title_len], frame.title[0..shown.title_len]);
    }
    shown.cursor_shape = frame.cursor_shape;

    if (drew or frame.cursor_row != shown.cursor_row or frame.cursor_col != shown.cursor_col) {
        moveTo(out, frame.cursor_row, frame.cursor_col);
    }
    shown.cursor_row = frame.cursor_row;
    shown.cursor_col = frame.cursor_col;
    if (m.cursor_visible and hidden) out.add("\x1b[?25h");
    if (!m.cursor_visible and !hidden) out.add("\x1b[?25l");
    // Kept as they are in the frame, though only some are passed on: the rest (wrapping, say)
    // are the model's business, and the real terminal never needs to know.
    shown.modes = m;

    if (out.len == header) {
        out.len = before; // nothing changed: say nothing at all
    } else out.add("\x1b[?2026l");
}

// ---- tests

const testing = std.testing;
const vt = @import("vt.zig");
const Screen = screen_zig.Screen;

/// A stand-in for the client's real terminal: a screen model fed what the renderer writes.
const Fake = struct {
    screen: Screen,
    parser: vt.Parser = .{},
    shown: Shown,
    /// How many bytes the last render wrote.
    wrote: usize = 0,

    fn init(rows: u16, cols: u16) !Fake {
        var shown: Shown = .{ .alloc = testing.allocator };
        try shown.resize(rows, cols);
        return .{ .screen = try Screen.init(testing.allocator, rows, cols), .shown = shown };
    }
    fn deinit(self: *Fake) void {
        self.screen.deinit();
        self.shown.deinit();
    }

    /// Renders what `source` shows, then checks the fake terminal shows exactly that.
    fn show(self: *Fake, source: *const Screen) !void {
        const frame: Frame = .{
            .rows = source.rows,
            .cols = source.cols,
            .cells = source.grids[@intFromBool(source.alt)],
            .cursor_row = source.cursor.row,
            .cursor_col = source.cursor.col,
            .modes = source.modes,
            .cursor_shape = source.cursor_shape,
            .title = source.title[0..source.title_len],
        };
        var out: Out = .{ .alloc = testing.allocator };
        defer out.deinit();
        render(&out, &self.shown, frame);
        try testing.expect(!out.failed);
        self.wrote = out.len;
        self.parser.feed(&self.screen, out.slice());

        const mine = &self.screen;
        for (frame.cells, mine.grids[0], 0..) |want, got, i| {
            if (!std.meta.eql(want, got)) {
                std.debug.print("row {d} col {d}: wanted {any}, the terminal shows {any}\n", .{ i / frame.cols, i % frame.cols, want, got });
                return error.TestExpectedEqual;
            }
        }
        try testing.expectEqual(frame.cursor_row, mine.cursor.row);
        try testing.expectEqual(frame.cursor_col, mine.cursor.col);
        const want = frame.modes;
        const got = mine.modes;
        try testing.expectEqual(want.cursor_visible, got.cursor_visible);
        try testing.expectEqual(want.app_cursor, got.app_cursor);
        try testing.expectEqual(want.app_keypad, got.app_keypad);
        try testing.expectEqual(want.bracketed_paste, got.bracketed_paste);
        try testing.expectEqual(want.mouse_press, got.mouse_press);
        try testing.expectEqual(want.mouse_drag, got.mouse_drag);
        try testing.expectEqual(want.mouse_all, got.mouse_all);
        try testing.expectEqual(want.mouse_sgr, got.mouse_sgr);
        try testing.expectEqual(want.focus_events, got.focus_events);
        try testing.expectEqual(frame.cursor_shape, mine.cursor_shape);
        try testing.expectEqualStrings(frame.title, mine.title[0..mine.title_len]);
        // The real terminal is left plain: no colours pending, no region, wrapping on.
        try testing.expect(mine.cursor.attr.eql(.{}));
        try testing.expect(mine.modes.autowrap and !mine.alt and mine.top == 0 and mine.bottom == mine.rows - 1);
        try testing.expectEqual(0, mine.history.count); // and it never scrolled
    }
};

/// A program's screen to render from.
const Source = struct {
    screen: Screen,
    parser: vt.Parser = .{},
    fn init(rows: u16, cols: u16) !Source {
        return .{ .screen = try Screen.init(testing.allocator, rows, cols) };
    }
    fn deinit(self: *Source) void {
        self.screen.deinit();
    }
    fn feed(self: *Source, bytes: []const u8) void {
        self.parser.feed(&self.screen, bytes);
    }
};

test "a fresh terminal is drawn whole" {
    var source = try Source.init(4, 12);
    defer source.deinit();
    var fake = try Fake.init(4, 12);
    defer fake.deinit();
    source.feed("one\r\n\x1b[1;31mtwo\x1b[m three\r\n$ ");
    try fake.show(&source.screen);
}

test "nothing changed: nothing written" {
    var source = try Source.init(3, 10);
    defer source.deinit();
    var fake = try Fake.init(3, 10);
    defer fake.deinit();
    source.feed("hello");
    try fake.show(&source.screen);
    try fake.show(&source.screen);
    try testing.expectEqual(0, fake.wrote);
}

test "a typed character costs a few bytes, not a screen" {
    var source = try Source.init(24, 80);
    defer source.deinit();
    var fake = try Fake.init(24, 80);
    defer fake.deinit();
    source.feed("\x1b[44mprompt$ \x1b[m some text that is already there\r\nmore");
    try fake.show(&source.screen);
    source.feed("x");
    try fake.show(&source.screen);
    try testing.expect(fake.wrote < 60);
}

test "only the cursor moved" {
    var source = try Source.init(3, 10);
    defer source.deinit();
    var fake = try Fake.init(3, 10);
    defer fake.deinit();
    source.feed("hello");
    try fake.show(&source.screen);
    source.feed("\x1b[2;4H");
    try fake.show(&source.screen);
    try testing.expect(fake.wrote > 0 and fake.wrote < 30);
}

test "text scrolls, colours change, lines clear" {
    var source = try Source.init(4, 16);
    defer source.deinit();
    var fake = try Fake.init(4, 16);
    defer fake.deinit();
    source.feed("1\r\n2\r\n3\r\n4");
    try fake.show(&source.screen);
    source.feed("\r\n\x1b[32mfive\x1b[m\r\nsix six six");
    try fake.show(&source.screen);
    source.feed("\x1b[2;1H\x1b[K\x1b[41m\x1b[3;1H\x1b[2K");
    try fake.show(&source.screen);
    source.feed("\x1b[m\x1b[2J");
    try fake.show(&source.screen);
}

test "the last column and the last row can be written" {
    var source = try Source.init(3, 6);
    defer source.deinit();
    var fake = try Fake.init(3, 6);
    defer fake.deinit();
    source.feed("abcdef\r\nghijkl\r\nmnopqr");
    try fake.show(&source.screen);
    source.feed("\x1b[3;6HX");
    try fake.show(&source.screen);
}

test "wide characters, and one replaced by narrow ones and back" {
    var source = try Source.init(2, 10);
    defer source.deinit();
    var fake = try Fake.init(2, 10);
    defer fake.deinit();
    source.feed("a\xe4\xb8\xad\xe4\xb8\xadb");
    try fake.show(&source.screen);
    source.feed("\x1b[1;3Hx"); // lands on the second half of the first wide character
    try fake.show(&source.screen);
    source.feed("\x1b[1;2H\xe4\xb8\xad\xf0\x9f\x98\x80");
    try fake.show(&source.screen);
    source.feed("\x1b[1;1H\x1b[K");
    try fake.show(&source.screen);
}

test "switching to another terminal's screen and back" {
    var shell = try Source.init(5, 20);
    defer shell.deinit();
    var editor = try Source.init(5, 20);
    defer editor.deinit();
    var fake = try Fake.init(5, 20);
    defer fake.deinit();
    shell.feed("$ ls\r\nfile one\r\n$ ");
    editor.feed("\x1b[?1049h\x1b[?1h\x1b=\x1b[?2004h\x1b[?1000;1006h\x1b[2 q\x1b]2;editor\x07\x1b[H\x1b[7m status bar \x1b[m\x1b[3;3Htext\x1b[?25l");
    try fake.show(&shell.screen);
    try fake.show(&editor.screen);
    try fake.show(&shell.screen);
    editor.feed("\x1b[?25h\x1b[4;1Hmore");
    try fake.show(&editor.screen);
}

test "a window that changed size is drawn afresh" {
    var source = try Source.init(4, 10);
    defer source.deinit();
    var fake = try Fake.init(4, 10);
    defer fake.deinit();
    source.feed("\x1b[?1h\x1b[35mabc\r\ndef");
    try fake.show(&source.screen);
    try source.screen.resize(3, 8);
    try fake.shown.resize(3, 8);
    try fake.screen.resize(3, 8);
    try fake.show(&source.screen);
}
