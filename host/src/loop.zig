//! The host: the long-running process that owns the terminal.
//!
//! It is one thread around one call, `poll`. The host hands `poll` every file descriptor it cares
//! about and sleeps until one of them has something: a new client on the socket, typing from the
//! client, or output from the program. It deals with that and asks again. Because only one thing
//! happens at a time there are no locks, and a bug happens the same way twice.
//!
//! What the program prints goes two ways. It goes to the client as it is, and the client's real
//! terminal draws it. It also goes through the parser (`vt.zig`) into the screen model
//! (`screen.zig`), so the host always knows what the terminal is showing, client or no client.
//! When a client attaches, the host paints that picture into it (`paint.zig`) and then carries
//! on passing bytes through.
const std = @import("std");
const c = std.c;
const sys = @import("sys.zig");
const proto = @import("proto.zig");
const pty = @import("pty.zig");
const vt = @import("vt.zig");
const Screen = @import("screen.zig").Screen;
const paint = @import("paint.zig");

/// ctrl-]. Typed in a client, it detaches the client and leaves the terminal running. It is a
/// stand-in until the host has a leader key and commands of its own.
pub const detach_key = 0x1d;

pub const ServeError = error{ TooLong, NoHome, AlreadyRunning, SocketFailed };

const Client = struct {
    fd: c_int,
    decoder: proto.Decoder = .{},
    /// Whether this client has been sent the screen as it stands. Until then the program's
    /// output is kept from it: it would be drawing on a screen that is not there yet.
    painted: bool = false,

    fn send(self: *const Client, kind: proto.Kind, payload: []const u8) bool {
        sys.writeAll(self.fd, &proto.header(kind, payload.len)) catch return false;
        sys.writeAll(self.fd, payload) catch return false;
        return true;
    }

    /// Says why, then hangs up.
    fn dismiss(self: *const Client, why: []const u8) void {
        _ = self.send(.bye, why);
        _ = c.close(self.fd);
    }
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

/// Everything the host knows. At this stage: one terminal, and at most one client.
const Host = struct {
    state: sys.Path,
    terminal: ?pty.Terminal = null,
    /// What the terminal is showing, and the parser that keeps it so.
    screen: ?Screen = null,
    parser: vt.Parser = .{},
    client: ?Client = null,
    /// Something that has connected and not yet spoken. It becomes the client with its first
    /// message. Until then it might only be another host checking whether this one is alive,
    /// and that must not push a real client out.
    caller: ?c_int = null,
    /// Set when the terminal is over: the code to exit with.
    done: ?u8 = null,

    fn dropClient(self: *Host) void {
        if (self.client) |cl| _ = c.close(cl.fd);
        self.client = null;
    }

    /// The program printed something, or ended.
    fn onTerminal(self: *Host, buf: []u8) void {
        const got = sys.readSome(self.terminal.?.master, buf);
        // When the program exits, reading the master gives an error on Linux and an empty read
        // on macOS. Either way the terminal is over.
        if (got == null or got.?.len == 0) {
            const code = self.terminal.?.reap();
            self.terminal = null;
            if (self.screen) |*s| s.deinit();
            self.screen = null;
            if (self.client) |cl| cl.dismiss("the shell exited");
            self.client = null;
            self.done = code orelse 1;
            return;
        }
        if (self.screen) |*s| self.parser.feed(s, got.?);
        if (self.client) |*cl| {
            if (cl.painted and !cl.send(.output, got.?)) self.dropClient();
        }
    }

    /// Sends the client the screen as it stands. Returns false when the client is gone.
    fn repaint(self: *Host) bool {
        const cl = &self.client.?;
        var out: paint.Out = .{ .alloc = std.heap.c_allocator };
        defer out.deinit();
        paint.paint(&out, &self.screen.?);
        // Out of memory: the client gets a blank screen and whatever is printed from here on.
        var rest: []const u8 = if (out.failed) "" else out.slice();
        while (rest.len > 0) {
            const part = rest[0..@min(rest.len, 32 * 1024)]; // a message has a size limit
            if (!cl.send(.output, part)) {
                self.dropClient();
                return false;
            }
            rest = rest[part.len..];
        }
        cl.painted = true;
        return true;
    }

    /// Bytes arrived from the client. They may hold part of a message, or several.
    fn onClient(self: *Host, bytes: []const u8) void {
        var rest = bytes;
        while (rest.len > 0) {
            const cl = &(self.client orelse return);
            rest = rest[cl.decoder.feed(rest)..];
            while (true) {
                const msg = (cl.decoder.next() catch {
                    cl.dismiss("the client sent a message the host can't read");
                    self.client = null;
                    return;
                }) orelse break;
                if (!self.onMessage(msg)) return;
            }
        }
    }

    /// One whole message from the client. Returns false when the client is gone afterwards.
    fn onMessage(self: *Host, msg: proto.Message) bool {
        const cl = &self.client.?;
        switch (msg.kind) {
            .resize => if (proto.parseResize(msg.payload)) |size| {
                if (self.terminal) |*t| {
                    // The model first, then the PTY: the program redraws for the new size, and
                    // what it draws must land on a model that is already that size.
                    self.screen.?.resize(size.rows, size.cols) catch {};
                    t.resize(size.rows, size.cols);
                    // A client's first message is its size. Now it can be shown the screen.
                    if (!cl.painted and !self.repaint()) return false;
                } else {
                    // The first client's first message: now the size is known, start the shell,
                    // and a blank screen of that size for it to draw on.
                    var blank = Screen.init(std.heap.c_allocator, size.rows, size.cols) catch null;
                    const started = if (blank != null) pty.spawn(shell(), pty.nextId(self.state.slice()), size.rows, size.cols) catch null else null;
                    if (started == null) {
                        if (blank) |*made| made.deinit();
                        cl.dismiss("the host could not start a shell");
                        self.client = null;
                        self.done = 1;
                        return false;
                    }
                    self.terminal = started;
                    self.screen = blank;
                    self.parser = .{};
                    cl.painted = true; // a new terminal has nothing on it to paint
                }
            },
            .input => if (self.terminal) |t| {
                if (std.mem.indexOfScalar(u8, msg.payload, detach_key)) |at| {
                    sys.writeAll(t.master, msg.payload[0..at]) catch {};
                    cl.dismiss("detached");
                    self.client = null;
                    return false;
                }
                sys.writeAll(t.master, msg.payload) catch {};
            },
            else => {},
        }
        return true;
    }

    /// The caller spoke, so it is a client. There is one client at a time, and the newest wins:
    /// a window left attached somewhere else must not lock you out.
    fn promote(self: *Host, fd: c_int, first: []const u8) void {
        if (self.client) |cl| cl.dismiss("another window attached");
        self.client = .{ .fd = fd };
        self.caller = null;
        self.onClient(first);
    }
};

/// Runs the host until its terminal's program exits. Returns that program's exit code.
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
    while (host.done == null) {
        // Slot 0 is always the socket. The others are -1 when there is nothing to watch, and
        // poll skips a negative descriptor.
        var fds = [4]c.pollfd{
            .{ .fd = listener, .events = c.POLL.IN, .revents = 0 },
            .{ .fd = if (host.terminal) |t| t.master else -1, .events = c.POLL.IN, .revents = 0 },
            .{ .fd = if (host.client) |cl| cl.fd else -1, .events = c.POLL.IN, .revents = 0 },
            .{ .fd = host.caller orelse -1, .events = c.POLL.IN, .revents = 0 },
        };
        if (c.poll(&fds, fds.len, -1) < 0) continue; // cut short by a signal: ask again

        if (fds[1].revents != 0) host.onTerminal(&buf);

        if (fds[2].revents != 0 and host.client != null and host.client.?.fd == fds[2].fd) {
            const got = sys.readSome(fds[2].fd, &buf);
            if (got == null or got.?.len == 0) host.dropClient() else host.onClient(got.?);
        }

        if (fds[3].revents != 0) {
            const got = sys.readSome(fds[3].fd, &buf);
            if (got == null or got.?.len == 0) {
                _ = c.close(fds[3].fd); // it hung up without a word
                host.caller = null;
            } else host.promote(fds[3].fd, got.?);
        }

        if (fds[0].revents != 0) {
            const fd = c.accept(listener, null, null);
            if (fd >= 0) {
                sys.closeOnExec(fd);
                if (host.caller) |old| _ = c.close(old); // one caller at a time, too
                host.caller = fd;
            }
        }
    }
    return host.done.?;
}
