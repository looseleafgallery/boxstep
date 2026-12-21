//! Breaking text into lines no wider than a screen, so that every word of it is shown.
const std = @import("std");
const width = @import("width.zig");

/// One line of a text: where in it the line begins and ends.
pub const Range = struct { from: usize, to: usize };

/// The columns a character is drawn in: none for one that is not drawn.
pub fn colsOf(char: u21) usize {
    return if (width.shows(char)) width.of(char) else 0;
}

/// The lines of one paragraph, broken after a space, or inside a word longer than a line. They
/// follow on from each other with nothing left out, so any place in the text is on one of them; the
/// space a line is broken at is its last, and may stand past `most`. Never none.
pub fn paragraph(alloc: std.mem.Allocator, text: []const u8, most: usize) []const Range {
    var out: std.ArrayList(Range) = .empty;
    var from: usize = 0;
    var used: usize = 0;
    var gap: ?usize = null; // just after the last space of this line
    var i: usize = 0;
    while (i < text.len) {
        const n = @min(std.unicode.utf8ByteSequenceLength(text[i]) catch 1, text.len - i);
        const char: u21 = std.unicode.utf8Decode(text[i..][0..n]) catch 0;
        const cols = colsOf(char);
        if (used + cols > most and char != ' ' and i > from) {
            const to = gap orelse i;
            out.append(alloc, .{ .from = from, .to = to }) catch return out.items;
            from = to;
            gap = null;
            used = 0;
            i = to; // what is carried to the next line is measured again
            continue;
        }
        used += cols;
        i += n;
        if (char == ' ') gap = i;
    }
    out.append(alloc, .{ .from = from, .to = text.len }) catch {};
    return out.items;
}

const t = std.testing;

fn broken(arena: *std.heap.ArenaAllocator, text: []const u8, most: usize) ![]const []const u8 {
    const found = paragraph(arena.allocator(), text, most);
    const out = try arena.allocator().alloc([]const u8, found.len);
    for (found, out) |range, *line| line.* = text[range.from..range.to];
    return out;
}

test "a paragraph is broken after a space, and a long word where it must be" {
    var arena = std.heap.ArenaAllocator.init(t.allocator);
    defer arena.deinit();
    try t.expectEqualDeep(@as([]const []const u8, &.{ "one two ", "three" }), try broken(&arena, "one two three", 8));
    try t.expectEqualDeep(@as([]const []const u8, &.{ "one two ", "three" }), try broken(&arena, "one two three", 7)); // the space stands past the edge
    try t.expectEqualDeep(@as([]const []const u8, &.{ "a ", "abcd", "ef g" }), try broken(&arena, "a abcdef g", 4));
    try t.expectEqualDeep(@as([]const []const u8, &.{""}), try broken(&arena, "", 4));
    try t.expectEqualDeep(@as([]const []const u8, &.{ "中", "中" }), try broken(&arena, "中中", 3)); // two columns each
    try t.expectEqualDeep(@as([]const []const u8, &.{ "中", "中" }), try broken(&arena, "中中", 1)); // never stuck
}
