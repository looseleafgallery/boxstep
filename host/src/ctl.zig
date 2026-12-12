//! `boxstep-host ctl`: asks the host something, or tells it something, and prints its answer.
//!
//! This is how anything that is not a client talks to the host: boxstep's Python command line,
//! a hook, or you at a prompt. It makes one call (see `Host.call` in loop.zig for the list) and
//! prints the JSON that comes back.
const std = @import("std");
const c = std.c;
const sys = @import("sys.zig");
const proto = @import("proto.zig");
const loop = @import("loop.zig");
const client = @import("client.zig");

pub const CtlError = error{ TooLong, NoHome };

/// Makes the call that `words` spell. Returns the exit code: 0 with the answer on stdout, 1
/// with the reason on stderr when the host refused or there is no host.
pub fn run(words: []const []const u8) CtlError!u8 {
    const path = try sys.socketPath();
    const state = try sys.stateDir();
    // Only making a workspace is worth starting a host for. Every other call is about what a
    // running host holds, and with no host the answer is that there is none.
    const makes = words.len > 0 and std.mem.eql(u8, words[0], "workspace");
    const sock = (if (makes) client.connectOrStart(&path, state.slice()) else loop.connect(&path)) orelse {
        sys.writeAll(2, "boxstep-host: no host is running\n") catch {};
        return 1;
    };
    defer _ = c.close(sock);

    var payload: [proto.max_payload]u8 = undefined;
    var len: usize = 0;
    // `upgrade` means "become the program that is asking". The host is told where that is.
    var self_buf: [sys.max_path]u8 = undefined;
    var all: [65][]const u8 = undefined;
    var list = words;
    if (words.len == 1 and std.mem.eql(u8, words[0], "upgrade")) {
        all[0] = words[0];
        all[1] = sys.selfExe(&self_buf) orelse return fail("boxstep-host: could not find its own program's path\n");
        list = all[0..2];
    }
    var folder: [sys.max_path]u8 = undefined;
    for (list, 0..) |given, i| {
        var word = given;
        // A workspace's folder may be given as you would type it. The host wants the full path,
        // since its own folder is not yours.
        if (makes and i == 2) {
            const z = sys.Path.from("{s}", .{given}) catch return error.TooLong;
            if (sys.realpath(z.z(), &folder) != null) word = std.mem.sliceTo(&folder, 0);
        }
        if (len + word.len + 1 > payload.len) return error.TooLong;
        if (i > 0) {
            payload[len] = 0;
            len += 1;
        }
        @memcpy(payload[len..][0..word.len], word);
        len += word.len;
    }
    const gone = "boxstep-host: the host went away\n";
    sys.writeAll(sock, &proto.header(.call, len)) catch return fail(gone);
    sys.writeAll(sock, payload[0..len]) catch return fail(gone);

    var decoder: proto.Decoder = .{};
    var buf: [16 * 1024]u8 = undefined;
    while (true) {
        const got = sys.readSome(sock, &buf);
        if (got == null or got.?.len == 0) return fail(gone);
        var rest = got.?;
        while (rest.len > 0) {
            rest = rest[decoder.feed(rest)..];
            while (decoder.next() catch return fail(gone)) |msg| {
                switch (msg.kind) {
                    .answer => {
                        sys.writeAll(1, msg.payload) catch {};
                        sys.writeAll(1, "\n") catch {};
                        return 0;
                    },
                    .refused => {
                        sys.writeAll(2, "boxstep-host: ") catch {};
                        sys.writeAll(2, msg.payload) catch {};
                        sys.writeAll(2, "\n") catch {};
                        return 1;
                    },
                    else => {},
                }
            }
        }
    }
}

fn fail(why: []const u8) u8 {
    sys.writeAll(2, why) catch {};
    return 1;
}
