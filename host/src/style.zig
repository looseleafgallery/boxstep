//! The operator's style file, read: `name = #rrggbb` to a line, the names being the fields of
//! `look.Palette`. `style.example` is the palette there is without one, written as the file.
//!
//! INVARIANT: BOX-20 AC6. It gives a palette and nothing else: no word, mark, weight or place.
const std = @import("std");
const Palette = @import("look.zig").Palette;

/// A line that could not be read. The rest of the file counts all the same.
pub const Skipped = struct { line: usize, why: []const u8 };

const not_a_line = "not name = #rrggbb";
const no_such_name = "no such name";
const not_a_color = "not a color as #rrggbb";

pub fn read(alloc: std.mem.Allocator, text: []const u8, skipped: *std.ArrayList(Skipped)) error{OutOfMemory}!Palette {
    var out: Palette = .{};
    var lines = std.mem.splitScalar(u8, text, '\n');
    var n: usize = 0;
    while (lines.next()) |line| {
        n += 1;
        if (take(&out, line)) |why| try skipped.append(alloc, .{ .line = n, .why = why });
    }
    return out;
}

/// Puts one line's color in the palette, or says why it can't.
fn take(out: *Palette, line: []const u8) ?[]const u8 {
    const said = std.mem.trim(u8, line, blank);
    if (said.len == 0 or said[0] == '#') return null;
    const equals = std.mem.indexOfScalar(u8, said, '=') orelse return not_a_line;
    const name = std.mem.trim(u8, said[0..equals], blank);
    inline for (comptime std.meta.fieldNames(Palette)) |field| {
        if (std.mem.eql(u8, name, field)) {
            @field(out, field) = colorOf(std.mem.trim(u8, said[equals + 1 ..], blank)) orelse return not_a_color;
            return null;
        }
    }
    return no_such_name;
}

const blank = " \t\r";

/// The color a line gives, with nothing after it but a comment.
fn colorOf(text: []const u8) ?[3]u8 {
    if (text.len < 7 or text[0] != '#') return null;
    const after = std.mem.trim(u8, text[7..], blank);
    if (after.len > 0 and after[0] != '#') return null;
    var rgb: [3]u8 = undefined;
    _ = std.fmt.hexToBytes(&rgb, text[1..7]) catch return null;
    return rgb;
}

// ---- tests

const t = std.testing;

fn expectRead(text: []const u8, want: Palette, skipped: []const Skipped) !void {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    var got: std.ArrayList(Skipped) = .empty;
    try t.expectEqual(want, try read(arena.allocator(), text, &got));
    try t.expectEqualDeep(skipped, got.items);
}

const green: [3]u8 = .{ 0x87, 0xd7, 0x87 };

test "AC4: a file of one line changes one color, and an empty one none" {
    try expectRead("ready = #87d787", .{ .ready = green }, &.{});
    try expectRead("", .{}, &.{});
}

test "AC1: comments, blank lines and room round a word are let be" {
    try expectRead("# ready = #000000\n\n  \t\n  # more\nready=#87D787# green\r\n\tkeys\t=\t#87d787   # and = here\n", .{ .ready = green, .keys = green }, &.{});
}

test "AC8, AC9: a line that can't be read is skipped and named, and every other one applies" {
    try expectRead(
        \\redy = #87d787
        \\ready = green
        \\moving = #87d78
        \\quiet = #87d7879
        \\pinned = #87d7zz
        \\frame = #87d787 bold
        \\rule =
        \\just words
        \\Title = #87d787
        \\keys = #87d787
    , .{ .keys = green }, &.{
        .{ .line = 1, .why = no_such_name },
        .{ .line = 2, .why = not_a_color },
        .{ .line = 3, .why = not_a_color },
        .{ .line = 4, .why = not_a_color },
        .{ .line = 5, .why = not_a_color },
        .{ .line = 6, .why = not_a_color },
        .{ .line = 7, .why = not_a_color },
        .{ .line = 8, .why = not_a_line },
        .{ .line = 9, .why = no_such_name },
    });
}

test "AC2, AC3: the example names all fifteen colors, and is what there is with no file" {
    const example = @embedFile("style.example");
    try expectRead(example, .{}, &.{});
    const names = comptime std.meta.fieldNames(Palette);
    try t.expectEqual(15, names.len);
    for (names) |name| {
        var lines = std.mem.splitScalar(u8, example, '\n');
        const named = while (lines.next()) |line| {
            if (std.mem.startsWith(u8, line, name) and std.mem.startsWith(u8, line[name.len..], " ")) break true;
        } else false;
        try t.expect(named);
    }
}
