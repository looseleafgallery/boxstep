//! The host: the long-running process that owns the terminals.
//!
//! It is one thread around one call, `poll`. The host hands `poll` every file descriptor it cares
//! about and sleeps until one of them has something: a new client on the socket, typing from the
//! client, or output from a program. It deals with that and asks again. Because only one thing
//! happens at a time there are no locks, and a bug happens the same way twice.
//!
//! The host holds any number of terminals and shows one at a time. What each program prints
//! goes through a parser (`vt.zig`) into that terminal's screen model (`screen.zig`), whether
//! or not anyone is looking. After each round of `poll` the host puts together a frame, the
//! screen of the terminal in view with the status line under it, and the renderer
//! (`render.zig`) sends the client whatever its terminal needs to match.
//!
//! What the client types goes to the terminal in view, except after the leader key (ctrl-b),
//! when the next key is a command to the host: see `command`.
const std = @import("std");
const c = std.c;
const sys = @import("sys.zig");
const proto = @import("proto.zig");
const pty = @import("pty.zig");
const vt = @import("vt.zig");
const screen_zig = @import("screen.zig");
const Screen = screen_zig.Screen;
const Cell = screen_zig.Cell;
const render = @import("render.zig");
const width = @import("width.zig");

/// ctrl-b. The key after it is the host's, not the program's. Twice sends one to the program.
pub const leader_key = 0x02;

pub const ServeError = error{ TooLong, NoHome, AlreadyRunning, SocketFailed };

const alloc = std.heap.c_allocator;

const Client = struct {
    fd: c_int,
    decoder: proto.Decoder = .{},
    /// What this client's terminal shows now. It has no size until the client says its own.
    shown: render.Shown = .{ .alloc = alloc },

    fn send(self: *const Client, kind: proto.Kind, payload: []const u8) bool {
        sys.writeAll(self.fd, &proto.header(kind, payload.len)) catch return false;
        sys.writeAll(self.fd, payload) catch return false;
        return true;
    }
};

/// One terminal: a program on a PTY, and what its screen shows.
const Term = struct {
    pty: pty.Terminal,
    screen: Screen,
    parser: vt.Parser = .{},
};

fn sockaddr(path: *const sys.Path) error{TooLong}!c.sockaddr.un {
    var addr: c.sockaddr.un = undefined;
    @memset(std.mem.asBytes(&addr), 0);
    addr.family = c.AF.UNIX;
    if (@hasField(c.sockaddr.un, "len")) addr.len = @sizeOf(c.sockaddr.un);
    // The kernel's limit on a socket's path is short (104 bytes on macOS, 108 on Linux).
    if (path.len >= addr.path.len) return error.TooLong;
    @memcpy(addr.path[0..path.len], path.slice());
    return addr;
}

pub fn connect(path: *const sys.Path) ?c_int {
    const addr = sockaddr(path) catch return null;
    const fd = c.socket(c.AF.UNIX, c.SOCK.STREAM, 0);
    if (fd < 0) return null;
    if (c.connect(fd, @ptrCast(&addr), @sizeOf(c.sockaddr.un)) != 0) {
        _ = c.close(fd);
        return null;
    }
    sys.closeOnExec(fd);
    return fd;
}

fn listenOn(path: *const sys.Path) ServeError!c_int {
    // A socket file can outlive the host that made it. If something answers on it, a host is
    // running and this one must not take its place. If nothing does, the file is left over.
    if (connect(path)) |live| {
        _ = c.close(live);
        return error.AlreadyRunning;
    }
    _ = c.unlink(path.z());
    const addr = try sockaddr(path);
    const fd = c.socket(c.AF.UNIX, c.SOCK.STREAM, 0);
    if (fd < 0) return error.SocketFailed;
    // Only this person may connect: the socket is made with no access for anyone else.
    const before = c.umask(0o177);
    const bound = c.bind(fd, @ptrCast(&addr), @sizeOf(c.sockaddr.un));
    _ = c.umask(before);
    if (bound != 0 or c.listen(fd, 4) != 0) {
        _ = c.close(fd);
        return error.SocketFailed;
    }
    sys.closeOnExec(fd);
    return fd;
}

fn shell() [*:0]const u8 {
    if (c.getenv("SHELL")) |named| {
        if (named[0] == '/') return named;
    }
    return "/bin/sh";
}

