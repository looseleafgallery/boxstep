//! boxstep-host: boxstep's own terminal host, and the client that attaches to it.
//!
//!     boxstep-host attach    look through this terminal at the host, starting one if needed
//!     boxstep-host serve     run the host in the foreground, for debugging
//!     boxstep-host version
//!
//! Where to start reading: `proto.zig` (the messages), `pty.zig` (a program on a pseudo-terminal),
//! `loop.zig` (the host), `client.zig` (the client).
const std = @import("std");
const c = std.c;
pub const proto = @import("proto.zig");
pub const sys = @import("sys.zig");
pub const pty = @import("pty.zig");
pub const loop = @import("loop.zig");
pub const client = @import("client.zig");

pub const version = "0.1.0";

const usage =
    \\usage: boxstep-host attach | serve | version
    \\
    \\  attach   look through this terminal at the host, starting one if none is running.
    \\           ctrl-] detaches and leaves the shell running.
    \\  serve    run the host in the foreground
    \\
;

pub fn main(init: std.process.Init) u8 {
    const args = init.minimal.args.toSlice(init.arena.allocator()) catch return 2;
    const command: []const u8 = if (args.len > 1) args[1] else "";
    if (std.mem.eql(u8, command, "attach")) {
        return client.attach() catch |err| fail(switch (err) {
            error.NotATerminal => "attach needs a terminal: run it in one",
            error.NoHost => "the host did not start; see host.log in boxstep's state folder",
            error.NoHome => "neither HOME nor XDG_STATE_HOME is set",
            error.TooLong => "the path to the host's socket is too long",
        });
    }
    if (std.mem.eql(u8, command, "serve")) {
        return loop.serve() catch |err| fail(switch (err) {
            error.AlreadyRunning => "a host is already running on this socket",
            error.SocketFailed => "could not make the host's socket",
            error.NoHome => "neither HOME nor XDG_STATE_HOME is set",
            error.TooLong => "the path to the host's socket is too long",
        });
    }
    if (std.mem.eql(u8, command, "version")) {
        sys.writeAll(1, version ++ "\n") catch {};
        return 0;
    }
    sys.writeAll(2, usage) catch {};
    return 2;
}

fn fail(why: []const u8) u8 {
    sys.writeAll(2, "boxstep-host: ") catch {};
    sys.writeAll(2, why) catch {};
    sys.writeAll(2, "\n") catch {};
    return 1;
}

test {
    _ = proto;
    _ = sys;
    _ = pty;
    _ = loop;
    _ = client;
}
