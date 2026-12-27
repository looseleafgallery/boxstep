//! The screen model: what a terminal would be showing, kept in memory.
//!
//! A real terminal emulator turns a program's output into pixels. This turns it into a grid of
//! cells, each a character and how it is drawn, plus the cursor and the handful of settings a
//! program can change. Nothing here draws anything. The parser (`vt.zig`) calls the five methods
//! at the bottom (`print`, `execute`, `escDispatch`, `csiDispatch`, `oscDispatch`) and the grid
//! changes. `render.zig` reads the result and writes the bytes that show it on a real terminal.
//!
//! Things worth knowing before reading on:
//!
//! - There are two grids. Full-screen programs (an editor, a pager) switch to the "alternate"
//!   one and switch back when they leave, which is how your shell's text reappears after vim.
//! - Lines that scroll off the top of the main grid go into `history`, the scrollback. It is in
//!   memory only and holds a fixed number of lines.
//! - A wide character takes two cells: a `head` that holds it and a `tail` that holds nothing.
//! - Rows and columns count from 0 here. The sequences count from 1; the methods convert.
const std = @import("std");
const vt = @import("vt.zig");
const width = @import("width.zig");
const Look = @import("look.zig").Look;

pub const history_max = 2000;

pub const Color = union(enum) {
    default,
    /// One of the 256 numbered colours. 0 to 7 are the classic eight, 8 to 15 their bright forms.
    indexed: u8,
    rgb: [3]u8,
};

pub const Style = packed struct(u8) {
    bold: bool = false,
    dim: bool = false,
    italic: bool = false,
    underline: bool = false,
    blink: bool = false,
    inverse: bool = false,
    hidden: bool = false,
    strike: bool = false,
};

/// How a cell is drawn.
pub const Attr = struct {
    fg: Color = .default,
    bg: Color = .default,
    style: Style = .{},
    /// Set on what boxstep draws, in place of the rest: what it means. `look.zig` says how that is
    /// drawn. No program can set it.
    look: Look = .none,

    pub fn eql(a: Attr, b: Attr) bool {
        return std.meta.eql(a, b);
    }
};

pub const Cell = struct {
    char: u21 = ' ',
    part: enum(u2) { single, head, tail } = .single,
    attr: Attr = .{},

    pub fn isBlank(self: Cell) bool {
        return std.meta.eql(self, Cell{});
    }
};

/// Where the cursor is and what goes with it. `ESC 7` saves all of this and `ESC 8` puts it back.
pub const Cursor = struct {
    row: u16 = 0,
    col: u16 = 0,
    attr: Attr = .{},
    /// Set after a character is put in the last column. The cursor stays on that column, and
    /// only the next character moves it to the next line. This is why a line exactly as wide as
    /// the screen is not followed by a blank one.
    pending_wrap: bool = false,
    /// When set, row numbers a program gives count from the top of the scrolling region.
    origin: bool = false,
    /// Each of the two character sets can be switched to line-drawing characters.
    g0_drawing: bool = false,
    g1_drawing: bool = false,
    /// Whether the second set is the one in use.
    shifted: bool = false,
};

/// Settings a program switches on and off. The host tracks them so it can put a newly attached
/// terminal into the same state.
pub const Modes = struct {
    autowrap: bool = true,
    cursor_visible: bool = true,
    /// Arrow keys send `ESC O A` instead of `ESC [ A`. Full-screen programs ask for this.
    app_cursor: bool = false,
    app_keypad: bool = false,
    /// A paste is wrapped in markers, so the program can tell it from typing.
    bracketed_paste: bool = false,
    mouse_press: bool = false,
    mouse_drag: bool = false,
    mouse_all: bool = false,
    mouse_sgr: bool = false,
    focus_events: bool = false,
};

const History = struct {
    /// A ring: `lines[start]` is the oldest, and there are `count` of them.
    lines: [][]Cell,
    start: usize = 0,
    count: usize = 0,

    pub fn line(self: *const History, index: usize) []const Cell {
        return self.lines[(self.start + index) % self.lines.len];
    }
};

