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
    page,
    prefix,
};

pub const InList = enum { pin, restart, find };
pub const OnCard = enum { pin, discuss, drop };

const right = 128;
const up_arrow = 129;
const left = 130;
const down_arrow = 131;
const chars = "abcdefghijklmnopqrstuvwxyz0123456789/?.,;-=";

pub const Map = struct {
    global: std.enums.EnumArray(Key, u8) = .init(.{
        .threads = 'i',
        .agents = '1',
        .agent = 'a',
        .back = 'b',
        .before = 'q',
        .after = 'e',
        .next = 'n',
        .go = right,
        .pin = 'k',
        .shell = 'c',
        .close = 'x',
        .rename = 'r',
        .restart = 's',
        .up = 'v',
        .look = up_arrow,
        .page = '?',
        .prefix = '/',
    }),
    list: std.enums.EnumArray(InList, u8) = .init(.{ .pin = 'k', .restart = 's', .find = '/' }),
    card: std.enums.EnumArray(OnCard, u8) = .init(.{ .pin = 'k', .discuss = 'c', .drop = 'd' }),
};

// One event loop owns the host. Input and rendering always see the same complete map.
pub var active: Map = .{};

fn lookup(comptime E: type, map: std.enums.EnumArray(E, u8), code: u8) ?E {
    if (code == 0) return null;
    for (std.enums.values(E)) |action| {
        const bound = map.get(action);
        // Option+Right is often encoded as Alt+f.
        if (bound == code or (bound == right and code == 'f')) return action;
    }
    return null;
}

pub fn inList(byte: u8) ?InList {
    return lookup(InList, active.list, byte);
}

pub fn onCard(byte: u8) ?OnCard {
    return lookup(OnCard, active.card, byte);
}

pub fn symbol(code: u8) []const u8 {
    if (code == right) return "→";
    if (code == up_arrow) return "↑";
    if (code == down_arrow) return "↓";
    if (code == left) return "←";
    for (chars, 0..) |ch, i| if (ch == code) return chars[i..][0..1];
    return "";
}

/// Constant slices for footer rows that outlive their builder.
pub fn hint(code: u8, comptime label: []const u8) ?[]const u8 {
    if (code == 0) return null;
    inline for (chars) |ch| if (code == ch) return &[_]u8{ch} ++ " " ++ label;
    return switch (code) {
        right => "→ " ++ label,
        left => "← " ++ label,
        up_arrow => "↑ " ++ label,
        down_arrow => "↓ " ++ label,
        else => unreachable,
    };
}

const Context = enum { global, list, card };
const Issue = struct {
    line: usize,
    why: []const u8,
    action: []const u8 = "",
    other: []const u8 = "",
};
pub const Result = union(enum) { map: Map, issue: Issue };

fn assign(comptime E: type, map: *std.enums.EnumArray(E, u8), seen: *std.enums.EnumSet(E), name: []const u8, raw: []const u8, line: usize) ?Issue {
    const action = std.meta.stringToEnum(E, name) orelse return .{ .line = line, .why = "unknown action" };
    if (seen.contains(action)) return .{ .line = line, .why = "duplicate action", .action = @tagName(action) };
    seen.insert(action);
    if (std.mem.eql(u8, raw, "none")) {
        map.set(action, 0);
        return null;
    }
    var value = raw;
    if (E == Key) {
        if (!std.mem.startsWith(u8, raw, "alt+")) return .{ .line = line, .why = "expected alt+key or none" };
        value = raw[4..];
    }
    const code: u8 = if (value.len == 1 and std.mem.indexOfScalar(u8, chars, value[0]) != null)
        value[0]
    else if (E == Key and action != .prefix and std.mem.eql(u8, value, "right"))
        right
    else if (E == Key and action != .prefix and std.mem.eql(u8, value, "up"))
        up_arrow
    else if (E == Key and action != .prefix and std.mem.eql(u8, value, "left"))
        left
    else if (E == Key and action != .prefix and std.mem.eql(u8, value, "down"))
        down_arrow
    else
        return .{ .line = line, .why = "unsupported key", .action = @tagName(action) };
    map.set(action, code);
    return null;
}

