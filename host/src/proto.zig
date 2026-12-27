//! The messages that cross the socket between a client and the host.
//!
//! Every message is a five-byte header and then a payload:
//!
//!     byte 0      what kind of message this is
//!     bytes 1-4   the payload's length, least significant byte first
//!
//! A socket is a stream: one read can return half a message, or three and a half. So nothing here
//! assumes a read lines up with a message. `Decoder` collects bytes as they arrive and hands back
//! whole messages.
const std = @import("std");

pub const Kind = enum(u8) {
    /// client to host: bytes the person typed or pasted
    input = 'i',
    /// client to host: the window's size, as two u16s (rows, then columns), least significant
    /// byte first. A client says it at once, so the host knows how big to make things.
    resize = 'r',
    /// client to host: which colors the window can show, as one byte: a `look.Colors`. Said before
    /// the size, so the first thing drawn is in them.
    colors = 'k',
    /// host to client: bytes for the real terminal to draw
    output = 'o',
    /// host to client: the last message. The payload says why, in words to show the person.
    bye = 'x',
    /// anything to host: a question or an order from a program that is not a client, such as
    /// boxstep's own command line. The payload is words with a zero byte between them:
    /// `list`, or `open` and a workspace's name. See `Host.call` in loop.zig.
    call = 'c',
    /// host to the caller: the answer to a call, as JSON
    answer = 'a',
    /// host to the caller: the call was refused. The payload says why.
    refused = 'e',
    _,
};

pub const header_len = 5;
pub const max_payload = 64 * 1024;

/// The program's version, as `boxstep-host version` prints it.
pub const version = "0.14.0";

pub const Message = struct { kind: Kind, payload: []const u8 };

pub fn header(kind: Kind, len: usize) [header_len]u8 {
    std.debug.assert(len <= max_payload);
    var out: [header_len]u8 = undefined;
    out[0] = @backingInt(kind);
    std.mem.writeInt(u32, out[1..5], @intCast(len), .little);
    return out;
}

pub fn resizePayload(rows: u16, cols: u16) [4]u8 {
    var out: [4]u8 = undefined;
    std.mem.writeInt(u16, out[0..2], rows, .little);
    std.mem.writeInt(u16, out[2..4], cols, .little);
    return out;
}

pub const Size = struct { rows: u16, cols: u16 };

pub fn parseResize(payload: []const u8) ?Size {
    if (payload.len != 4) return null;
    return .{
        .rows = std.mem.readInt(u16, payload[0..2], .little),
        .cols = std.mem.readInt(u16, payload[2..4], .little),
    };
}

/// Turns a stream of bytes back into messages.
///
///     const taken = decoder.feed(bytes);   // may take fewer than given: call again after next()
///     while (try decoder.next()) |msg| { ... }
///
/// A message returned by `next` points into the decoder's buffer and is good until the next call
/// to `feed`.
pub const Decoder = struct {
    buf: [header_len + max_payload]u8 = undefined,
    start: usize = 0,
    end: usize = 0,

    pub fn feed(self: *Decoder, bytes: []const u8) usize {
        if (self.start > 0) {
            // slide what is left to the front, so there is room behind it
            std.mem.copyForwards(u8, self.buf[0 .. self.end - self.start], self.buf[self.start..self.end]);
            self.end -= self.start;
            self.start = 0;
        }
        const n = @min(bytes.len, self.buf.len - self.end);
        @memcpy(self.buf[self.end..][0..n], bytes[0..n]);
        self.end += n;
        return n;
    }

    pub fn next(self: *Decoder) error{TooLong}!?Message {
        const have = self.buf[self.start..self.end];
        if (have.len < header_len) return null;
        const len = std.mem.readInt(u32, have[1..5], .little);
        if (len > max_payload) return error.TooLong;
        if (have.len < header_len + len) return null;
        self.start += header_len + len;
        return .{ .kind = @fromBackingInt(have[0]), .payload = have[header_len..][0..len] };
    }
};

test "a message split across reads comes out whole" {
    var d: Decoder = .{};
    const h = header(.input, 5);
    try std.testing.expectEqual(3, d.feed(h[0..3]));
    try std.testing.expectEqual(null, try d.next());
    _ = d.feed(h[3..]);
    _ = d.feed("hel");
    try std.testing.expectEqual(null, try d.next());
    _ = d.feed("lo");
    const msg = (try d.next()).?;
    try std.testing.expectEqual(Kind.input, msg.kind);
    try std.testing.expectEqualStrings("hello", msg.payload);
    try std.testing.expectEqual(null, try d.next());
}

test "two messages in one read come out one at a time" {
    var d: Decoder = .{};
    var bytes: [header_len * 2 + 3]u8 = undefined;
    @memcpy(bytes[0..5], &header(.output, 2));
    @memcpy(bytes[5..7], "ab");
    @memcpy(bytes[7..12], &header(.bye, 1));
    bytes[12] = 'c';
    try std.testing.expectEqual(bytes.len, d.feed(&bytes));
    try std.testing.expectEqualStrings("ab", (try d.next()).?.payload);
    const second = (try d.next()).?;
    try std.testing.expectEqual(Kind.bye, second.kind);
    try std.testing.expectEqualStrings("c", second.payload);
}

test "a length past the limit is an error, not an allocation" {
    var d: Decoder = .{};
    _ = d.feed(&[_]u8{ 'i', 0xff, 0xff, 0xff, 0x7f });
    try std.testing.expectError(error.TooLong, d.next());
}

test "an empty payload is a message" {
    var d: Decoder = .{};
    _ = d.feed(&header(.bye, 0));
    try std.testing.expectEqual(0, (try d.next()).?.payload.len);
}

test "a full buffer takes more after its messages are read" {
    var d: Decoder = .{};
    var big: [max_payload]u8 = @splat('x');
    _ = d.feed(&header(.input, big.len));
    try std.testing.expectEqual(big.len, d.feed(&big));
    try std.testing.expectEqual(0, d.feed("more"));
    try std.testing.expectEqual(big.len, (try d.next()).?.payload.len);
    try std.testing.expectEqual(4, d.feed("more"));
}

test "a window's size survives the trip" {
    const size = parseResize(&resizePayload(50, 200)).?;
    try std.testing.expectEqual(50, size.rows);
    try std.testing.expectEqual(200, size.cols);
    try std.testing.expectEqual(null, parseResize("abc"));
}