pub const Screen = struct {
    alloc: std.mem.Allocator,
    rows: u16,
    cols: u16,
    /// The main grid and the alternate one, each `rows * cols` cells, row after row.
    grids: [2][]Cell,
    /// Whether the alternate grid is the one in use.
    alt: bool = false,
    cursor: Cursor = .{},
    /// What `ESC 7` saved, for each grid.
    saved: [2]Cursor = .{ .{}, .{} },
    /// The scrolling region: the rows, first and last, that move when the screen scrolls.
    top: u16 = 0,
    bottom: u16,
    modes: Modes = .{},
    /// The cursor's shape as the program asked for it (`ESC [ n SP q`), 0 for the default.
    cursor_shape: u8 = 0,
    history: History,
    title: [256]u8 = undefined,
    title_len: usize = 0,
    /// The last character printed, for the sequence that repeats it.
    last_char: u21 = 0,
    /// What the program is owed for the questions it printed: the host types it back and empties
    /// this. A question that finds no room goes unanswered.
    reply: [256]u8 = undefined,
    reply_len: usize = 0,

    pub fn init(alloc: std.mem.Allocator, rows: u16, cols: u16) !Screen {
        const r = @max(rows, 1);
        const c = @max(cols, 1);
        const main = try blankGrid(alloc, r, c);
        errdefer alloc.free(main);
        const other = try blankGrid(alloc, r, c);
        errdefer alloc.free(other);
        const lines = try alloc.alloc([]Cell, history_max);
        return .{ .alloc = alloc, .rows = r, .cols = c, .grids = .{ main, other }, .bottom = r - 1, .history = .{ .lines = lines } };
    }

    pub fn deinit(self: *Screen) void {
        self.clearHistory();
        self.alloc.free(self.history.lines);
        self.alloc.free(self.grids[0]);
        self.alloc.free(self.grids[1]);
    }

    fn blankGrid(alloc: std.mem.Allocator, rows: u16, cols: u16) ![]Cell {
        const cells = try alloc.alloc(Cell, @as(usize, rows) * cols);
        @memset(cells, Cell{});
        return cells;
    }

    /// One row of a grid: 0 for the main one, 1 for the alternate.
    pub fn rowOf(self: *const Screen, which: usize, row: u16) []Cell {
        const from = @as(usize, row) * self.cols;
        return self.grids[which][from .. from + self.cols];
    }

    fn line(self: *const Screen, row: u16) []Cell {
        return self.rowOf(@intFromBool(self.alt), row);
    }

    /// A cell with nothing in it, in the background colour now in use. Erasing fills with this,
    /// which is how a program paints a whole line in a colour.
    fn blank(self: *const Screen) Cell {
        return .{ .attr = .{ .bg = self.cursor.attr.bg } };
    }

    // ---- scrolling and the scrollback

    fn clearHistory(self: *Screen) void {
        for (0..self.history.count) |i| self.alloc.free(self.history.lines[(self.history.start + i) % history_max]);
        self.history.start = 0;
        self.history.count = 0;
    }

    /// Keeps a copy of a line that is about to leave the top of the main grid.
    fn remember(self: *Screen, cells: []const Cell) void {
        var len = cells.len;
        while (len > 0 and cells[len - 1].isBlank()) len -= 1;
        const copy = self.alloc.dupe(Cell, cells[0..len]) catch return; // out of memory: the line is not kept
        const h = &self.history;
        if (h.count == history_max) {
            self.alloc.free(h.lines[h.start]);
            h.lines[h.start] = copy;
            h.start = (h.start + 1) % history_max;
        } else {
            h.lines[(h.start + h.count) % history_max] = copy;
            h.count += 1;
        }
    }

    /// Moves the rows `first` to `last` up by `count`; blank rows come in at the bottom.
    fn scrollUp(self: *Screen, first: u16, last: u16, count: u16, keep: bool) void {
        const n = @min(count, last - first + 1);
        if (n == 0) return;
        if (keep and !self.alt and first == 0) {
            for (0..n) |row| self.remember(self.line(@intCast(row)));
        }
        const grid = self.grids[@intFromBool(self.alt)];
        const cols: usize = self.cols;
        const start = first * cols;
        const end = (@as(usize, last) + 1) * cols;
        std.mem.copyForwards(Cell, grid[start .. end - n * cols], grid[start + n * cols .. end]);
        @memset(grid[end - n * cols .. end], self.blank());
    }

    /// Moves the rows `first` to `last` down by `count`; blank rows come in at the top.
    fn scrollDown(self: *Screen, first: u16, last: u16, count: u16) void {
        const n = @min(count, last - first + 1);
        if (n == 0) return;
        const grid = self.grids[@intFromBool(self.alt)];
        const cols: usize = self.cols;
        const start = first * cols;
        const end = (@as(usize, last) + 1) * cols;
        std.mem.copyBackwards(Cell, grid[start + n * cols .. end], grid[start .. end - n * cols]);
        @memset(grid[start .. start + n * cols], self.blank());
    }

    /// Down one line, scrolling when the cursor is on the last row of the region. A line feed.
    fn index(self: *Screen) void {
        if (self.cursor.row == self.bottom) {
            self.scrollUp(self.top, self.bottom, 1, true);
        } else if (self.cursor.row < self.rows - 1) self.cursor.row += 1;
    }

    fn reverseIndex(self: *Screen) void {
        if (self.cursor.row == self.top) {
            self.scrollDown(self.top, self.bottom, 1);
        } else if (self.cursor.row > 0) self.cursor.row -= 1;
    }

    // ---- moving the cursor

    fn moveTo(self: *Screen, row: u16, col: u16) void {
        self.cursor.row = @min(row, self.rows - 1);
        self.cursor.col = @min(col, self.cols - 1);
        self.cursor.pending_wrap = false;
    }

    /// Goes to a row a program named, which counts from the region's top in origin mode.
    fn moveToRow(self: *Screen, row: u16, col: u16) void {
        if (self.cursor.origin) {
            self.moveTo(@min(self.top +| row, self.bottom), col);
        } else self.moveTo(row, col);
    }

    fn up(self: *Screen, count: u16) void {
        // The cursor stops at the region's edge when it starts inside the region.
        const limit: u16 = if (self.cursor.row >= self.top) self.top else 0;
        self.moveTo(@max(self.cursor.row -| count, limit), self.cursor.col);
    }

    fn down(self: *Screen, count: u16) void {
        const limit: u16 = if (self.cursor.row <= self.bottom) self.bottom else self.rows - 1;
        self.moveTo(@min(self.cursor.row +| count, limit), self.cursor.col);
    }

    fn tab(self: *Screen, count: u16) void {
        // Tab stops are every eight columns. Programs can set their own; none the host has met do.
        var col = self.cursor.col;
        for (0..count) |_| col = @min((col / 8 + 1) * 8, self.cols - 1);
        self.cursor.col = col;
    }

    fn backTab(self: *Screen, count: u16) void {
        var col = self.cursor.col;
        for (0..count) |_| col = if (col == 0) 0 else (col - 1) / 8 * 8;
        self.moveTo(self.cursor.row, col);
    }

    // ---- changing cells

    /// Puts right any wide character cut in half between `from` and `to` on a row: a head with
    /// no tail after it, or a tail with no head before it, becomes a space.
    fn mend(self: *Screen, row: u16, from: u16, to: u16) void {
        const cells = self.line(row);
        var col: usize = from -| 1;
        const end: usize = @min(@as(usize, to) + 1, cells.len);
        while (col < end) : (col += 1) {
            const whole = switch (cells[col].part) {
                .single => true,
                .head => col + 1 < cells.len and cells[col + 1].part == .tail,
                .tail => col > 0 and cells[col - 1].part == .head,
            };
            if (!whole) {
                cells[col].char = ' ';
                cells[col].part = .single;
            }
        }
    }

    fn eraseCells(self: *Screen, row: u16, from: u16, to: u16) void {
        if (from >= to) return;
        @memset(self.line(row)[from..to], self.blank());
        self.mend(row, from, to);
    }

    fn eraseDisplay(self: *Screen, how: u16) void {
        const cur = self.cursor;
        switch (how) {
            0 => { // from the cursor to the end
                self.eraseCells(cur.row, cur.col, self.cols);
                for (cur.row + 1..self.rows) |row| self.eraseCells(@intCast(row), 0, self.cols);
            },
            1 => { // from the start to the cursor
                for (0..cur.row) |row| self.eraseCells(@intCast(row), 0, self.cols);
                self.eraseCells(cur.row, 0, cur.col + 1);
            },
            2 => for (0..self.rows) |row| self.eraseCells(@intCast(row), 0, self.cols),
            3 => self.clearHistory(),
            else => {},
        }
        self.cursor.pending_wrap = false;
    }

    fn eraseLine(self: *Screen, how: u16) void {
        const cur = self.cursor;
        switch (how) {
            0 => self.eraseCells(cur.row, cur.col, self.cols),
            1 => self.eraseCells(cur.row, 0, cur.col + 1),
            2 => self.eraseCells(cur.row, 0, self.cols),
            else => {},
        }
        self.cursor.pending_wrap = false;
    }

    /// Opens a gap of `count` blank cells at the cursor; the rest of the line moves right.
    fn insertCells(self: *Screen, count: u16) void {
        const cells = self.line(self.cursor.row);
        const col = self.cursor.col;
        const n = @min(count, self.cols - col);
        std.mem.copyBackwards(Cell, cells[col + n ..], cells[col .. cells.len - n]);
        @memset(cells[col .. col + n], self.blank());
        self.mend(self.cursor.row, col, self.cols);
        self.cursor.pending_wrap = false;
    }

    /// Removes `count` cells at the cursor; the rest of the line moves left.
    fn deleteCells(self: *Screen, count: u16) void {
        const cells = self.line(self.cursor.row);
        const col = self.cursor.col;
        const n = @min(count, self.cols - col);
        std.mem.copyForwards(Cell, cells[col .. cells.len - n], cells[col + n ..]);
        @memset(cells[cells.len - n ..], self.blank());
        self.mend(self.cursor.row, col, self.cols);
        self.cursor.pending_wrap = false;
    }

    fn inRegion(self: *const Screen) bool {
        return self.cursor.row >= self.top and self.cursor.row <= self.bottom;
    }

    // ---- the two grids, saving, resetting, resizing

    fn useAlt(self: *Screen, on: bool, clear: bool) void {
        if (on == self.alt) return;
        self.alt = on;
        if (on and clear) @memset(self.grids[1], Cell{});
        self.cursor.pending_wrap = false;
    }

    fn save(self: *Screen) void {
        self.saved[@intFromBool(self.alt)] = self.cursor;
    }

    fn restore(self: *Screen) void {
        self.cursor = self.saved[@intFromBool(self.alt)];
        self.cursor.row = @min(self.cursor.row, self.rows - 1);
        self.cursor.col = @min(self.cursor.col, self.cols - 1);
    }

    /// Back to how a new terminal starts. `soft` keeps what is on the screen.
    fn reset(self: *Screen, soft: bool) void {
        const at = self.cursor;
        self.cursor = .{};
        self.saved = .{ .{}, .{} };
        self.top = 0;
        self.bottom = self.rows - 1;
        self.cursor_shape = 0;
        if (soft) {
            self.cursor.row = at.row;
            self.cursor.col = at.col;
            const keep = self.modes;
            self.modes = .{ .bracketed_paste = keep.bracketed_paste, .mouse_press = keep.mouse_press, .mouse_drag = keep.mouse_drag, .mouse_all = keep.mouse_all, .mouse_sgr = keep.mouse_sgr, .focus_events = keep.focus_events };
            return;
        }
        self.modes = .{};
        self.alt = false;
        @memset(self.grids[0], Cell{});
        @memset(self.grids[1], Cell{});
        self.clearHistory();
        self.title_len = 0;
    }

    /// The window changed size. What fits is kept, from the top left. When the main grid loses
    /// rows and the cursor would fall off the bottom, the top rows go to the scrollback instead,
    /// so the line being typed on stays in view. Lines are not re-wrapped to a new width.
    pub fn resize(self: *Screen, rows: u16, cols: u16) !void {
        const r = @max(rows, 1);
        const c = @max(cols, 1);
        if (r == self.rows and c == self.cols) return;
        const main = try blankGrid(self.alloc, r, c);
        errdefer self.alloc.free(main);
        const other = try blankGrid(self.alloc, r, c);

        // The main grid's cursor is the live one, or the one put aside on entering the other grid.
        const main_cursor = if (self.alt) &self.saved[0] else &self.cursor;
        const off: u16 = if (main_cursor.row >= r) main_cursor.row - r + 1 else 0;
        const was_alt = self.alt;
        self.alt = false;
        for (0..off) |row| self.remember(self.line(@intCast(row)));
        self.alt = was_alt;
        main_cursor.row -= off;

        const keep_cols = @min(c, self.cols);
        for ([2][]Cell{ main, other }, 0..) |grid, which| {
            const shift = if (which == 0) off else 0;
            const keep_rows = @min(r, self.rows - shift);
            for (0..keep_rows) |row| {
                const old = self.rowOf(which, @intCast(row + shift));
                @memcpy(grid[row * c ..][0..keep_cols], old[0..keep_cols]);
            }
        }
        self.alloc.free(self.grids[0]);
        self.alloc.free(self.grids[1]);
        self.grids = .{ main, other };
        self.rows = r;
        self.cols = c;
        self.top = 0;
        self.bottom = r - 1;
        for ([_]*Cursor{ &self.cursor, &self.saved[0], &self.saved[1] }) |cur| {
            cur.row = @min(cur.row, r - 1);
            cur.col = @min(cur.col, c - 1);
            cur.pending_wrap = false;
        }
        // A wide character at the new right edge may have lost its second half.
        const now_alt = self.alt;
        for ([_]bool{ false, true }) |which| {
            self.alt = which;
            for (0..r) |row| self.mend(@intCast(row), c - 1, c);
        }
        self.alt = now_alt;
    }

    // ---- what the parser calls

    pub fn print(self: *Screen, char: u21) void {
        const cur = &self.cursor;
        var ch = char;
        const drawing = if (cur.shifted) cur.g1_drawing else cur.g0_drawing;
        if (drawing and ch >= 0x60 and ch <= 0x7e) ch = line_drawing[ch - 0x60];
        const w: u16 = width.of(ch);
        // A mark that joins the character before it. A cell holds one code point, so it is
        // dropped: the limit of this model that shows most (an accent typed as its own mark).
        if (w == 0 or w > self.cols) return;

        if (cur.pending_wrap) {
            cur.pending_wrap = false;
            cur.col = 0;
            self.index();
        }
        if (w == 2 and cur.col == self.cols - 1) {
            // A wide character does not fit in the last column: it goes to the next line.
            if (self.modes.autowrap) {
                self.eraseCells(cur.row, cur.col, self.cols);
                cur.col = 0;
                self.index();
            } else cur.col -= 1;
        }
        const cells = self.line(cur.row);
        cells[cur.col] = .{ .char = ch, .part = if (w == 2) .head else .single, .attr = cur.attr };
        if (w == 2) cells[cur.col + 1] = .{ .char = ' ', .part = .tail, .attr = cur.attr };
        self.mend(cur.row, cur.col, cur.col + w);
        self.last_char = ch;

        if (cur.col + w >= self.cols) {
            cur.col = self.cols - 1;
            cur.pending_wrap = self.modes.autowrap;
        } else cur.col += w;
    }

    pub fn execute(self: *Screen, byte: u8) void {
        const cur = &self.cursor;
        switch (byte) {
            0x08 => { // backspace: left one, erasing nothing
                cur.col -|= 1;
                cur.pending_wrap = false;
            },
            0x09 => self.tab(1),
            0x0a, 0x0b, 0x0c => self.index(), // line feed: down one, same column
            0x0d => { // carriage return
                cur.col = 0;
                cur.pending_wrap = false;
            },
            0x0e => cur.shifted = true,
            0x0f => cur.shifted = false,
            else => {}, // the bell among them: the client's terminal has already rung
        }
    }

    pub fn escDispatch(self: *Screen, intermediate: u8, final: u8) void {
        switch (intermediate) {
            0 => switch (final) {
                '7' => self.save(),
                '8' => self.restore(),
                'D' => self.index(),
                'E' => {
                    self.cursor.col = 0;
                    self.cursor.pending_wrap = false;
                    self.index();
                },
                'M' => self.reverseIndex(),
                'c' => self.reset(false),
                '=' => self.modes.app_keypad = true,
                '>' => self.modes.app_keypad = false,
                else => {},
            },
            '(' => self.cursor.g0_drawing = final == '0',
            ')' => self.cursor.g1_drawing = final == '0',
            else => {},
        }
    }

    pub fn csiDispatch(self: *Screen, csi: *const vt.Csi) void {
        if (csi.private == '?') {
            if (csi.final == 'h' or csi.final == 'l') {
                for (csi.params[0..csi.count]) |mode| self.setMode(mode, csi.final == 'h');
            }
            return;
        }
        if (csi.private != 0) return;
        if (csi.intermediate != 0) {
            if (csi.intermediate == ' ' and csi.final == 'q') self.cursor_shape = @truncate(csi.get(0, 0));
            if (csi.intermediate == '!' and csi.final == 'p') self.reset(true);
            return;
        }
        const n = csi.get(0, 1);
        const cur = &self.cursor;
        switch (csi.final) {
            'A' => self.up(n),
            'B', 'e' => self.down(n),
            'C', 'a' => self.moveTo(cur.row, cur.col +| n),
            'D' => self.moveTo(cur.row, cur.col -| n),
            'E' => {
                self.down(n);
                cur.col = 0;
            },
            'F' => {
                self.up(n);
                cur.col = 0;
            },
            'G', '`' => self.moveTo(cur.row, n - 1),
            'H', 'f' => self.moveToRow(n - 1, csi.get(1, 1) - 1),
            'd' => self.moveToRow(n - 1, cur.col),
            'I' => self.tab(n),
            'Z' => self.backTab(n),
            'J' => self.eraseDisplay(csi.get(0, 0)),
            'K' => self.eraseLine(csi.get(0, 0)),
            '@' => self.insertCells(n),
            'P' => self.deleteCells(n),
            'X' => {
                self.eraseCells(cur.row, cur.col, @min(cur.col +| n, self.cols));
                cur.pending_wrap = false;
            },
            // Insert and delete lines are scrolls of the part of the region from the cursor down.
            'L' => if (self.inRegion()) {
                self.scrollDown(cur.row, self.bottom, n);
                self.moveTo(cur.row, 0);
            },
            'M' => if (self.inRegion()) {
                self.scrollUp(cur.row, self.bottom, n, false);
                self.moveTo(cur.row, 0);
            },
            'S' => self.scrollUp(self.top, self.bottom, n, false),
            'T' => self.scrollDown(self.top, self.bottom, n),
            'b' => if (self.last_char != 0) {
                for (0..n) |_| self.print(self.last_char);
            },
            'r' => {
                const first = n - 1;
                const last = @min(csi.get(1, self.rows), self.rows) - 1;
                if (first < last) {
                    self.top = first;
                    self.bottom = last;
                    self.moveToRow(0, 0);
                }
            },
            's' => self.save(),
            'u' => self.restore(),
            'm' => self.setAttr(csi),
            'c' => if (csi.get(0, 0) == 0) self.answer("\x1b[?62;22c", .{}), // a VT220 with colour
            'n' => switch (csi.get(0, 0)) {
                5 => self.answer("\x1b[0n", .{}), // nothing is wrong
                6 => {
                    const from: u16 = if (cur.origin) self.top else 0;
                    self.answer("\x1b[{d};{d}R", .{ cur.row -| from + 1, cur.col + 1 });
                },
                else => {},
            },
            else => {},
        }
    }

    /// INVARIANT: an answer holds nothing the program chose but where its cursor is, and no
    /// newline: it arrives as typing, wherever the question came from.
    fn answer(self: *Screen, comptime fmt: []const u8, args: anytype) void {
        const said = std.fmt.bufPrint(self.reply[self.reply_len..], fmt, args) catch return;
        self.reply_len += said.len;
    }

    fn setMode(self: *Screen, mode: u16, on: bool) void {
        const m = &self.modes;
        switch (mode) {
            1 => m.app_cursor = on,
            6 => {
                self.cursor.origin = on;
                self.moveToRow(0, 0);
            },
            7 => {
                m.autowrap = on;
                if (!on) self.cursor.pending_wrap = false;
            },
            25 => m.cursor_visible = on,
            47, 1047 => self.useAlt(on, mode == 1047),
            1048 => if (on) self.save() else self.restore(),
            1049 => if (on) {
                self.save();
                self.useAlt(true, true);
            } else {
                self.useAlt(false, false);
                self.restore();
            },
            1000 => m.mouse_press = on,
            1002 => m.mouse_drag = on,
            1003 => m.mouse_all = on,
            1006 => m.mouse_sgr = on,
            1004 => m.focus_events = on,
            2004 => m.bracketed_paste = on,
            else => {},
        }
    }

    /// `ESC [ ... m`: how the characters that follow are drawn. Each number changes one thing.
    fn setAttr(self: *Screen, csi: *const vt.Csi) void {
        const attr = &self.cursor.attr;
        if (csi.count == 0) {
            attr.* = .{};
            return;
        }
        var i: usize = 0;
        while (i < csi.count) {
            const code = csi.params[i];
            // The parts that belong to this number: those after it joined by colons.
            var parts: usize = 0;
            while (i + 1 + parts < csi.count and csi.sub[i + 1 + parts]) parts += 1;
            switch (code) {
                0 => attr.* = .{},
                1 => attr.style.bold = true,
                2 => attr.style.dim = true,
                3 => attr.style.italic = true,
                4 => attr.style.underline = parts == 0 or csi.params[i + 1] != 0,
                5, 6 => attr.style.blink = true,
                7 => attr.style.inverse = true,
                8 => attr.style.hidden = true,
                9 => attr.style.strike = true,
                21 => attr.style.underline = true,
                22 => {
                    attr.style.bold = false;
                    attr.style.dim = false;
                },
                23 => attr.style.italic = false,
                24 => attr.style.underline = false,
                25 => attr.style.blink = false,
                27 => attr.style.inverse = false,
                28 => attr.style.hidden = false,
                29 => attr.style.strike = false,
                30...37 => attr.fg = .{ .indexed = @intCast(code - 30) },
                39 => attr.fg = .default,
                40...47 => attr.bg = .{ .indexed = @intCast(code - 40) },
                49 => attr.bg = .default,
                90...97 => attr.fg = .{ .indexed = @intCast(code - 90 + 8) },
                100...107 => attr.bg = .{ .indexed = @intCast(code - 100 + 8) },
                38, 48, 58 => {
                    // A colour by number (`38;5;n`) or by red, green and blue (`38;2;r;g;b`).
                    // The numbers that follow belong to it whichever way they are joined.
                    const after = csi.params[i + 1 .. csi.count];
                    var color: ?Color = null;
                    if (parts > 0) {
                        // The colon form may name a colour space before the three values.
                        const own = after[0..parts];
                        if (own.len >= 2 and own[0] == 5) color = .{ .indexed = @truncate(own[1]) };
                        if (own.len >= 4 and own[0] == 2) {
                            const rgb = if (own.len >= 5) own[2..5] else own[1..4];
                            color = .{ .rgb = .{ @truncate(rgb[0]), @truncate(rgb[1]), @truncate(rgb[2]) } };
                        }
                    } else if (after.len >= 2 and after[0] == 5) {
                        color = .{ .indexed = @truncate(after[1]) };
                        parts = 2;
                    } else if (after.len >= 4 and after[0] == 2) {
                        color = .{ .rgb = .{ @truncate(after[1]), @truncate(after[2]), @truncate(after[3]) } };
                        parts = 4;
                    }
                    if (color) |c| {
                        if (code == 38) attr.fg = c;
                        if (code == 48) attr.bg = c;
                    }
                },
                else => {},
            }
            i += 1 + parts;
        }
    }

    pub fn oscDispatch(self: *Screen, data: []const u8) void {
        // `0;text` and `2;text` set the window's title. The rest (colours, links, the
        // clipboard) the client's terminal has already acted on.
        if (data.len < 2 or data[1] != ';' or (data[0] != '0' and data[0] != '2')) return;
        const named = data[2..];
        self.title_len = @min(named.len, self.title.len);
        @memcpy(self.title[0..self.title_len], named[0..self.title_len]);
    }

    // ---- for tests and for anything that wants to read the screen as text

    /// The text of a row of the grid in use, without the spaces at its end.
    pub fn text(self: *const Screen, row: u16, buf: []u8) []const u8 {
        return cellsText(self.rowOf(@intFromBool(self.alt), row), buf);
    }
};

