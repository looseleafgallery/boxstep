//! The parser: turns the bytes a program prints into the things it meant.
//!
//! A program draws by mixing text with control codes and escape sequences: `\x1b[2J` clears the
//! screen, `\x1b[31m` turns text red, `\r` goes to the start of the line. The parser knows where
//! each of those begins and ends. It does not know what any of them does: it hands each one to a
//! handler, and the handler (the screen model, in `screen.zig`) acts on it.
//!
//! It is a state machine, after the one Paul Williams worked out for DEC's terminals, which
//! every terminal emulator follows: https://vt100.net/emu/dec_ansi_parser . A sequence can
//! arrive split across reads, so the parser keeps its state between calls to `feed`.
//!
//! The kinds of thing a program can say:
//!
//!   print      a character to put at the cursor
//!   execute    a one-byte control code: newline, carriage return, backspace, tab, bell
//!   esc        ESC and a final byte, perhaps with one byte between: `ESC 7` saves the cursor
//!   csi        ESC [ numbers ; separated ; like this, then a final letter: most of the language
//!   osc        ESC ] text, ended by BEL or ESC \ : the window's title, and other strings
//!
//! The handler is any value with a method for each: `print(u21)`, `execute(u8)`,
//! `escDispatch(u8, u8)`, `csiDispatch(*const Csi)` and `oscDispatch([]const u8)`.
const std = @import("std");

pub const max_params = 16;

/// One CSI sequence, taken apart. `ESC [ ? 25 h` has private `?`, one parameter 25, final `h`.
pub const Csi = struct {
    params: [max_params]u16 = @splat(0),
    /// True where a parameter came after a colon, not a semicolon: a part of the one before it,
    /// as the 3 in `4:3` (a curly underline) is a part of the 4.
    sub: [max_params]bool = @splat(false),
    count: u8 = 0,
    /// `?`, `>`, `<` or `=` straight after the bracket, or 0. It marks a sequence as one of a
    /// separate family: `ESC [ ? 25 h` is not `ESC [ 25 h`.
    private: u8 = 0,
    /// A byte from space to `/` before the final one, or 0.
    intermediate: u8 = 0,
    final: u8 = 0,

    /// The parameter at `index`, or `default` when it was left out or given as 0. Most sequences
    /// read a missing number and a zero the same way: `ESC [ A` and `ESC [ 0 A` both go up one.
    pub fn get(self: *const Csi, index: usize, default: u16) u16 {
        if (index >= self.count or self.params[index] == 0) return default;
        return self.params[index];
    }
};

const State = enum {
    ground,
    escape,
    escape_intermediate,
    csi,
    /// A CSI sequence that broke the rules: wait for its final byte and do nothing.
    csi_ignore,
    osc,
    /// A string this host has no use for (DCS, APC, PM, SOS): wait for its end.
    string,
    /// ESC seen inside a string. A backslash next ends the string.
    string_escape,
};