/// Everything the host knows.
const Host = struct {
    state: sys.Path,
    /// The terminals, in the order they were opened. The status line numbers them from 1.
    terms: []*Term = &.{},
    /// Which of them is in view.
    active: usize = 0,
    client: ?Client = null,
    /// Something that has connected and not yet spoken. It becomes the client with its first
    /// message. Until then it might only be another host checking whether this one is alive,
    /// and that must not push a real client out.
    caller: ?c_int = null,
    /// The client's window, as last told. Terminals get every row but the status line's.
    rows: u16 = 24,
    cols: u16 = 80,
    /// The leader key was typed: the next key is a command.
    leader: bool = false,
    /// Set while looking back through the scrollback of the terminal in view: the line, counted
    /// from the oldest one kept, that is at the top of the window. Typing then moves the view
    /// and does not reach the program.
    scroll: ?usize = null,
    /// Something in view may have changed since the client was last drawn.
    dirty: bool = false,
    /// Set when the host is over: the code to exit with.
    done: ?u8 = null,

    // ---- the client

    /// Says why, then hangs up.
    fn dismiss(self: *Host, why: []const u8) void {
        if (self.client) |*cl| {
            _ = cl.send(.bye, why);
            _ = c.close(cl.fd);
            cl.shown.deinit();
        }
        self.client = null;
        self.leader = false;
        self.scroll = null;
    }

    /// The client went away without a word, or stopped taking what it was sent.
    fn dropClient(self: *Host) void {
        if (self.client) |*cl| {
            _ = c.close(cl.fd);
            cl.shown.deinit();
        }
        self.client = null;
        self.leader = false;
        self.scroll = null;
    }

    /// The caller spoke, so it is a client. There is one client at a time, and the newest wins:
    /// a window left attached somewhere else must not lock you out.
    fn promote(self: *Host, fd: c_int, first: []const u8) void {
        self.dismiss("another window attached");
        self.client = .{ .fd = fd };
        self.caller = null;
        self.onClient(first);
    }

    /// Bytes arrived from the client. They may hold part of a message, or several.
    fn onClient(self: *Host, bytes: []const u8) void {
        var rest = bytes;
        while (rest.len > 0) {
            const cl = &(self.client orelse return);
            rest = rest[cl.decoder.feed(rest)..];
            while (true) {
                const cur = &(self.client orelse return);
                const msg = (cur.decoder.next() catch {
                    self.dismiss("the client sent a message the host can't read");
                    return;
                }) orelse break;
                switch (msg.kind) {
                    .resize => if (proto.parseResize(msg.payload)) |size| self.onResize(size.rows, size.cols),
                    .input => self.onInput(msg.payload),
                    else => {},
                }
            }
        }
    }

    // ---- terminals

    /// How many rows a terminal gets: all of them but the status line's. A window too short to
    /// spare a row has no status line.
    fn termRows(self: *const Host) u16 {
        return if (self.rows >= 3) self.rows - 1 else self.rows;
    }

    /// Opens a terminal running the shell and brings it into view.
    fn open(self: *Host) bool {
        const term = alloc.create(Term) catch return false;
        const grown = alloc.realloc(self.terms, self.terms.len + 1) catch {
            alloc.destroy(term);
            return false;
        };
        self.terms = grown[0 .. grown.len - 1]; // the list has room now; the terminal is not in it yet
        var blank = Screen.init(alloc, self.termRows(), self.cols) catch {
            alloc.destroy(term);
            return false;
        };
        const started = pty.spawn(shell(), pty.nextId(self.state.slice()), self.termRows(), self.cols) catch {
            blank.deinit();
            alloc.destroy(term);
            return false;
        };
        term.* = .{ .pty = started, .screen = blank };
        self.terms = grown;
        self.terms[grown.len - 1] = term;
        self.active = grown.len - 1;
        self.scroll = null;
        self.dirty = true;
        return true;
    }

    /// A terminal's program has ended. The one after it, or else the one before, comes into
    /// view. When it was the last terminal the host is over.
    fn close(self: *Host, index: usize) void {
        const term = self.terms[index];
        const code = term.pty.reap();
        term.screen.deinit();
        alloc.destroy(term);
        std.mem.copyForwards(*Term, self.terms[index .. self.terms.len - 1], self.terms[index + 1 ..]);
        self.terms = self.terms[0 .. self.terms.len - 1];
        if (self.terms.len == 0) {
            self.dismiss("the last terminal closed");
            self.done = code orelse 1;
            return;
        }
        if (index == self.active) self.scroll = null;
        if (self.active > index or self.active == self.terms.len) self.active -= 1;
        self.dirty = true;
    }

    /// A program printed something, or ended.
    fn onTerminal(self: *Host, index: usize, buf: []u8) void {
        const term = self.terms[index];
        const got = sys.readSome(term.pty.master, buf);
        // When the program exits, reading the master gives an error on Linux and an empty read
        // on macOS. Either way the terminal is over.
        if (got == null or got.?.len == 0) return self.close(index);
        term.parser.feed(&term.screen, got.?);
        // A terminal out of view can still change what is in view: its title is on the status line.
        self.dirty = true;
    }

    fn onResize(self: *Host, rows: u16, cols: u16) void {
        const cl = &self.client.?;
        self.rows = @max(rows, 1);
        self.cols = @max(cols, 1);
        cl.shown.resize(self.rows, self.cols) catch return self.dismiss("the host is out of memory");
        for (self.terms) |term| {
            // The model first, then the PTY: the program redraws for the new size, and what it
            // draws must land on a model that is already that size.
            term.screen.resize(self.termRows(), self.cols) catch {};
            term.pty.resize(self.termRows(), self.cols);
        }
        // The first client's first message: now the size is known, open the first terminal.
        if (self.terms.len == 0 and !self.open()) {
            self.dismiss("the host could not start a shell");
            self.done = 1;
        }
        self.dirty = true;
    }

    // ---- input

    /// What the client typed. It goes to the terminal in view, but for the leader key and the
    /// key after it.
    fn onInput(self: *Host, bytes: []const u8) void {
        if (self.scroll != null) return self.scrollKeys(bytes);
        var plain: usize = 0; // where the bytes not yet passed on begin
        for (bytes, 0..) |byte, i| {
            if (self.leader) {
                self.leader = false;
                plain = i + 1;
                self.command(byte);
                if (self.client == null or self.done != null) return;
                if (self.scroll != null) return self.scrollKeys(bytes[plain..]);
            } else if (byte == leader_key) {
                self.toTerminal(bytes[plain..i]);
                self.leader = true;
                plain = i + 1;
            }
        }
        self.toTerminal(bytes[plain..]);
    }

    fn toTerminal(self: *Host, bytes: []const u8) void {
        if (bytes.len == 0 or self.terms.len == 0) return;
        sys.writeAll(self.terms[self.active].pty.master, bytes) catch {};
    }

    /// The key after the leader. A key that is no command does nothing.
    fn command(self: *Host, key: u8) void {
        switch (key) {
            'd' => self.dismiss("detached"),
            'c' => _ = self.open(),
            'n' => self.view((self.active + 1) % self.terms.len),
            'p' => self.view((self.active + self.terms.len - 1) % self.terms.len),
            '1'...'9' => self.view(key - '1'),
            '[' => self.startScroll(),
            leader_key => self.toTerminal(&.{leader_key}),
            else => {},
        }
    }

    fn view(self: *Host, index: usize) void {
        if (index >= self.terms.len) return;
        self.active = index;
        self.scroll = null;
        self.dirty = true;
    }

    // ---- looking back

    /// Starts looking back through the terminal in view. A program on the alternate screen (an
    /// editor, a pager) has no scrollback to look through, and does its own scrolling.
    fn startScroll(self: *Host) void {
        const seen = &self.terms[self.active].screen;
        if (seen.alt) return;
        self.scroll = seen.history.count; // the top of the live screen: nothing moved yet
        self.dirty = true;
    }

    /// Keys while looking back. k and j, or the arrows, move a line; u and d, or page up and
    /// page down, half a window; g and G go to the oldest line and the newest; q or escape
    /// leaves. Nothing reaches the program.
    fn scrollKeys(self: *Host, bytes: []const u8) void {
        const count = self.terms[self.active].screen.history.count;
        const half: usize = @max(self.termRows() / 2, 1);
        var top = @min(self.scroll.?, count);
        var rest = bytes;
        while (rest.len > 0) {
            // An arrow or a paging key arrives as escape and a few more bytes, together.
            const keys = [_]struct { []const u8, u8 }{
                .{ "\x1b[A", 'k' },  .{ "\x1bOA", 'k' },  .{ "\x1b[B", 'j' }, .{ "\x1bOB", 'j' },
                .{ "\x1b[5~", 'u' }, .{ "\x1b[6~", 'd' },
            };
            var key = rest[0];
            var used: usize = 1;
            for (keys) |known| {
                if (std.mem.startsWith(u8, rest, known[0])) {
                    key = known[1];
                    used = known[0].len;
                }
            }
            rest = rest[used..];
            switch (key) {
                'k' => top -|= 1,
                'j' => top += 1,
                'u', 0x15 => top -|= half,
                'd', 0x04 => top += half,
                'g' => top = 0,
                'G' => top = count,
                'q', 0x1b, '\r' => {
                    self.scroll = null;
                    self.dirty = true;
                    return;
                },
                else => {},
            }
            top = @min(top, count);
        }
        self.scroll = top;
        self.dirty = true;
    }

    // ---- drawing

    /// A name for a terminal on the status line: the title its program set, or else the shell's.
    fn label(term: *const Term) []const u8 {
        if (term.screen.title_len > 0) return term.screen.title[0..term.screen.title_len];
        return std.fs.path.basename(std.mem.span(shell()));
    }

    /// Fills the status line: each terminal's number and name, the one in view marked, and the
    /// keys on the right when there is room for them.
    fn statusLine(self: *const Host, row: []Cell) void {
        const plain: screen_zig.Attr = .{ .style = .{ .inverse = true } };
        const marked: screen_zig.Attr = .{ .style = .{ .bold = true } };
        const quiet: screen_zig.Attr = .{ .style = .{ .inverse = true, .dim = true } };
        @memset(row, Cell{ .attr = plain });
        var col: usize = 0;
        for (self.terms, 0..) |term, i| {
            const attr = if (i == self.active) marked else plain;
            var buf: [8]u8 = undefined;
            col = put(row, col, " ", attr);
            col = put(row, col, std.fmt.bufPrint(&buf, "{d}", .{i + 1}) catch "", attr);
            col = put(row, col, " ", attr);
            col = putUpTo(row, col, label(term), attr, 24);
            col = put(row, col, " ", attr);
        }
        var buf: [64]u8 = undefined;
        const keys = if (self.scroll) |top|
            std.fmt.bufPrint(&buf, "looking back {d} lines  q leaves ", .{self.terms[self.active].screen.history.count -| top}) catch ""
        else
            "^B  c new  n next  p prev  [ look back  d detach ";
        if (col + 2 + keys.len <= row.len) _ = put(row, row.len - keys.len, keys, if (self.scroll != null) marked else quiet);
    }

    fn put(row: []Cell, col: usize, text: []const u8, attr: screen_zig.Attr) usize {
        return putUpTo(row, col, text, attr, row.len);
    }

    /// Writes text into a row from `col`, stopping at the row's end or after `most` columns.
    /// Returns the column after it.
    fn putUpTo(row: []Cell, col: usize, text: []const u8, attr: screen_zig.Attr, most: usize) usize {
        var at = col;
        var view_it = (std.unicode.Utf8View.init(text) catch return at).iterator();
        while (view_it.nextCodepoint()) |char| {
            const w: usize = width.of(char);
            if (w == 0) continue;
            if (at + w > row.len or at + w - col > most) break;
            row[at] = .{ .char = char, .part = if (w == 2) .head else .single, .attr = attr };
            if (w == 2) row[at + 1] = .{ .part = .tail, .attr = attr };
            at += w;
        }
        return at;
    }

    /// Makes the client's terminal show the terminal in view and the status line.
    fn draw(self: *Host) void {
        self.dirty = false;
        const cl = &(self.client orelse return);
        if (cl.shown.rows == 0 or self.terms.len == 0) return; // no size yet, or nothing to show
        const term = self.terms[self.active];
        const seen = &term.screen;
        const cols: usize = self.cols;

        const cells = alloc.alloc(Cell, @as(usize, self.rows) * cols) catch return;
        defer alloc.free(cells);
        @memset(cells, Cell{});
        // The terminal's rows. They are the window's size unless a resize ran out of memory.
        const grid = seen.grids[@intFromBool(seen.alt)];
        // Looking back, the window starts some lines up in the scrollback and runs on into the
        // live screen. Otherwise it starts at the live screen's first row.
        const kept = seen.history.count;
        if (self.scroll != null and seen.alt) self.scroll = null;
        const top = if (self.scroll) |at| @min(at, kept) else kept;
        for (0..@min(self.termRows(), seen.rows)) |row| {
            const from = top + row;
            const source: []const Cell = if (from < kept) seen.history.line(from) else grid[(from - kept) * seen.cols ..][0..seen.cols];
            const n = @min(cols, source.len);
            @memcpy(cells[row * cols ..][0..n], source[0..n]);
            // A line from a wider window may have been cut through a wide character.
            if (n > 0 and cells[row * cols + n - 1].part == .head) cells[row * cols + n - 1] = .{};
        }
        if (self.termRows() < self.rows) self.statusLine(cells[@as(usize, self.rows - 1) * cols ..]);

        var modes = seen.modes;
        if (self.scroll != null) modes.cursor_visible = false; // the cursor is not on these lines

        var out: render.Out = .{ .alloc = alloc };
        defer out.deinit();
        render.render(&out, &cl.shown, .{
            .rows = self.rows,
            .cols = self.cols,
            .cells = cells,
            .cursor_row = @min(seen.cursor.row, self.rows - 1),
            .cursor_col = @min(seen.cursor.col, self.cols - 1),
            .modes = modes,
            .cursor_shape = seen.cursor_shape,
            .title = label(term),
        });
        if (out.failed) return;
        var rest = out.slice();
        while (rest.len > 0) {
            const part = rest[0..@min(rest.len, 32 * 1024)]; // a message has a size limit
            if (!cl.send(.output, part)) return self.dropClient();
            rest = rest[part.len..];
        }
    }
};

