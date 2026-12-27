//! The few things every other file needs from the operating system: where boxstep keeps its
//! files, and reads and writes that finish what they start.
const std = @import("std");
const builtin = @import("builtin");
const c = std.c;

// libc calls the standard library has no public name for.
/// The processes in front in a terminal, by its master.
pub extern "c" fn tcgetpgrp(fd: c_int) c.pid_t;
pub extern "c" fn posix_openpt(flags: c_int) c_int;
pub extern "c" fn grantpt(fd: c_int) c_int;
pub extern "c" fn unlockpt(fd: c_int) c_int;
pub extern "c" fn ptsname(fd: c_int) ?[*:0]u8;

/// A terminal's settings, as libc's `struct termios`. Only libc looks inside: this program gets
/// them, has libc change them, and puts them back. So it is just room for the bytes, and more
/// room than any libc needs (glibc's is 60 bytes, macOS's 72). The standard library's own
/// `termios` is not used because on Linux it is the kernel's layout, which is shorter than
/// glibc's: handing that to glibc lets it write past the end.
pub const Termios = extern struct { bytes: [256]u8 align(8) = @splat(0) };
pub extern "c" fn tcgetattr(fd: c_int, settings: *Termios) c_int;
pub extern "c" fn tcsetattr(fd: c_int, when: c_int, settings: *const Termios) c_int;
pub extern "c" fn cfmakeraw(settings: *Termios) void;
/// "Change once pending output is written": 1 on Linux and macOS. The other choice, FLUSH, also
/// throws away input not yet read, which would lose what was typed while the client started.
pub const TCSADRAIN = 1;
pub extern "c" fn unsetenv(name: [*:0]const u8) c_int;
pub extern "c" fn setenv(name: [*:0]const u8, value: [*:0]const u8, overwrite: c_int) c_int;
/// Runs a program found on PATH, with the environment as it stands.
pub extern "c" fn execvp(file: [*:0]const u8, argv: [*:null]const ?[*:0]const u8) c_int;
pub extern "c" fn realpath(path: [*:0]const u8, resolved: [*]u8) ?[*:0]u8;
// Declared here because a request number does not fit a C int on macOS.
pub extern "c" fn ioctl(fd: c_int, request: c_ulong, ...) c_int;

/// The three ioctl requests a terminal host needs. Their numbers differ by system, and the
/// standard library does not name all of them on macOS, so they are spelled out here.
const Requests = struct { get_size: c_ulong, set_size: c_ulong, set_controlling: c_ulong };
pub const request: Requests = switch (builtin.os.tag) {
    .linux => .{ .get_size = c.T.IOCGWINSZ, .set_size = c.T.IOCSWINSZ, .set_controlling = c.T.IOCSCTTY },
    // from <sys/ttycom.h>: _IOR('t', 104, struct winsize), _IOW('t', 103, ...), _IO('t', 97)
    .macos => .{ .get_size = 0x40087468, .set_size = 0x80087467, .set_controlling = 0x20007461 },
    else => @compileError("boxstep-host runs on Linux and macOS"),
};

pub const max_path = 512;

/// A path as libc wants it: bytes with a zero after them, kept in the struct itself.
pub const Path = struct {
    buf: [max_path]u8 = undefined,
    len: usize = 0,

    pub fn z(self: *const Path) [*:0]const u8 {
        return @ptrCast(self.buf[0..self.len :0]);
    }

    pub fn slice(self: *const Path) []const u8 {
        return self.buf[0..self.len];
    }

    pub fn from(comptime fmt: []const u8, args: anytype) error{TooLong}!Path {
        var p: Path = .{};
        const out = std.fmt.bufPrint(p.buf[0 .. max_path - 1], fmt, args) catch return error.TooLong;
        p.len = out.len;
        p.buf[p.len] = 0;
        return p;
    }
};

/// The home folder, by its real path, as a workspace's is.
pub fn homeDir() ?Path {
    const home = c.getenv("HOME") orelse return null;
    var buf: [c.PATH_MAX]u8 = undefined;
    const real = realpath(home, &buf) orelse return null;
    return Path.from("{s}", .{std.mem.sliceTo(real, 0)}) catch null;
}

