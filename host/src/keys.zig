//! Every key boxstep takes, in one place.
//!
//! In a terminal every bare key is the program's. boxstep's keys are pressed with alt held,
//! or after one prefix, alt+/. A terminal emulator sends alt with a key as escape and then the
//! key, so a key is boxstep's only when both arrive in one read: an escape by itself is the
//! program's escape. Inside a screen boxstep draws, the bare keys are boxstep's: see `bare`.
const std = @import("std");

pub const Key = enum {
    /// The threads list; again leaves.
    threads,
    /// The agents list; again leaves.
    agents,
    /// A new agent.
    agent,
    /// Back: the terminal before.
    back,
    /// The terminal before, in this workspace.
    before,
    /// The next terminal in this workspace.
    after,
    /// The next thing ready, on the status row.
    next,
    /// Go to the thing the status row shows.
    go,
    /// Pin or unpin what is in view.
    pin,
    /// A new shell in this workspace.
    shell,
    /// Close the terminal in view.
    close,
    /// Rename the shell in view.
    rename,
    /// A new session for the agent in view, or for the one whose row the cursor is on.
    restart,
    /// Up from a terminal, to its agent's view.
    up,
    /// Look back through what scrolled away.
    look,
    /// The keys page.
    page,
    /// alt+/: the next key acts as if alt were held.
    prefix,
};

/// The keys page's two columns, in the footer's words. Its own key is not there: he is on it.
pub const named = [_][2][]const u8{
    .{ "i threads", "k pin" },
    .{ "1 agents", "c shell" },
    .{ "n next", "a agent" },
    .{ "b back", "s restart" },
    .{ "q e terminals", "x close" },
    .{ "v up", "r rename" },
    .{ "\u{2192} go to", "\u{2191} look back" },
};
pub const how = "hold alt (option), or press alt+/ first";

pub const Found = struct { key: Key, len: usize };

// INVARIANT: BOX-18 AC6. `p` and `t` are never here: alt+p and alt+t are Claude Code's.
fn letter(byte: u8) ?Key {
    return switch (byte) {
        'i' => .threads,
        '1' => .agents,
        'a' => .agent,
        // Some emulators send option+left as alt+b: there it is back too.
        'b' => .back,
        'q' => .before,
        'e' => .after,
        'n' => .next,
        'k' => .pin,
        'c' => .shell,
        'x' => .close,
        'r' => .rename,
        's' => .restart,
        'v' => .up,
        '?' => .page,
        // INVARIANT: alt+f is only ever alt+right: some emulators send option+right as it.
        'f' => .go,
        else => null,
    };
}

const Arrow = struct { []const u8, Key };
/// Right and up with alt held, as the emulators send them. Alt+left and alt+down are not keys
/// of boxstep's.
const with_alt = [_]Arrow{
    .{ "\x1b[1;3C", .go },   .{ "\x1b\x1b[C", .go },   .{ "\x1b\x1bOC", .go },
    .{ "\x1b[1;3A", .look }, .{ "\x1b\x1b[A", .look }, .{ "\x1b\x1bOA", .look },
};
const alone = [_]Arrow{ .{ "\x1b[C", .go }, .{ "\x1bOC", .go }, .{ "\x1b[A", .look }, .{ "\x1bOA", .look } };

fn arrow(bytes: []const u8, known: []const Arrow) ?Found {
    for (known) |one| {
        if (std.mem.startsWith(u8, bytes, one[0])) return .{ .key = one[1], .len = one[0].len };
    }
    return null;
}

/// A key of boxstep's at the start of `bytes`, and how many bytes it is. With `prefixed`, the
/// prefix was the key before, so the key itself is enough.
pub fn held(bytes: []const u8, prefixed: bool) ?Found {
    if (bytes.len == 0) return null;
    if (prefixed) {
        if (letter(bytes[0])) |key| return .{ .key = key, .len = 1 };
        if (arrow(bytes, &alone)) |found| return found;
    }
    if (bytes[0] != 0x1b or bytes.len < 2) return null;
    if (arrow(bytes, &with_alt)) |found| return found;
    // INVARIANT: BOX-18 AC4. There is no second layer: the prefix after the prefix is no key.
    if (bytes[1] == '/') return if (prefixed) null else .{ .key = .prefix, .len = 2 };
    if (letter(bytes[1])) |key| return .{ .key = key, .len = 2 };
    return null;
}

/// A bare key inside a screen boxstep draws.
/// INVARIANT: BOX-18 AC22. The arrows mean the same in every drawn screen; enter does what
/// right does and escape what left does, so each screen is told `in` and `out`, never which.
pub const Bare = enum { up, down, in, out, page_up, page_down, other };

pub const Typed = struct { key: Bare, len: usize };

pub fn bare(bytes: []const u8) Typed {
    const known = [_]struct { []const u8, Bare }{
        .{ "\x1b[A", .up },       .{ "\x1bOA", .up },         .{ "\x1b[B", .down }, .{ "\x1bOB", .down },
        .{ "\x1b[C", .in },       .{ "\x1bOC", .in },         .{ "\x1b[D", .out },  .{ "\x1bOD", .out },
        .{ "\x1b[5~", .page_up }, .{ "\x1b[6~", .page_down }, .{ "\r", .in },
    };
    for (known) |one| {
        if (std.mem.startsWith(u8, bytes, one[0])) return .{ .key = one[1], .len = one[0].len };
    }
    if (bytes.len == 1 and bytes[0] == 0x1b) return .{ .key = .out, .len = 1 };
    return .{ .key = .other, .len = length(bytes) };
}

/// A list's own letters, while it is not typing on its find line.
/// INVARIANT: BOX-14 AC13, BOX-22 AC4. The keys that pin and restart are the letters that do so with alt held.
pub const InList = enum { pin, restart, find };