pub fn cellsText(cells: []const Cell, buf: []u8) []const u8 {
    var len: usize = 0;
    var end: usize = 0;
    for (cells) |cell| {
        if (cell.part == .tail) continue;
        len += std.unicode.utf8Encode(cell.char, buf[len..]) catch break;
        if (cell.char != ' ') end = len;
    }
    return buf[0..end];
}

/// The characters `ESC ( 0` swaps in for the bytes from backtick to tilde: boxes and lines.
const line_drawing = [31]u21{
    0x25c6, 0x2592, 0x2409, 0x240c, 0x240d, 0x240a, 0x00b0, 0x00b1, 0x2424, 0x240b, 0x2518,
    0x2510, 0x250c, 0x2514, 0x253c, 0x23ba, 0x23bb, 0x2500, 0x23bc, 0x23bd, 0x251c, 0x2524,
    0x2534, 0x252c, 0x2502, 0x2264, 0x2265, 0x03c0, 0x2260, 0x00a3, 0x00b7,
};

// ---- tests

const testing = std.testing;

/// A screen and a parser together, as the host holds them.
const Term = struct {
    screen: Screen,
    parser: vt.Parser = .{},

    fn init(rows: u16, cols: u16) !Term {
        return .{ .screen = try Screen.init(testing.allocator, rows, cols) };
    }
    fn deinit(self: *Term) void {
        self.screen.deinit();
    }
    fn feed(self: *Term, bytes: []const u8) void {
        self.parser.feed(&self.screen, bytes);
    }
    fn expectRow(self: *Term, row: u16, expected: []const u8) !void {
        var buf: [512]u8 = undefined;
        try testing.expectEqualStrings(expected, self.screen.text(row, &buf));
    }
    fn expectCursor(self: *Term, row: u16, col: u16) !void {
        try testing.expectEqual(row, self.screen.cursor.row);
        try testing.expectEqual(col, self.screen.cursor.col);
    }
};

