const std = @import("std");

// One binary, `boxstep-host`: the host that owns the terminals and the client that attaches to it.
// It links libc because everything it does is a conversation with the kernel through libc:
// pseudo-terminals, termios, poll and a local socket.
pub fn build(b: *std.Build) void {
    const target = b.standardTargetOptions(.{});
    const optimize = b.standardOptimizeOption(.{});

    const root = b.createModule(.{
        .root_source_file = b.path("src/main.zig"),
        .target = target,
        .optimize = optimize,
        .link_libc = true,
    });

    const exe = b.addExecutable(.{ .name = "boxstep-host", .root_module = root });
    b.installArtifact(exe);

    const tests = b.addTest(.{ .root_module = root });
    const test_step = b.step("test", "Run the unit tests");
    test_step.dependOn(&b.addRunArtifact(tests).step);
}