pub const Parser = struct {
    state: State = .ground,
    csi: Csi = .{},
    /// Whether the last byte of a CSI sequence was a digit, so the next digit joins it.
    in_number: bool = false,
    next_is_sub: bool = false,
    intermediate: u8 = 0,
    osc: [512]u8 = undefined,
    osc_len: usize = 0,
    /// Whether the string being collected is an OSC, to hand over, or one to drop.
    string_is_osc: bool = false,
    /// A character in UTF-8 takes up to four bytes. These hold one that is part way in.
    utf8_left: u3 = 0,
    utf8_value: u21 = 0,

    pub fn feed(self: *Parser, handler: anytype, bytes: []const u8) void {
        for (bytes) |byte| self.step(handler, byte);
    }

    fn step(self: *Parser, handler: anytype, byte: u8) void {
        // A few bytes mean the same wherever they arrive.
        switch (byte) {
            0x18, 0x1a => { // CAN and SUB: give up on the sequence in progress
                self.state = .ground;
                return;
            },
            0x1b => {
                if (self.state == .osc or self.state == .string) {
                    self.state = .string_escape;
                } else {
                    self.utf8_left = 0;
                    self.intermediate = 0;
                    self.state = .escape;
                }
                return;
            },
            else => {},
        }
        switch (self.state) {
            .ground => self.ground(handler, byte),
            .escape => self.escape(handler, byte),
            .escape_intermediate => switch (byte) {
                0x00...0x1f => handler.execute(byte),
                0x20...0x2f => {}, // a second intermediate: no sequence this host knows has one
                0x7f => {},
                else => {
                    handler.escDispatch(self.intermediate, byte);
                    self.state = .ground;
                },
            },
            .csi => self.inCsi(handler, byte),
            .csi_ignore => switch (byte) {
                0x00...0x1f => handler.execute(byte),
                0x40...0x7e => self.state = .ground,
                else => {},
            },
            .osc, .string => {
                if (byte == 0x07) return self.endString(handler); // BEL ends a string too
                if (self.state == .osc and self.osc_len < self.osc.len) {
                    self.osc[self.osc_len] = byte;
                    self.osc_len += 1;
                }
            },
            .string_escape => {
                self.endString(handler);
                if (byte != '\\') {
                    // Not the end of the string after all, but the start of a new sequence.
                    self.intermediate = 0;
                    self.state = .escape;
                    self.step(handler, byte);
                }
            },
        }
    }

    fn endString(self: *Parser, handler: anytype) void {
        if (self.string_is_osc) handler.oscDispatch(self.osc[0..self.osc_len]);
        self.state = .ground;
    }

    fn ground(self: *Parser, handler: anytype, byte: u8) void {
        if (self.utf8_left > 0) {
            if (byte & 0xc0 == 0x80) {
                self.utf8_value = (self.utf8_value << 6) | (byte & 0x3f);
                self.utf8_left -= 1;
                if (self.utf8_left == 0) handler.print(self.utf8_value);
                return;
            }
            // The character was cut short. Show that, then read this byte for itself.
            self.utf8_left = 0;
            handler.print(0xfffd);
        }
        switch (byte) {
            0x00...0x1f => handler.execute(byte),
            0x20...0x7e => handler.print(byte),
            0x7f => {},
            // The first byte of a longer character says how many follow.
            0xc2...0xdf => self.startUtf8(byte & 0x1f, 1),
            0xe0...0xef => self.startUtf8(byte & 0x0f, 2),
            0xf0...0xf4 => self.startUtf8(byte & 0x07, 3),
            else => handler.print(0xfffd),
        }
    }

    fn startUtf8(self: *Parser, value: u8, left: u3) void {
        self.utf8_value = value;
        self.utf8_left = left;
    }

    fn escape(self: *Parser, handler: anytype, byte: u8) void {
        switch (byte) {
            0x00...0x1f => handler.execute(byte),
            0x20...0x2f => {
                self.intermediate = byte;
                self.state = .escape_intermediate;
            },
            '[' => {
                self.csi = .{};
                self.in_number = false;
                self.next_is_sub = false;
                self.state = .csi;
            },
            ']' => self.startString(true),
            'P', 'X', '^', '_' => self.startString(false),
            0x7f => {},
            else => {
                handler.escDispatch(0, byte);
                self.state = .ground;
            },
        }
    }

    fn startString(self: *Parser, is_osc: bool) void {
        self.string_is_osc = is_osc;
        self.osc_len = 0;
        self.state = if (is_osc) .osc else .string;
    }

    fn inCsi(self: *Parser, handler: anytype, byte: u8) void {
        const csi = &self.csi;
        switch (byte) {
            0x00...0x1f => handler.execute(byte), // a control code inside a sequence still acts
            '0'...'9' => {
                if (csi.intermediate != 0) return self.ignoreCsi();
                if (!self.in_number) {
                    if (csi.count == max_params) return self.ignoreCsi();
                    csi.params[csi.count] = 0;
                    csi.sub[csi.count] = self.next_is_sub;
                    csi.count += 1;
                    self.in_number = true;
                }
                const at = &csi.params[csi.count - 1];
                at.* = at.* *| 10 +| (byte - '0'); // saturating: a silly number stays a number
            },
            ';', ':' => {
                if (csi.intermediate != 0) return self.ignoreCsi();
                // Nothing between two separators is a parameter too, left out.
                if (!self.in_number) {
                    if (csi.count == max_params) return self.ignoreCsi();
                    csi.params[csi.count] = 0;
                    csi.sub[csi.count] = self.next_is_sub;
                    csi.count += 1;
                }
                self.in_number = false;
                self.next_is_sub = byte == ':';
            },
            '<', '=', '>', '?' => {
                if (csi.count > 0 or self.in_number or csi.private != 0) return self.ignoreCsi();
                csi.private = byte;
            },
            0x20...0x2f => csi.intermediate = byte,
            0x40...0x7e => {
                csi.final = byte;
                handler.csiDispatch(csi);
                self.state = .ground;
            },
            else => {},
        }
    }

    fn ignoreCsi(self: *Parser) void {
        self.state = .csi_ignore;
    }
};

