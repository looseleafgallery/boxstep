//! A pseudo-terminal with a program running on it.
//!
//! A pseudo-terminal (PTY) is a pair of file descriptors the kernel connects back to back. The
//! program gets one end, the "slave", as its standard input, output and error, and cannot tell it
//! from a real terminal: line editing, ctrl-c and window size all work. Whoever holds the other
//! end, the "master", reads what the program prints and writes what it should receive as typing.
//! The host holds the master.
const std = @import("std");
const c = std.c;
const sys = @import("sys.zig");

pub const Terminal = struct {
    /// boxstep's own id for this terminal. Never given twice.
    id: u64,
    master: c_int,
    pid: c.pid_t,

    pub fn resize(self: *const Terminal, rows: u16, cols: u16) void {
        // The kernel keeps the size on the PTY and sends SIGWINCH to the program in front when it
        // changes, which is how a program knows to redraw.
        sys.setSize(self.master, rows, cols);
    }

    /// Waits for the program to finish and closes the master. Returns the exit code, or null when
    /// a signal ended it.
    pub fn reap(self: *Terminal) ?u8 {
        var status: c_int = 0;
        _ = c.close(self.master);
        while (c.waitpid(self.pid, &status, 0) < 0 and c.errno(-1) == .INTR) {}
        const bits: u32 = @bitCast(status);
        return if (bits & 0x7f == 0) @truncate(bits >> 8) else null;
    }
};

pub const SpawnError = error{ NoPty, ForkFailed };

/// What to run in a new terminal.
pub const Start = struct {
    /// The program and its arguments, ending in null, as exec wants them. A name with no slash
    /// is looked for on PATH.
    argv: [*:null]const ?[*:0]const u8,
    /// The folder to start it in, or null for the host's own.
    folder: ?[*:0]const u8 = null,
    /// Variables to add to its environment: a name and a value each.
    env: []const [2][*:0]const u8 = &.{},
};

/// Starts a program on a new PTY of the given size.
///
/// The steps, in the order the kernel needs them:
///   1. open a master, and unlock its slave
///   2. fork
///   3. in the child: start a new session, so the child has no terminal at all
///   4. open the slave, and make it the session's controlling terminal. From here ctrl-c on the
///      master reaches the child, and the child's death hangs up the master
///   5. point standard input, output and error at the slave, and run the program
pub fn spawn(start: Start, id: u64, rows: u16, cols: u16) SpawnError!Terminal {
    const flags: c.O = .{ .ACCMODE = .RDWR, .NOCTTY = true };
    const master = sys.posix_openpt(@bitCast(flags));
    if (master < 0) return error.NoPty;
    errdefer _ = c.close(master);
    if (sys.grantpt(master) != 0 or sys.unlockpt(master) != 0) return error.NoPty;
    const slave_name = sys.ptsname(master) orelse return error.NoPty;
    sys.setSize(master, rows, cols);
    sys.closeOnExec(master);

    const id_text = sys.Path.from("{d}", .{id}) catch unreachable;

    const pid = c.fork();
    if (pid < 0) return error.ForkFailed;
    if (pid == 0) {
        // The child. Nothing here returns: it becomes the program or exits.
        _ = c.setsid();
        const slave = c.open(slave_name, c.O{ .ACCMODE = .RDWR }, @as(c.mode_t, 0));
        if (slave < 0) c._exit(127);
        _ = sys.ioctl(slave, sys.request.set_controlling, @as(c_int, 0));
        // The size again, from this end: macOS can refuse it on a master whose slave has not
        // been opened yet, and a program that starts with no size draws nothing sensible.
        sys.setSize(slave, rows, cols);
        _ = c.dup2(slave, 0);
        _ = c.dup2(slave, 1);
        _ = c.dup2(slave, 2);
        if (slave > 2) _ = c.close(slave);
        // How a program, and a hook it runs, learns which terminal it is in.
        _ = sys.setenv("BOXSTEP_TERMINAL", id_text.z(), 1);
        for (start.env) |pair| _ = sys.setenv(pair[0], pair[1], 1);
        // A folder that is gone is not a reason to refuse: the program starts where the host is.
        if (start.folder) |folder| _ = c.chdir(folder);
        _ = sys.execvp(start.argv[0].?, start.argv);
        c._exit(127);
    }
    return .{ .id = id, .master = master, .pid = pid };
}

/// The next terminal id, from the counter kept in `dir`. The counter is on disk so that an id is
/// never given twice, even after the host has stopped and started again.
pub fn nextId(dir: []const u8) u64 {
    const path = sys.Path.from("{s}/terminal_seq", .{dir}) catch return 1;
    const tmp = sys.Path.from("{s}/terminal_seq.tmp", .{dir}) catch return 1;
    var last: u64 = 0;
    const in = c.open(path.z(), c.O{ .ACCMODE = .RDONLY }, @as(c.mode_t, 0));
    if (in >= 0) {
        var buf: [32]u8 = undefined;
        if (sys.readSome(in, &buf)) |text| {
            last = std.fmt.parseInt(u64, std.mem.trim(u8, text, " \n"), 10) catch 0;
        }
        _ = c.close(in);
    }
    const id = last + 1;
    // Written beside the file and renamed over it, so a crash leaves the old number or the new
    // one and never half of either.
    const out = c.open(tmp.z(), c.O{ .ACCMODE = .WRONLY, .CREAT = true, .TRUNC = true }, @as(c.mode_t, 0o600));
    if (out >= 0) {
        var buf: [32]u8 = undefined;
        const text = std.fmt.bufPrint(&buf, "{d}\n", .{id}) catch unreachable;
        const ok = if (sys.writeAll(out, text)) |_| true else |_| false;
        _ = c.close(out);
        if (ok) _ = c.rename(tmp.z(), path.z());
    }
    return id;
}