/// Runs the host until its last terminal closes. Returns that terminal's program's exit code.
pub fn serve() ServeError!u8 {
    const path = try sys.socketPath();
    var host: Host = .{ .state = try sys.stateDir() };
    sys.makeDirs(host.state.slice());
    sys.makeDirs(sys.dirOf(path.slice()));

    // Writing to a client that has gone away must be an error to handle, not a signal that ends
    // the host.
    var ignore: c.Sigaction = undefined;
    @memset(std.mem.asBytes(&ignore), 0);
    ignore.handler = .{ .handler = c.SIG.IGN };
    _ = c.sigaction(.PIPE, &ignore, null);

    const listener = try listenOn(&path);
    defer {
        _ = c.close(listener);
        _ = c.unlink(path.z());
    }

    var buf: [16 * 1024]u8 = undefined;
    var fds: []c.pollfd = &.{};
    defer alloc.free(fds);
    while (host.done == null) {
        // Three fixed slots, then one for each terminal. A slot of -1 has nothing to watch, and
        // poll skips a negative descriptor.
        const fixed = 3;
        const count = fixed + host.terms.len;
        if (fds.len < count) fds = alloc.realloc(fds, count) catch return error.SocketFailed;
        fds[0] = .{ .fd = listener, .events = c.POLL.IN, .revents = 0 };
        fds[1] = .{ .fd = if (host.client) |cl| cl.fd else -1, .events = c.POLL.IN, .revents = 0 };
        fds[2] = .{ .fd = host.caller orelse -1, .events = c.POLL.IN, .revents = 0 };
        for (host.terms, 0..) |term, i| fds[fixed + i] = .{ .fd = term.pty.master, .events = c.POLL.IN, .revents = 0 };
        if (c.poll(fds.ptr, @intCast(count), -1) < 0) continue; // cut short by a signal: ask again

        // Terminals first, last to first, so one that closes does not move those still to look at.
        var i = count;
        while (i > fixed and host.done == null) {
            i -= 1;
            if (fds[i].revents != 0) host.onTerminal(i - fixed, &buf);
        }
        if (host.done != null) break;

        if (fds[1].revents != 0 and host.client != null and host.client.?.fd == fds[1].fd) {
            const got = sys.readSome(fds[1].fd, &buf);
            if (got == null or got.?.len == 0) host.dropClient() else host.onClient(got.?);
        }

        if (fds[2].revents != 0 and host.caller != null) {
            const got = sys.readSome(fds[2].fd, &buf);
            if (got == null or got.?.len == 0) {
                _ = c.close(fds[2].fd); // it hung up without a word
                host.caller = null;
            } else host.promote(fds[2].fd, got.?);
        }

        if (fds[0].revents != 0) {
            const fd = c.accept(listener, null, null);
            if (fd >= 0) {
                sys.closeOnExec(fd);
                if (host.caller) |old| _ = c.close(old); // one caller at a time, too
                host.caller = fd;
            }
        }

        if (host.dirty) host.draw();
    }
    return host.done.?;
}