/// A handler that writes down what it is told, for the tests.
const Recorder = struct {
    text: [256]u8 = undefined,
    len: usize = 0,

    fn note(self: *Recorder, comptime fmt: []const u8, args: anytype) void {
        const made = std.fmt.bufPrint(self.text[self.len..], fmt, args) catch unreachable;
        self.len += made.len;
    }

    pub fn print(self: *Recorder, char: u21) void {
        self.note("p{x} ", .{char});
    }
    pub fn execute(self: *Recorder, byte: u8) void {
        self.note("x{x} ", .{byte});
    }
    pub fn escDispatch(self: *Recorder, intermediate: u8, final: u8) void {
        if (intermediate != 0) self.note("e{c}{c} ", .{ intermediate, final }) else self.note("e{c} ", .{final});
    }
    pub fn csiDispatch(self: *Recorder, csi: *const Csi) void {
        self.note("c", .{});
        if (csi.private != 0) self.note("{c}", .{csi.private});
        for (csi.params[0..csi.count], csi.sub[0..csi.count], 0..) |value, sub, i| {
            if (i > 0) self.note("{c}", .{@as(u8, if (sub) ':' else ';')});
            self.note("{d}", .{value});
        }
        if (csi.intermediate != 0) self.note("{c}", .{csi.intermediate});
        self.note("{c} ", .{csi.final});
    }
    pub fn oscDispatch(self: *Recorder, data: []const u8) void {
        self.note("o<{s}> ", .{data});
    }
};

fn expectParse(input: []const u8, expected: []const u8) !void {
    var parser: Parser = .{};
    var seen: Recorder = .{};
    parser.feed(&seen, input);
    try std.testing.expectEqualStrings(expected, seen.text[0..seen.len]);
    // The same bytes one at a time must read the same: a sequence can be split anywhere.
    var slow: Parser = .{};
    var again: Recorder = .{};
    for (input) |byte| slow.feed(&again, &.{byte});
    try std.testing.expectEqualStrings(expected, again.text[0..again.len]);
}

test "text and control codes" {
    try expectParse("a\r\nb", "p61 xd xa p62 ");
}

test "a character of several bytes is one print" {
    try expectParse("\xc3\xa9\xe4\xb8\xad\xf0\x9f\x98\x80", "pe9 p4e2d p1f600 ");
}

test "a character cut short is shown as the replacement character" {
    try expectParse("\xe4\xb8a", "pfffd p61 ");
    try expectParse("\xff", "pfffd ");
}

test "a csi sequence with parameters" {
    try expectParse("\x1b[1;31m", "c1;31m ");
    try expectParse("\x1b[H", "cH ");
    try expectParse("\x1b[;5H", "c0;5H ");
}

test "a private csi sequence, and one with an intermediate" {
    try expectParse("\x1b[?25l", "c?25l ");
    try expectParse("\x1b[2 q", "c2 q ");
}

test "a colon marks a part of the parameter before" {
    try expectParse("\x1b[4:3m", "c4:3m ");
    try expectParse("\x1b[38:2::1:2:3m", "c38:2:0:1:2:3m ");
}

test "a control code inside a sequence still acts" {
    try expectParse("\x1b[2\rJ", "xd c2J ");
}

test "escape sequences" {
    try expectParse("\x1b7\x1b(0\x1bM", "e7 e(0 eM ");
}

test "an osc string ends at a bell or at escape backslash" {
    try expectParse("\x1b]0;title\x07a", "o<0;title> p61 ");
    try expectParse("\x1b]2;other\x1b\\a", "o<2;other> p61 ");
}

test "strings the host has no use for are dropped whole" {
    try expectParse("\x1bPq#0;2;0;0;0\x1b\\a", "p61 ");
    try expectParse("\x1b_Gf=24;AAAA\x1b\\b", "p62 ");
}

test "cancel gives up on a sequence, and escape starts a new one" {
    try expectParse("\x1b[12\x18m", "p6d ");
    try expectParse("\x1b[12\x1b[3A", "c3A ");
}

test "too many parameters: the sequence is dropped" {
    try expectParse("\x1b[1;2;3;4;5;6;7;8;9;10;11;12;13;14;15;16;17mz", "p7a ");
}