test "text goes where the cursor is, and newline and return move it" {
    var t = try Term.init(4, 10);
    defer t.deinit();
    t.feed("one\r\ntwo");
    try t.expectRow(0, "one");
    try t.expectRow(1, "two");
    try t.expectCursor(1, 3);
}

test "a line feed alone keeps the column" {
    var t = try Term.init(4, 10);
    defer t.deinit();
    t.feed("ab\ncd");
    try t.expectRow(1, "  cd");
}

test "a full line wraps only when the next character comes" {
    var t = try Term.init(3, 4);
    defer t.deinit();
    t.feed("abcd");
    try t.expectCursor(0, 3);
    try testing.expect(t.screen.cursor.pending_wrap);
    t.feed("\r\nxy");
    try t.expectRow(1, "xy"); // not a blank line and then xy
    t.feed("\x1b[1;1Habcde");
    try t.expectRow(0, "abcd");
    try t.expectRow(1, "ey");
}

test "with autowrap off the last column is overwritten" {
    var t = try Term.init(2, 4);
    defer t.deinit();
    t.feed("\x1b[?7labcdef");
    try t.expectRow(0, "abcf");
    try t.expectRow(1, "");
}

test "the screen scrolls at the bottom and the top line goes to the scrollback" {
    var t = try Term.init(2, 8);
    defer t.deinit();
    t.feed("first\r\nsecond\r\nthird");
    try t.expectRow(0, "second");
    try t.expectRow(1, "third");
    try testing.expectEqual(1, t.screen.history.count);
    var buf: [64]u8 = undefined;
    try testing.expectEqualStrings("first", cellsText(t.screen.history.line(0), &buf));
}

