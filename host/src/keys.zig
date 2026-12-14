//! Which of the keys the operator types are boxstep's own.
//!
//! In a terminal every bare key is the program's. boxstep's keys are pressed with alt held,
//! or after one prefix, alt+/. A terminal emulator sends alt with a key as escape and then the
//! key, so a key is boxstep's only when both arrive in one read: an escape by itself is the
//! program's escape.
const std = @import("std");

pub const Key = enum {
    /// The next thing ready, on the status row.
    next,
    /// Go to the thing the status row shows.
    go,
    /// Pin or unpin what is in view.
    pin,
    /// The terminal before, in this workspace.
    before,
    /// The next terminal in this workspace.
    after,
    /// alt+/: the next key acts as if alt were held.
    prefix,
};

pub const Found = struct { key: Key, len: usize };

fn letter(byte: u8) ?Key {
    return switch (byte) {
        'n' => .next,
        'k' => .pin,
        'q' => .before,
        'e' => .after,
        // INVARIANT: alt+f is only ever alt+right: some emulators send option+right as it.
        'f' => .go,
        else => null,
    };
}

/// A key of boxstep's at the start of `bytes`, and how many bytes it is. With `prefixed`, the
/// prefix was the key before, so the key itself is enough.
pub fn held(bytes: []const u8, prefixed: bool) ?Found {
    if (bytes.len == 0) return null;
    if (prefixed) {
        if (letter(bytes[0])) |key| return .{ .key = key, .len = 1 };
        for ([_][]const u8{ "\x1b[C", "\x1bOC" }) |right| {
            if (std.mem.startsWith(u8, bytes, right)) return .{ .key = .go, .len = right.len };
        }
    }
    if (bytes[0] != 0x1b or bytes.len < 2) return null;
    for ([_][]const u8{ "\x1b[1;3C", "\x1b\x1b[C", "\x1b\x1bOC" }) |right| {
        if (std.mem.startsWith(u8, bytes, right)) return .{ .key = .go, .len = right.len };
    }
    if (bytes[1] == '/') return if (prefixed) null else .{ .key = .prefix, .len = 2 };
    if (letter(bytes[1])) |key| return .{ .key = key, .len = 2 };
    return null;
}

/// How many bytes the one key at the start of `bytes` is: a character, or an escape sequence.
pub fn length(bytes: []const u8) usize {
    if (bytes.len == 0) return 0;
    if (bytes[0] != 0x1b) return @min(bytes.len, std.unicode.utf8ByteSequenceLength(bytes[0]) catch 1);
    if (bytes.len == 1) return 1;
    if (bytes[1] == 'O') return @min(bytes.len, 3);
    if (bytes[1] != '[') return 2;
    for (bytes[2..], 2..) |byte, i| {
        if (byte >= 0x40 and byte <= 0x7e) return i + 1;
    }
    return bytes.len;
}

test "a key with alt held is escape and the key, together" {
    try std.testing.expectEqual(Found{ .key = .next, .len = 2 }, held("\x1bn", false).?);
    try std.testing.expectEqual(Found{ .key = .pin, .len = 2 }, held("\x1bkrest", false).?);
    try std.testing.expectEqual(Found{ .key = .before, .len = 2 }, held("\x1bq", false).?);
    try std.testing.expectEqual(Found{ .key = .after, .len = 2 }, held("\x1be", false).?);
    try std.testing.expectEqual(Found{ .key = .prefix, .len = 2 }, held("\x1b/", false).?);
}

test "alt+right, as the emulators send it" {
    try std.testing.expectEqual(Found{ .key = .go, .len = 6 }, held("\x1b[1;3C", false).?);
    try std.testing.expectEqual(Found{ .key = .go, .len = 2 }, held("\x1bf", false).?);
    try std.testing.expectEqual(Found{ .key = .go, .len = 4 }, held("\x1b\x1b[C", false).?);
}

test "what is the program's" {
    try std.testing.expect(held("\x1b", false) == null); // escape by itself
    try std.testing.expect(held("n", false) == null); // a bare letter
    try std.testing.expect(held("\x1bp", false) == null); // alt+p and alt+t are never taken
    try std.testing.expect(held("\x1bt", false) == null);
    try std.testing.expect(held("\x1b[A", false) == null); // an arrow
    try std.testing.expect(held("\x1b[C", false) == null); // right, with no alt
    try std.testing.expect(held("\x1b[1;3D", false) == null); // alt+left is not a key of boxstep's
}

test "after the prefix the key itself is enough" {
    try std.testing.expectEqual(Found{ .key = .next, .len = 1 }, held("n", true).?);
    try std.testing.expectEqual(Found{ .key = .go, .len = 3 }, held("\x1b[C", true).?);
    try std.testing.expectEqual(Found{ .key = .pin, .len = 2 }, held("\x1bk", true).?); // alt still held
    try std.testing.expect(held("z", true) == null);
    try std.testing.expect(held("\x1b/", true) == null); // no second layer
}

test "one key's bytes" {
    try std.testing.expectEqual(@as(usize, 1), length("zq"));
    try std.testing.expectEqual(@as(usize, 2), length("\xc3\xa9q"));
    try std.testing.expectEqual(@as(usize, 3), length("\x1b[Aq"));
    try std.testing.expectEqual(@as(usize, 6), length("\x1b[1;3Dq"));
    try std.testing.expectEqual(@as(usize, 3), length("\x1bOPq"));
    try std.testing.expectEqual(@as(usize, 2), length("\x1bzq"));
    try std.testing.expectEqual(@as(usize, 1), length("\x1b"));
}