pub fn inList(byte: u8) ?InList {
    return switch (byte) {
        'k' => .pin,
        's' => .restart,
        '/' => .find,
        else => null,
    };
}

/// A card's own letters, while no line on it is open.
/// INVARIANT: BOX-15 AC10. The key that pins is the letter that pins with alt held.
pub const OnCard = enum { pin, discuss, drop };

pub fn onCard(byte: u8) ?OnCard {
    return switch (byte) {
        'k' => .pin,
        'c' => .discuss,
        'd' => .drop,
        else => null,
    };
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

test "the map: every letter of the fifteen, and no other" {
    const map = [_]struct { u8, Key }{
        .{ 'i', .threads }, .{ '1', .agents }, .{ 'a', .agent }, .{ 'b', .back },  .{ 'q', .before },
        .{ 'e', .after },   .{ 'n', .next },   .{ 'k', .pin },   .{ 'c', .shell }, .{ 'x', .close },
        .{ 'r', .rename },  .{ 'v', .up },     .{ '?', .page },  .{ 'f', .go },    .{ 's', .restart },
    };
    var byte: u8 = 0x20;
    while (byte < 0x7f) : (byte += 1) {
        if (byte == '/' or byte == '[' or byte == 'O') continue; // the prefix, and how an arrow starts
        const want: ?Key = for (map) |one| {
            if (one[0] == byte) break one[1];
        } else null;
        const got = held(&.{ 0x1b, byte }, false);
        try std.testing.expectEqual(want, if (got) |found| found.key else null);
        const after = held(&.{byte}, true);
        try std.testing.expectEqual(want, if (after) |found| found.key else null);
    }
}

test "alt+right and alt+up, as the emulators send them" {
    try std.testing.expectEqual(Found{ .key = .go, .len = 6 }, held("\x1b[1;3C", false).?);
    try std.testing.expectEqual(Found{ .key = .go, .len = 2 }, held("\x1bf", false).?);
    try std.testing.expectEqual(Found{ .key = .go, .len = 4 }, held("\x1b\x1b[C", false).?);
    try std.testing.expectEqual(Found{ .key = .look, .len = 6 }, held("\x1b[1;3A", false).?);
    try std.testing.expectEqual(Found{ .key = .look, .len = 4 }, held("\x1b\x1b[A", false).?);
    try std.testing.expectEqual(Found{ .key = .look, .len = 4 }, held("\x1b\x1bOA", false).?);
}

test "what is the program's" {
    try std.testing.expect(held("\x1b", false) == null); // escape by itself
    try std.testing.expect(held("n", false) == null); // a bare letter
    try std.testing.expect(held("\x02", false) == null); // ctrl-b
    try std.testing.expect(held("\x1bp", false) == null); // alt+p and alt+t are never taken
    try std.testing.expect(held("\x1bt", false) == null);
    try std.testing.expect(held("\x1b[A", false) == null); // an arrow
    try std.testing.expect(held("\x1b[C", false) == null); // right, with no alt
    try std.testing.expect(held("\x1b[1;3D", false) == null); // alt+left is not a key of boxstep's
    try std.testing.expect(held("\x1b[1;3B", false) == null); // nor alt+down
}

test "after the prefix the key itself is enough" {
    try std.testing.expectEqual(Found{ .key = .next, .len = 1 }, held("n", true).?);
    try std.testing.expectEqual(Found{ .key = .page, .len = 1 }, held("?", true).?);
    try std.testing.expectEqual(Found{ .key = .go, .len = 3 }, held("\x1b[C", true).?);
    try std.testing.expectEqual(Found{ .key = .look, .len = 3 }, held("\x1b[A", true).?);
    try std.testing.expectEqual(Found{ .key = .pin, .len = 2 }, held("\x1bk", true).?); // alt still held
    try std.testing.expect(held("z", true) == null);
    try std.testing.expect(held("\x1b/", true) == null); // no second layer
}

test "a bare key in a drawn screen: enter is right, escape is left" {
    try std.testing.expectEqual(Typed{ .key = .up, .len = 3 }, bare("\x1b[A"));
    try std.testing.expectEqual(Typed{ .key = .down, .len = 3 }, bare("\x1bOBrest"));
    try std.testing.expectEqual(Typed{ .key = .in, .len = 3 }, bare("\x1b[C"));
    try std.testing.expectEqual(Typed{ .key = .in, .len = 1 }, bare("\rq"));
    try std.testing.expectEqual(Typed{ .key = .out, .len = 3 }, bare("\x1b[D"));
    try std.testing.expectEqual(Typed{ .key = .out, .len = 1 }, bare("\x1b"));
    try std.testing.expectEqual(Typed{ .key = .page_up, .len = 4 }, bare("\x1b[5~"));
    try std.testing.expectEqual(Typed{ .key = .page_down, .len = 4 }, bare("\x1b[6~"));
    try std.testing.expectEqual(Typed{ .key = .other, .len = 1 }, bare("q")); // a letter is no key of a screen's by default
    try std.testing.expectEqual(Typed{ .key = .other, .len = 6 }, bare("\x1b[1;3D"));
}

test "a list's letters: those that pin and restart are the map's, and find" {
    try std.testing.expectEqual(InList.pin, inList('k').?);
    try std.testing.expectEqual(Key.pin, held("\x1bk", false).?.key);
    try std.testing.expectEqual(InList.restart, inList('s').?);
    try std.testing.expectEqual(Key.restart, held("\x1bs", false).?.key);
    try std.testing.expectEqual(InList.find, inList('/').?);
    var byte: u8 = 0x20;
    while (byte < 0x7f) : (byte += 1) {
        if (byte != 'k' and byte != 's' and byte != '/') try std.testing.expect(inList(byte) == null);
    }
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