test "the scrollback keeps only so many lines" {
    var t = try Term.init(2, 8);
    defer t.deinit();
    for (0..history_max + 50) |i| {
        var buf: [16]u8 = undefined;
        t.feed(std.fmt.bufPrint(&buf, "{d}\r\n", .{i}) catch unreachable);
    }
    try testing.expectEqual(history_max, t.screen.history.count);
    var buf: [64]u8 = undefined;
    try testing.expectEqualStrings("49", cellsText(t.screen.history.line(0), &buf));
}

test "moving the cursor" {
    var t = try Term.init(5, 10);
    defer t.deinit();
    t.feed("\x1b[3;4H");
    try t.expectCursor(2, 3);
    t.feed("\x1b[A\x1b[2C");
    try t.expectCursor(1, 5);
    t.feed("\x1b[9B\x1b[99D");
    try t.expectCursor(4, 0);
    t.feed("\x1b[5G\x1b[2d");
    try t.expectCursor(1, 4);
    t.feed("\x1b[H\tx");
    try t.expectCursor(0, 9);
}

test "erasing parts of the line and the screen" {
    var t = try Term.init(3, 6);
    defer t.deinit();
    t.feed("aaaaaa\r\nbbbbbb\r\ncccccc\x1b[2;3H\x1b[K");
    try t.expectRow(1, "bb");
    t.feed("\x1b[1K");
    try t.expectRow(1, "");
    t.feed("\x1b[J");
    try t.expectRow(0, "aaaaaa");
    try t.expectRow(2, "");
    t.feed("\x1b[2J");
    try t.expectRow(0, "");
}

