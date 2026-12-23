//! The client: the program you run in your real terminal to look through at the host.
//!
//! It does three things. It puts your terminal in raw mode, so every key arrives the moment it is
//! pressed and nothing is echoed or edited on the way. It sends what you type to the host. It
//! writes what the host sends back. It keeps nothing: close it, or lose it, and the host and the
//! program in it carry on.
const std = @import("std");
const c = std.c;
const sys = @import("sys.zig");
const proto = @import("proto.zig");
const loop = @import("loop.zig");
const render = @import("render.zig");
const look = @import("look.zig");

pub const AttachError = error{ TooLong, NoHome, NotATerminal, NoHost };

/// Your terminal's settings as they were, to put back on the way out.
var saved: ?sys.Termios = null;

fn rawMode() void {
    var settings: sys.Termios = .{};
    if (sys.tcgetattr(0, &settings) != 0) return;
    saved = settings;
    // "Cooked" mode, the default, has the kernel collect a line, handle backspace, echo each
    // key, and turn ctrl-c into a signal. Raw mode switches all of that off. The program at the
    // far end has a terminal of its own, the PTY, which does that work instead.
    sys.cfmakeraw(&settings);
    _ = sys.tcsetattr(0, sys.TCSADRAIN, &settings);
}

fn restore() void {
    if (saved) |settings| _ = sys.tcsetattr(0, sys.TCSADRAIN, &settings);
    saved = null;
}

/// Starts a host in the background. The new process leaves this terminal's session, so closing
/// the window does not take it along.
fn startHost(state: []const u8) void {
    const pid = c.fork();
    if (pid != 0) {
        // The parent, or a fork that failed: either way go and try to connect. The child exits
        // at once (see below); collecting it here keeps it from lingering as a dead entry.
        if (pid > 0) _ = c.waitpid(pid, null, 0);
        return;
    }
    _ = c.setsid();
    // A second fork: the host is then not a session leader, so it can never be given a
    // controlling terminal by accident, and its parent exits at once so nothing waits on it.
    if (c.fork() != 0) c._exit(0);
    const log = sys.Path.from("{s}/host.log", .{state}) catch c._exit(1);
    const null_fd = c.open("/dev/null", c.O{ .ACCMODE = .RDWR }, @as(c.mode_t, 0));
    const log_fd = c.open(log.z(), c.O{ .ACCMODE = .WRONLY, .CREAT = true, .APPEND = true }, @as(c.mode_t, 0o600));
    _ = c.dup2(null_fd, 0);
    _ = c.dup2(if (log_fd >= 0) log_fd else null_fd, 1);
    _ = c.dup2(if (log_fd >= 0) log_fd else null_fd, 2);
    const code = loop.serve(false) catch |err| {
        std.debug.print("boxstep-host: could not serve: {s}\n", .{@errorName(err)});
        c._exit(1);
    };
    c._exit(code);
}

pub fn connectOrStart(path: *const sys.Path, state: []const u8) ?c_int {
    if (loop.connect(path)) |fd| return fd;
    sys.makeDirs(state);
    startHost(state);
    // The host needs a moment to make its socket. Try for two seconds.
    var tries: usize = 0;
    while (tries < 50) : (tries += 1) {
        if (loop.connect(path)) |fd| return fd;
        const nap: c.timespec = .{ .sec = 0, .nsec = 40 * std.time.ns_per_ms };
        _ = c.nanosleep(&nap, null);
    }
    return null;
}

fn sendSize(sock: c_int, size: c.winsize) bool {
    const payload = proto.resizePayload(size.row, size.col);
    sys.writeAll(sock, &proto.header(.resize, payload.len)) catch return false;
    sys.writeAll(sock, &payload) catch return false;
    return true;
}

/// Attaches this terminal to the host, starting one if none is running. Returns when the host
/// says goodbye or goes away; the value is the process's exit code.
pub fn attach() AttachError!u8 {
    if (c.isatty(0) == 0 or c.isatty(1) == 0) return error.NotATerminal;
    const path = try sys.socketPath();
    const state = try sys.stateDir();
    const sock = connectOrStart(&path, state.slice()) orelse return error.NoHost;
    defer _ = c.close(sock);

    var size = sys.getSize(1) orelse c.winsize{ .row = 24, .col = 80, .xpixel = 0, .ypixel = 0 };
    // A terminal that has not been told its size reports none. Assume the classic one.
    if (size.row == 0 or size.col == 0) size = .{ .row = 24, .col = 80, .xpixel = 0, .ypixel = 0 };
    sys.writeAll(sock, &(proto.header(.colors, 1) ++ [1]u8{@backingInt(look.colorsHere())})) catch return error.NoHost;
    if (!sendSize(sock, size)) return error.NoHost;

    rawMode();
    defer restore();
    // The host draws the whole screen. It draws on the terminal's alternate screen, as a
    // full-screen program does, so what the window showed before comes back on the way out.
    sys.writeAll(1, screen_on) catch {};

    var decoder: proto.Decoder = .{};
    var buf: [16 * 1024]u8 = undefined;
    while (true) {
        var fds = [2]c.pollfd{
            .{ .fd = 0, .events = c.POLL.IN, .revents = 0 },
            .{ .fd = sock, .events = c.POLL.IN, .revents = 0 },
        };
        // Wake a few times a second even when nothing arrives, to see whether the window's size
        // changed. The usual way is a SIGWINCH handler; asking is simpler and quick enough.
        _ = sys.wait(&fds, 250);
        if (sys.getSize(1)) |now| {
            if (now.row != size.row or now.col != size.col) {
                size = now;
                if (!sendSize(sock, size)) return leave("the host went away", 1);
            }
        }

        if (fds[0].revents != 0) {
            const typed = sys.readSome(0, &buf);
            // The window is gone. The host keeps the terminal; there is no one to tell.
            if (typed == null or typed.?.len == 0) return 0;
            sys.writeAll(sock, &proto.header(.input, typed.?.len)) catch return leave("the host went away", 1);
            sys.writeAll(sock, typed.?) catch return leave("the host went away", 1);
        }

        if (fds[1].revents != 0) {
            const got = sys.readSome(sock, &buf);
            if (got == null or got.?.len == 0) return leave("the host went away", 1);
            var rest = got.?;
            while (rest.len > 0) {
                rest = rest[decoder.feed(rest)..];
                while (decoder.next() catch return leave("the host sent a message the client can't read", 1)) |msg| {
                    switch (msg.kind) {
                        .output => sys.writeAll(1, msg.payload) catch return 0,
                        .bye => return leave(msg.payload, 0),
                        else => {},
                    }
                }
            }
        }
    }
}

const screen_on = "\x1b[?1049h\x1b[H\x1b[2J";
const screen_off = "\x1b[?1049l";

fn leave(why: []const u8, code: u8) u8 {
    // The host may have switched things on in this terminal for the program in view: mouse
    // reports, the arrow keys' other form. The shell this returns to should not inherit that.
    // Then back from the alternate screen, to what the window showed before the attach.
    sys.writeAll(1, render.reset ++ "\x1b[?25h" ++ screen_off) catch {};
    restore();
    sys.writeAll(1, "\r\n[boxstep: ") catch {};
    sys.writeAll(1, why) catch {};
    sys.writeAll(1, "]\r\n") catch {};
    return code;
}