fn conflict(comptime E: type, map: std.enums.EnumArray(E, u8), context: []const u8) ?Issue {
    for (std.enums.values(E)) |a| {
        const code = map.get(a);
        if (code == 0) continue;
        const other = lookup(E, map, if (code == right) 'f' else code) orelse unreachable;
        if (other != a) return .{ .line = 0, .why = context, .action = @tagName(a), .other = @tagName(other) };
    }
    return null;
}

/// A small YAML subset: two-level block mappings, simple scalars and comments.
/// Validate the final map so swapping two actions never depends on line order.
pub fn parse(text: []const u8) Result {
    var map: Map = .{};
    var context: ?Context = null;
    var sections: std.enums.EnumSet(Context) = .{};
    var globals: std.enums.EnumSet(Key) = .{};
    var lists: std.enums.EnumSet(InList) = .{};
    var cards: std.enums.EnumSet(OnCard) = .{};
    var lines = std.mem.splitScalar(u8, text, '\n');
    var line: usize = 0;
    while (lines.next()) |raw| {
        line += 1;
        const end = std.mem.indexOfScalar(u8, raw, '#') orelse raw.len;
        if (end < raw.len and end > 0 and raw[end - 1] != ' ') return .{ .issue = .{ .line = line, .why = "space required before comment" } };
        const part = std.mem.trimEnd(u8, raw[0..end], " \r");
        if (part.len == 0) continue;
        const invalid: Result = .{ .issue = .{ .line = line, .why = "expected section or two-space action: key" } };
        if (part[0] != ' ') {
            if (part[part.len - 1] != ':') return invalid;
            const section = std.meta.stringToEnum(Context, part[0 .. part.len - 1]) orelse return .{ .issue = .{ .line = line, .why = "unknown context" } };
            if (sections.contains(section)) return .{ .issue = .{ .line = line, .why = "duplicate context" } };
            sections.insert(section);
            context = section;
            continue;
        }
        if (!std.mem.startsWith(u8, part, "  ")) return invalid;
        const colon = std.mem.indexOf(u8, part, ": ") orelse return invalid;
        const name = part[2..colon];
        var value = std.mem.trim(u8, part[colon + 2 ..], " ");
        if (value.len >= 2 and (value[0] == '"' or value[0] == '\'') and value[0] == value[value.len - 1]) value = value[1 .. value.len - 1];
        const issue = switch (context orelse return invalid) {
            .global => assign(Key, &map.global, &globals, name, value, line),
            .list => assign(InList, &map.list, &lists, name, value, line),
            .card => assign(OnCard, &map.card, &cards, name, value, line),
        };
        if (issue) |why| return .{ .issue = why };
    }
    if (conflict(Key, map.global, "global collision") orelse conflict(InList, map.list, "list collision") orelse conflict(OnCard, map.card, "card collision")) |why| return .{ .issue = why };
    return .{ .map = map };
}

pub const Found = struct { key: Key, len: usize };

fn letter(byte: u8) ?Key {
    if (byte >= 128) return null;
    return lookup(Key, active.global, byte);
}

const Arrow = struct { []const u8, u8 };
const with_alt = [_]Arrow{
    .{ "\x1b[1;3C", right },      .{ "\x1b\x1b[C", right },      .{ "\x1b\x1bOC", right },
    .{ "\x1b[1;3A", up_arrow },   .{ "\x1b\x1b[A", up_arrow },   .{ "\x1b\x1bOA", up_arrow },
    .{ "\x1b[1;3D", left },       .{ "\x1b\x1b[D", left },       .{ "\x1b\x1bOD", left },
    .{ "\x1b[1;3B", down_arrow }, .{ "\x1b\x1b[B", down_arrow }, .{ "\x1b\x1bOB", down_arrow },
};
const alone = [_]Arrow{
    .{ "\x1b[C", right }, .{ "\x1bOC", right }, .{ "\x1b[A", up_arrow },   .{ "\x1bOA", up_arrow },
    .{ "\x1b[D", left },  .{ "\x1bOD", left },  .{ "\x1b[B", down_arrow }, .{ "\x1bOB", down_arrow },
};