/// Prints the name of each folder in one, with a zero byte after each. For a child: reading a
/// folder may wait, on a disk that is far away or on a question macOS puts to the operator.
pub fn printFolders(path: [*:0]const u8) error{Unreadable}!void {
    if (c.chdir(path) != 0) return error.Unreadable;
    const dir = c.opendir(".") orelse return error.Unreadable;
    while (c.readdir(dir)) |entry| {
        const name = std.mem.sliceTo(@as([*:0]const u8, @ptrCast(&entry.name)), 0);
        if (name.len == 0 or name[0] == '.' or !std.unicode.utf8ValidateSlice(name)) continue;
        const plain = for (name) |byte| {
            if (byte < 0x20 or byte == 0x7f) break false;
        } else true;
        var buf: [1100]u8 = undefined;
        // Only a folder has a `.` in it: this follows a link, and leaves out one that can't be entered.
        const inside = std.fmt.bufPrint(&buf, "{s}/.\x00", .{name}) catch continue;
        if (!plain or c.access(@ptrCast(inside.ptr), 1) != 0) continue;
        writeAll(1, name) catch return error.Unreadable;
        writeAll(1, "\x00") catch return error.Unreadable;
    }
}

pub fn env(name: [*:0]const u8) ?[]const u8 {
    const value = c.getenv(name) orelse return null;
    const text = std.mem.span(value);
    return if (text.len == 0) null else text;
}

/// boxstep's state folder, the one the index is in: $XDG_STATE_HOME/boxstep, else
/// ~/.local/state/boxstep.
pub fn stateDir() error{ TooLong, NoHome }!Path {
    if (env("XDG_STATE_HOME")) |base| return Path.from("{s}/boxstep", .{base});
    const home = env("HOME") orelse return error.NoHome;
    return Path.from("{s}/.local/state/boxstep", .{home});
}

/// A file of the operator's settings: $XDG_CONFIG_HOME/boxstep/NAME, else ~/.config/boxstep/NAME.
pub fn configFile(name: []const u8) error{ TooLong, NoHome }!Path {
    if (env("XDG_CONFIG_HOME")) |base| return Path.from("{s}/boxstep/{s}", .{ base, name });
    const home = env("HOME") orelse return error.NoHome;
    return Path.from("{s}/.config/boxstep/{s}", .{ home, name });
}

/// The socket a client finds the host on: the file BOXSTEP_HOST_SOCKET names, else `host.sock`
/// in the state folder.
pub fn socketPath() error{ TooLong, NoHome }!Path {
    if (env("BOXSTEP_HOST_SOCKET")) |named| return Path.from("{s}", .{named});
    const dir = try stateDir();
    return Path.from("{s}/host.sock", .{dir.slice()});
}

/// Makes a folder and those above it, for this person only. A folder that is there is fine.
pub fn makeDirs(path: []const u8) void {
    var i: usize = 1;
    while (i <= path.len) : (i += 1) {
        if (i == path.len or path[i] == '/') {
            const part = Path.from("{s}", .{path[0..i]}) catch return;
            _ = c.mkdir(part.z(), 0o700);
        }
    }
}

pub fn dirOf(path: []const u8) []const u8 {
    const cut = std.mem.lastIndexOfScalar(u8, path, '/') orelse return ".";
    return if (cut == 0) "/" else path[0..cut];
}

/// Writes all of `bytes`, however many calls that takes. `write` may take only part of what it is
/// given, and may be cut short by a signal; neither is an error.
pub fn writeAll(fd: c_int, bytes: []const u8) error{WriteFailed}!void {
    var done: usize = 0;
    while (done < bytes.len) {
        const n = c.write(fd, bytes.ptr + done, bytes.len - done);
        if (n < 0) {
            switch (c.errno(n)) {
                .INTR => continue,
                .AGAIN => {
                    // the other end is full: wait until it can take more
                    var fds = [_]c.pollfd{.{ .fd = fd, .events = c.POLL.OUT, .revents = 0 }};
                    _ = wait(&fds, -1);
                    continue;
                },
                else => return error.WriteFailed,
            }
        }
        done += @intCast(n);
    }
}

/// Writes what `fd` takes of `bytes` at once and returns how many that was. It never waits.
pub fn offer(fd: c_int, bytes: []const u8) usize {
    const flags = c.fcntl(fd, c.F.GETFL, @as(c_int, 0));
    if (flags < 0) return 0;
    const waits_not: c_int = @bitCast(c.O{ .NONBLOCK = true });
    if (c.fcntl(fd, c.F.SETFL, flags | waits_not) < 0) return 0;
    defer _ = c.fcntl(fd, c.F.SETFL, flags);
    const n = c.write(fd, bytes.ptr, bytes.len);
    return if (n > 0) @intCast(n) else 0;
}

