//! boxstep-host: boxstep's own terminal host, and the client that attaches to it.
//!
//!     boxstep-host attach    look through this terminal at the host, starting one if needed
//!     boxstep-host serve     run the host in the foreground, for debugging
//!     boxstep-host ctl WORDS...       ask the host something, or tell it something
//!     boxstep-host screen ROWS COLS   print the screen that the output on stdin leaves
//!     boxstep-host version
//!
//! Where to start reading: `proto.zig` (the messages), `pty.zig` (a program on a pseudo-terminal),
//! `loop.zig` (the host), `client.zig` (the client), then `vt.zig` (reading what a program
//! prints), `screen.zig` (the screen it leaves) and `render.zig` (drawing a screen on a real terminal).
const std = @import("std");
const c = std.c;
pub const proto = @import("proto.zig");
pub const sys = @import("sys.zig");
pub const pty = @import("pty.zig");
pub const vt = @import("vt.zig");
pub const width = @import("width.zig");
pub const screen = @import("screen.zig");
pub const render = @import("render.zig");
pub const loop = @import("loop.zig");
pub const client = @import("client.zig");
pub const ctl = @import("ctl.zig");
pub const carry = @import("carry.zig");
pub const handover = @import("handover.zig");
pub const keys = @import("keys.zig");
pub const status_row = @import("row.zig");
pub const look = @import("look.zig");
pub const style = @import("style.zig");
pub const keys_page = @import("page.zig");
pub const drawn_list = @import("list.zig");
pub const wrap = @import("wrap.zig");
pub const typed_line = @import("line.zig");
pub const asking_box = @import("box.zig");
pub const drawn_card = @import("card.zig");

pub const version = proto.version;

const usage =
    \\usage: boxstep-host attach | serve | ctl WORDS... | screen ROWS COLS | version
    \\
    \\  attach   look through this terminal at the host, starting one if none is running.
    \\           Its keys are pressed with alt (option) held, or after alt+/: ? shows
    \\           them all. Every other key is the program's. Closing the window leaves,
    \\           and everything keeps running.
    \\  serve    run the host in the foreground
    \\  ctl      one call to the host; its answer is printed as JSON:
    \\             ctl list                               the workspaces and their terminals,
    \\                                                    and the terminal of the threads
    \\                                                    list or the agents list
    \\             ctl workspace NAME FOLDER [-- CMD...]  go to that workspace, making it when
    \\                                                    there is none, with a terminal in
    \\                                                    FOLDER running CMD or the shell
    \\             ctl open NAME [-- CMD...]              a new terminal in that workspace
    \\                                                    (`hidden` after the names of either
    \\                                                    opens it without showing it)
    \\             ctl view ID                            bring a terminal into view
    \\             ctl close ID                           hang up on a terminal's program
    \\             ctl read ID [LINES]                    the last lines it showed, 200 unless said
    \\             ctl send ID TEXT                       type TEXT into it
    \\             ctl upgrade                            the running host becomes this
    \\                                                    boxstep-host, keeping its terminals
    \\             ctl agent ID [SESSION]                 note the agent session in a terminal
    \\             ctl status ID SESSION STATUS           note what that agent is doing: working,
    \\                                                    blocked, idle or unknown
    \\  screen   read a program's output on stdin and print the screen it leaves, a row to a
    \\           line, then the cursor's row and column. For seeing what the host makes of
    \\           a sequence: printf 'a\033[5Cb' | boxstep-host screen 2 20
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
        // `serve resume` is how a host being replaced starts the one that replaces it, and
        // `serve check FILE` is that host asking first whether this one can read what it wrote.
        if (args.len == 4 and std.mem.eql(u8, args[2], "check")) return loop.check(args[3]);
        const taking_over = args.len == 3 and std.mem.eql(u8, args[2], "resume");
        return loop.serve(taking_over) catch |err| fail(switch (err) {
            error.AlreadyRunning => "a host is already running on this socket",
            error.SocketFailed => "could not make the host's socket",
            error.NoHome => "neither HOME nor XDG_STATE_HOME is set",
            error.TooLong => "the path to the host's socket is too long",
            error.BadResume => "could not take over from the host before: what it left could not be read",
        });
    }
    if (std.mem.eql(u8, command, "ctl") and args.len > 2) {
        return ctl.run(args[2..]) catch |err| fail(switch (err) {
            error.NoHome => "neither HOME nor XDG_STATE_HOME is set",
            error.TooLong => "the call, or a path in it, is too long",
        });
    }
    if (std.mem.eql(u8, command, "screen") and args.len == 4) {
        const rows = std.fmt.parseInt(u16, args[2], 10) catch 0;
        const cols = std.fmt.parseInt(u16, args[3], 10) catch 0;
        if (rows > 0 and cols > 0) return showScreen(rows, cols) catch fail("out of memory");
    }
    if (std.mem.eql(u8, command, "version")) {
        sys.writeAll(1, version ++ "\n") catch {};
        return 0;
    }
    sys.writeAll(2, usage) catch {};
    return 2;
}

fn showScreen(rows: u16, cols: u16) !u8 {
    var seen = try screen.Screen.init(std.heap.c_allocator, rows, cols);
    defer seen.deinit();
    var parser: vt.Parser = .{};
    var buf: [16 * 1024]u8 = undefined;
    while (sys.readSome(0, &buf)) |got| {
        if (got.len == 0) break;
        parser.feed(&seen, got);
    }
    const line = try std.heap.c_allocator.alloc(u8, @as(usize, cols) * 4 + 1);
    defer std.heap.c_allocator.free(line);
    for (0..rows) |row| {
        const shown = seen.text(@intCast(row), line);
        sys.writeAll(1, shown) catch return 1;
        sys.writeAll(1, "\n") catch return 1;
    }
    var at: [32]u8 = undefined;
    sys.writeAll(1, std.fmt.bufPrint(&at, "cursor {d} {d}\n", .{ seen.cursor.row + 1, seen.cursor.col + 1 }) catch unreachable) catch return 1;
    return 0;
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
    _ = vt;
    _ = width;
    _ = screen;
    _ = carry;
    _ = handover;
    _ = render;
    _ = loop;
    _ = client;
    _ = ctl;
    _ = keys;
    _ = status_row;
    _ = look;
    _ = style;
    _ = keys_page;
    _ = drawn_list;
    _ = wrap;
    _ = typed_line;
    _ = asking_box;
    _ = drawn_card;
}