test "erasing fills with the background colour in use" {
    var t = try Term.init(2, 4);
    defer t.deinit();
    t.feed("\x1b[44m\x1b[2J");
    try testing.expectEqual(Color{ .indexed = 4 }, t.screen.rowOf(0, 1)[3].attr.bg);
}

test "inserting and deleting characters" {
    var t = try Term.init(1, 8);
    defer t.deinit();
    t.feed("abcdef\x1b[1;3H\x1b[2@");
    try t.expectRow(0, "ab  cdef");
    t.feed("\x1b[3P");
    try t.expectRow(0, "abdef");
    t.feed("\x1b[2X");
    try t.expectRow(0, "ab  f");
}

test "a scrolling region scrolls alone" {
    var t = try Term.init(5, 6);
    defer t.deinit();
    t.feed("top\r\na\r\nb\r\nc\r\nbottom");
    t.feed("\x1b[2;4r\x1b[4;1H\nd");
    try t.expectRow(0, "top");
    try t.expectRow(1, "b");
    try t.expectRow(2, "c");
    try t.expectRow(3, "d");
    try t.expectRow(4, "bottom");
    try testing.expectEqual(0, t.screen.history.count); // only lines off the very top are kept
    t.feed("\x1b[2;1H\x1bM"); // reverse index at the region's top scrolls it down
    try t.expectRow(1, "");
    try t.expectRow(2, "b");
    try t.expectRow(4, "bottom");
}