/// Reads once. Returns the bytes read, an empty slice at the end of the stream, or null when the
/// read failed for good. A read cut short by a signal is tried again.
pub fn readSome(fd: c_int, buf: []u8) ?[]u8 {
    while (true) {
        const n = c.read(fd, buf.ptr, buf.len);
        if (n >= 0) return buf[0..@intCast(n)];
        if (c.errno(n) == .INTR) continue;
        return null;
    }
}

pub fn getSize(fd: c_int) ?c.winsize {
    var size: c.winsize = undefined;
    if (ioctl(fd, request.get_size, &size) != 0) return null;
    return size;
}

pub fn setSize(fd: c_int, rows: u16, cols: u16) void {
    const size: c.winsize = .{ .row = rows, .col = cols, .xpixel = 0, .ypixel = 0 };
    _ = ioctl(fd, request.set_size, &size);
}

/// Waits until one of `fds` can be read (or written, for one that asks with POLL.OUT), or
/// `timeout_ms` passes; -1 waits for ever. Each ready one gets its `revents` set. Returns how
/// many are ready, 0 on a timeout, below 0 when a signal cut the wait short. A descriptor
/// of -1 is skipped.
///
/// This is `poll` in shape and `select` underneath, on purpose. On macOS `poll` does not
/// report a terminal or a PTY as readable (it works there for sockets only), which is why
/// tmux also uses `select` on that system. `select` has one limit `poll` has not: it can't
/// watch a descriptor numbered 1024 or more.
pub fn wait(fds: []c.pollfd, timeout_ms: c_int) c_int {
    var reading: FdSet align(8) = @splat(0);
    var writing: FdSet align(8) = @splat(0);
    var highest: c_int = -1;
    for (fds) |*each| {
        each.revents = 0;
        if (each.fd < 0 or each.fd >= fd_set_bits) continue;
        const set = if (each.events & c.POLL.OUT != 0) &writing else &reading;
        set[@intCast(@divTrunc(each.fd, 8))] |= @as(u8, 1) << @intCast(@mod(each.fd, 8));
        highest = @max(highest, each.fd);
    }
    var limit: c.timeval = .{ .sec = @divTrunc(timeout_ms, 1000), .usec = @mod(timeout_ms, 1000) * 1000 };
    const woke = select(highest + 1, &reading, &writing, null, if (timeout_ms < 0) null else &limit);
    if (woke <= 0) return woke;
    for (fds) |*each| {
        if (each.fd < 0 or each.fd >= fd_set_bits) continue;
        const set = if (each.events & c.POLL.OUT != 0) &writing else &reading;
        if (set[@intCast(@divTrunc(each.fd, 8))] & (@as(u8, 1) << @intCast(@mod(each.fd, 8))) != 0) each.revents = each.events;
    }
    return woke;
}

// The set `select` takes: one bit for each descriptor, 1024 of them, on Linux and macOS
// alike. Both keep them in machine words, which on the little-endian machines this runs on
// puts descriptor n at bit n % 8 of byte n / 8.
const fd_set_bits = 1024;
const FdSet = [fd_set_bits / 8]u8;
extern "c" fn select(nfds: c_int, reading: ?*align(8) FdSet, writing: ?*align(8) FdSet, failing: ?*align(8) FdSet, timeout: ?*c.timeval) c_int;

comptime {
    if (builtin.cpu.arch.endian() != .little) @compileError("sys.wait lays out select's set for a little-endian machine");
}

/// Marks a descriptor so a program started later does not inherit it.
pub fn closeOnExec(fd: c_int) void {
    _ = c.fcntl(fd, c.F.SETFD, @as(c_int, c.FD_CLOEXEC));
}

/// The other way: the program this process becomes next keeps the descriptor.
pub fn keepOnExec(fd: c_int) void {
    _ = c.fcntl(fd, c.F.SETFD, @as(c_int, 0));
}