fn arrow(bytes: []const u8, known: []const Arrow) ?Found {
    for (known) |one| {
        if (std.mem.startsWith(u8, bytes, one[0])) {
            const key = lookup(Key, active.global, one[1]) orelse return null;
            return .{ .key = key, .len = one[0].len };
        }
    }
    return null;
}

/// A key of boxstep's at the start of `bytes`, and how many bytes it is. With `prefixed`, the
/// prefix was the key before, so the key itself is enough.
pub fn held(bytes: []const u8, prefixed: bool) ?Found {
    if (bytes.len == 0) return null;
    if (prefixed) {
        if (letter(bytes[0])) |key| return if (key == .prefix) null else .{ .key = key, .len = 1 };
        if (arrow(bytes, &alone)) |found| return found;
    }
    if (bytes[0] != 0x1b or bytes.len < 2) return null;
    if (arrow(bytes, &with_alt)) |found| return found;
    // INVARIANT: BOX-18 AC4. There is no second layer: the prefix after the prefix is no key.
    if (letter(bytes[1])) |key| return if (key == .prefix and prefixed) null else .{ .key = key, .len = 2 };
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
        if (std.mem.startsWith(u8, bytes, one[0])) {
            return .{ .key = one[1], .len = one[0].len };
        }
    }
    if (bytes.len == 1 and bytes[0] == 0x1b) return .{ .key = .out, .len = 1 };
    return .{ .key = .other, .len = length(bytes) };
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
    try std.testing.expect(held("\x1bp", false) == null); // alt+p and alt+t pass through by default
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

test "partial overrides, swaps, prefix and unbinding" {
    defer active = .{};
    active = parse("global:\n  agent: alt+s\n  restart: alt+a\n  prefix: alt+m\n  close: none\nlist:\n  find: f\ncard:\n  discuss: f\n").map;
    try std.testing.expectEqual(Key.agent, held("\x1bs", false).?.key);
    try std.testing.expectEqual(Key.restart, held("a", true).?.key);
    try std.testing.expectEqual(Key.prefix, held("\x1bm", false).?.key);
    try std.testing.expect(held("\x1b/", false) == null and held("\x1bx", false) == null);
    try std.testing.expect(inList('f') == .find and onCard('f') == .discuss and onCard('c') == null);
    try std.testing.expectEqualStrings("f find", hint(active.list.get(.find), "find").?);
}

test "reject duplicate keys, aliases, actions, and malformed settings" {
    for ([_][]const u8{ "global:\n  agent: alt+s", "global:\n  agent: alt+f", "list:\n  find: k", "card:\n  drop: d\n  drop: none", "global:\n  agent: ctrl+x", "global:\n  prefix: alt+up", "oops:", "  bind: x", "list:\n  unknown: x" }) |input| {
        try std.testing.expect(parse(input) == .issue);
    }
}

test "example is exactly the built-in map" {
    try std.testing.expectEqualDeep(Map{}, parse(@embedFile("keybindings.example.yaml")).map);
}

test "arrow remap handles prefix, modified CSI and option alias release" {
    defer active = .{};
    active = parse("global:\n  before: alt+left\n  go: none\n  agent: alt+f").map;
    try std.testing.expect(held("\x1b[1;3D", false).?.key == .before);
    try std.testing.expect(held("\x1bOD", true).?.key == .before);
    try std.testing.expect(held("\x1b[1;3C", false) == null);
    try std.testing.expect(held("\x1bf", false).?.key == .agent);
}