test "inserting and deleting lines" {
    var t = try Term.init(4, 4);
    defer t.deinit();
    t.feed("a\r\nb\r\nc\r\nd\x1b[2;1H\x1b[L");
    try t.expectRow(1, "");
    try t.expectRow(2, "b");
    try t.expectRow(3, "c");
    t.feed("\x1b[2M");
    try t.expectRow(1, "c");
    try t.expectRow(2, "");
}

test "colours and styles" {
    var t = try Term.init(1, 20);
    defer t.deinit();
    t.feed("\x1b[1;31ma\x1b[0;48;5;200mb\x1b[38;2;1;2;3mc\x1b[38:2::4:5:6;4:3md\x1b[4:0;39me\x1b[mf");
    const row = t.screen.rowOf(0, 0);
    try testing.expect(row[0].attr.style.bold);
    try testing.expectEqual(Color{ .indexed = 1 }, row[0].attr.fg);
    try testing.expect(!row[1].attr.style.bold);
    try testing.expectEqual(Color{ .indexed = 200 }, row[1].attr.bg);
    try testing.expectEqual(Color{ .rgb = .{ 1, 2, 3 } }, row[2].attr.fg);
    try testing.expectEqual(Color{ .rgb = .{ 4, 5, 6 } }, row[3].attr.fg);
    try testing.expect(row[3].attr.style.underline);
    try testing.expect(!row[3].attr.style.italic); // the 3 in 4:3 is the underline's kind
    try testing.expect(!row[4].attr.style.underline);
    try testing.expectEqual(Color.default, row[4].attr.fg);
    try testing.expect(row[5].attr.eql(.{}));
}

test "a wide character takes two cells and wraps whole" {
    var t = try Term.init(2, 4);
    defer t.deinit();
    t.feed("abc\xe4\xb8\xad");
    try t.expectRow(0, "abc");
    try t.expectRow(1, "\xe4\xb8\xad");
    try testing.expectEqual(.head, t.screen.rowOf(0, 1)[0].part);
    try testing.expectEqual(.tail, t.screen.rowOf(0, 1)[1].part);
    try t.expectCursor(1, 2);
}

