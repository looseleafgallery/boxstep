//! What one host writes down for the host that takes over from it.
//!
//! A host is replaced without closing its terminals by running the new program in the old
//! one's process (`exec`). The process keeps its open files across that: the PTYs, the socket,
//! the client's connection. It keeps nothing else: every byte of memory is the new program's.
//! So the old host writes what it knows to a file first, and the new one reads it.
//!
//! The file is a list of fields, each `<length>:<bytes>` and a newline. A number is a field
//! holding its digits. The two hosts are different versions of the program, so nothing here
//! is a struct copied from memory: only text and numbers, and for each screen the bytes that
//! redraw it (carry.zig). The order of the fields is in `handOver` and `takeOver` in loop.zig.
//!
//! The first field names the format. A host must be able to read what the version before it
//! wrote, so the format may grow at its end and must not otherwise change without a new name
//! and code that still reads the old one.
const std = @import("std");
const Out = @import("render.zig").Out;

pub const format = "boxstep-resume-1";

pub fn put(out: *Out, bytes: []const u8) void {
    out.fmt("{d}:", .{bytes.len});
    out.add(bytes);
    out.add("\n");
}

pub fn putNumber(out: *Out, n: i64) void {
    var buf: [24]u8 = undefined;
    put(out, std.fmt.bufPrint(&buf, "{d}", .{n}) catch unreachable);
}

pub const Reader = struct {
    bytes: []const u8,
    at: usize = 0,

    /// The next field, or null when there is none or the file is not what it should be.
    pub fn next(self: *Reader) ?[]const u8 {
        const rest = self.bytes[self.at..];
        const colon = std.mem.indexOfScalar(u8, rest[0..@min(rest.len, 24)], ':') orelse return null;
        const len = std.fmt.parseInt(usize, rest[0..colon], 10) catch return null;
        const from = colon + 1;
        if (len > rest.len or from + len + 1 > rest.len or rest[from + len] != '\n') return null;
        self.at += from + len + 1;
        return rest[from..][0..len];
    }

    pub fn number(self: *Reader, comptime T: type) ?T {
        return std.fmt.parseInt(T, self.next() orelse return null, 10) catch null;
    }
};

test "fields come back as they went in, whatever bytes they hold" {
    var out: Out = .{ .alloc = std.testing.allocator };
    defer out.deinit();
    put(&out, format);
    putNumber(&out, -1);
    put(&out, "");
    put(&out, "a\n7:b\x00\x1b[0m");
    putNumber(&out, 4096);
    var r: Reader = .{ .bytes = out.slice() };
    try std.testing.expectEqualStrings(format, r.next().?);
    try std.testing.expectEqual(-1, r.number(c_int).?);
    try std.testing.expectEqualStrings("", r.next().?);
    try std.testing.expectEqualStrings("a\n7:b\x00\x1b[0m", r.next().?);
    try std.testing.expectEqual(4096, r.number(u16).?);
    try std.testing.expectEqual(null, r.next());
}

test "a file cut short or not in this form gives nothing" {
    var cut: Reader = .{ .bytes = "5:abc" };
    try std.testing.expectEqual(null, cut.next());
    var other: Reader = .{ .bytes = "hello there\n" };
    try std.testing.expectEqual(null, other.next());
    var word: Reader = .{ .bytes = "3:abc\n" };
    try std.testing.expectEqual(null, word.number(u16));
}