/// Writes a file only its owner can read, beside its place first and then renamed over it,
/// so nobody reads half of it.
pub fn writeFile(path: *const Path, bytes: []const u8) bool {
    const tmp = Path.from("{s}.tmp", .{path.slice()}) catch return false;
    const fd = c.open(tmp.z(), c.O{ .ACCMODE = .WRONLY, .CREAT = true, .TRUNC = true }, @as(c.mode_t, 0o600));
    if (fd < 0) return false;
    const ok = if (writeAll(fd, bytes)) |_| true else |_| false;
    _ = c.close(fd);
    return ok and c.rename(tmp.z(), path.z()) == 0;
}

/// A whole file, to be freed by the caller, or null when it can't be read.
pub fn readFile(alloc: std.mem.Allocator, path: [*:0]const u8) ?[]u8 {
    const fd = c.open(path, c.O{ .ACCMODE = .RDONLY }, @as(c.mode_t, 0));
    if (fd < 0) return null;
    defer _ = c.close(fd);
    var bytes: []u8 = &.{};
    var len: usize = 0;
    while (true) {
        if (len == bytes.len) bytes = alloc.realloc(bytes, @max(bytes.len * 2, 64 * 1024)) catch {
            alloc.free(bytes);
            return null;
        };
        const got = readSome(fd, bytes[len..]) orelse {
            alloc.free(bytes);
            return null;
        };
        if (got.len == 0) break;
        len += got.len;
    }
    return alloc.realloc(bytes, len) catch bytes[0..len];
}

/// A small file, read into `buf`. Unreadable is also one that does not fit. It never waits: a pipe
/// with no one writing to it reads as empty.
pub fn readSmall(path: [*:0]const u8, buf: []u8) error{ NotThere, Unreadable }![]const u8 {
    const fd = c.open(path, c.O{ .ACCMODE = .RDONLY, .NONBLOCK = true, .CLOEXEC = true }, @as(c.mode_t, 0));
    if (fd < 0) return switch (c.errno(fd)) {
        .NOENT, .NOTDIR => error.NotThere,
        else => error.Unreadable,
    };
    defer _ = c.close(fd);
    var len: usize = 0;
    while (len < buf.len) {
        const got = readSome(fd, buf[len..]) orelse return error.Unreadable;
        if (got.len == 0) return buf[0..len];
        len += got.len;
    }
    return error.Unreadable;
}

/// The full path of the program this process is running.
pub fn selfExe(buf: *[max_path]u8) ?[]const u8 {
    switch (@import("builtin").os.tag) {
        .linux => {
            const n = c.readlink("/proc/self/exe", buf, buf.len - 1);
            return if (n > 0) buf[0..@intCast(n)] else null;
        },
        .macos => {
            var raw: [max_path]u8 = undefined;
            var size: u32 = raw.len;
            if (_NSGetExecutablePath(&raw, &size) != 0) return null;
            const full = realpath(@ptrCast(&raw), buf) orelse return null;
            return std.mem.span(full);
        },
        else => return null,
    }
}

// macOS has no /proc: the loader is asked for the path the program was started from.
extern "c" fn _NSGetExecutablePath(buf: [*]u8, size: *u32) c_int;

test "a path keeps its zero" {
    const p = try Path.from("{s}/x", .{"/tmp"});
    try std.testing.expectEqualStrings("/tmp/x", p.slice());
    try std.testing.expectEqual(0, p.z()[6]);
}

test "a small file: one not there, one that can't be read and one that does not fit are told apart" {
    var buf: [64 * 1024]u8 = undefined;
    try std.testing.expectError(error.NotThere, readSmall("/nonexistent/file", &buf));
    try std.testing.expectError(error.NotThere, readSmall("/dev/null/file", &buf));
    try std.testing.expectError(error.Unreadable, readSmall("/", &buf)); // a folder
    try std.testing.expectError(error.Unreadable, readSmall("/dev/zero", &buf));
    try std.testing.expectEqualStrings("", try readSmall("/dev/null", &buf));
}

test "a path that is too long is refused" {
    const long: [max_path]u8 = @splat('a');
    try std.testing.expectError(error.TooLong, Path.from("{s}", .{long[0..]}));
}

test "the folder a path is in" {
    try std.testing.expectEqualStrings("/a/b", dirOf("/a/b/c.sock"));
    try std.testing.expectEqualStrings("/", dirOf("/c.sock"));
    try std.testing.expectEqualStrings(".", dirOf("c.sock"));
}