test "writing over half of a wide character clears the other half" {
    var t = try Term.init(1, 6);
    defer t.deinit();
    t.feed("\xe4\xb8\xad\xe4\xb8\xad\x1b[1;2Hx");
    try t.expectRow(0, " x\xe4\xb8\xad");
    t.feed("\x1b[1;3Hy");
    try t.expectRow(0, " xy");
}

test "the alternate screen keeps the main one as it was" {
    var t = try Term.init(2, 8);
    defer t.deinit();
    t.feed("shell$ \x1b[?1049h\x1b[Heditor");
    try t.expectRow(0, "editor");
    try testing.expect(t.screen.alt);
    t.feed("\x1b[?1049l");
    try t.expectRow(0, "shell$");
    try t.expectCursor(0, 7);
    t.feed("\x1b[?1049h");
    try t.expectRow(0, ""); // entered clean each time
}

test "saving and restoring the cursor" {
    var t = try Term.init(3, 8);
    defer t.deinit();
    t.feed("\x1b[2;3H\x1b[31m\x1b7\x1b[H\x1b[0mx\x1b8y");
    try testing.expectEqual(Color{ .indexed = 1 }, t.screen.rowOf(0, 1)[2].attr.fg);
    try t.expectRow(1, "  y");
}

test "line-drawing characters" {
    var t = try Term.init(1, 8);
    defer t.deinit();
    t.feed("\x1b(0lqk\x1b(Bq");
    try t.expectRow(0, "\xe2\x94\x8c\xe2\x94\x80\xe2\x94\x90q");
}

test "modes and the title are remembered" {
    var t = try Term.init(2, 8);
    defer t.deinit();
    t.feed("\x1b[?25l\x1b[?1h\x1b[?2004h\x1b[?1000;1006h\x1b=\x1b]2;my title\x07\x1b[5 q");
    const m = t.screen.modes;
    try testing.expect(!m.cursor_visible and m.app_cursor and m.bracketed_paste and m.mouse_press and m.mouse_sgr and m.app_keypad);
    try testing.expectEqualStrings("my title", t.screen.title[0..t.screen.title_len]);
    try testing.expectEqual(5, t.screen.cursor_shape);
    t.feed("\x1b[?25h\x1b[?1000l");
    try testing.expect(t.screen.modes.cursor_visible and !t.screen.modes.mouse_press);
}

test "the questions a program asks its terminal are answered, and no others" {
    var t = try Term.init(10, 20);
    defer t.deinit();
    t.feed("\x1b[c\x1b[0c\x1b[5n\x1b[3;7H\x1b[6n");
    try testing.expectEqualStrings("\x1b[?62;22c\x1b[?62;22c\x1b[0n\x1b[3;7R", t.screen.reply[0..t.screen.reply_len]);
    t.screen.reply_len = 0;
    t.feed("\x1b[2;8r\x1b[?6h\x1b[2;1H\x1b[6n"); // in origin mode a row counts from the region's top
    try testing.expectEqualStrings("\x1b[2;1R", t.screen.reply[0..t.screen.reply_len]);
    t.screen.reply_len = 0;
    t.feed("\x1b[>c\x1b[=c\x1b[?6n\x1b[1c\x1b[7n\x1b[?u\x1b[>0q");
    try testing.expectEqual(0, t.screen.reply_len);
    for (0..200) |_| t.feed("\x1b[c");
    try testing.expect(t.screen.reply_len <= t.screen.reply.len and t.screen.reply_len % 9 == 0); // whole answers
}

test "origin mode counts rows from the region's top" {
    var t = try Term.init(6, 4);
    defer t.deinit();
    t.feed("\x1b[3;5r\x1b[?6h\x1b[1;1Ha\x1b[9;1Hb");
    try t.expectRow(2, "a");
    try t.expectRow(4, "b");
}

test "repeat and full reset" {
    var t = try Term.init(2, 8);
    defer t.deinit();
    t.feed("x\x1b[3b");
    try t.expectRow(0, "xxxx");
    t.feed("\x1b[?1049h\x1b[31m\x1bc");
    try t.expectRow(0, "");
    try testing.expect(!t.screen.alt);
    try testing.expect(t.screen.cursor.attr.eql(.{}));
}

test "resizing keeps what fits" {
    var t = try Term.init(3, 6);
    defer t.deinit();
    t.feed("aaaaaa\r\nbbbbbb\r\ncc");
    try t.screen.resize(4, 4);
    try t.expectRow(0, "aaaa");
    try t.expectRow(2, "cc");
    try t.expectRow(3, "");
    try t.expectCursor(2, 2);
}

test "losing rows pushes the top into the scrollback so the cursor's line stays" {
    var t = try Term.init(4, 6);
    defer t.deinit();
    t.feed("a\r\nb\r\nc\r\nd");
    try t.screen.resize(2, 6);
    try t.expectRow(0, "c");
    try t.expectRow(1, "d");
    try t.expectCursor(1, 1);
    try testing.expectEqual(2, t.screen.history.count);
}

test "a wide character cut by a narrower window becomes a space" {
    var t = try Term.init(1, 4);
    defer t.deinit();
    t.feed("ab\xe4\xb8\xad");
    try t.screen.resize(1, 3);
    try t.expectRow(0, "ab");
    try testing.expectEqual(.single, t.screen.rowOf(0, 0)[2].part);
}
