// A WASI host decides which programs may run. Capture the request at the
// execve boundary so this test never needs permission to launch a process.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { WASI } = require("node:wasi");

function launch(name, env, preopens = {}) {
    const wasi = new WASI({
        version: "preview1",
        args: [name, "forwarded", ""],
        env,
        preopens,
        returnOnExit: true,
    });
    const module = new WebAssembly.Module(fs.readFileSync("bazel-bin/" + name));
    const success = Symbol("exec");
    let request;
    const instance = new WebAssembly.Instance(module, {
        wasi_snapshot_preview1: wasi.wasiImport,
        hermetic_launcher: {
            execve(file, args, environ) {
                const bytes = Buffer.from(instance.exports.memory.buffer);
                const string = p => bytes.toString("utf8", p, bytes.indexOf(0, p));
                function vector(p) {
                    const entries = [];
                    for (; bytes.readUInt32LE(p); p += 4)
                        entries.push(string(bytes.readUInt32LE(p)));
                    return entries;
                }
                request = { file: string(file), args: vector(args), env: vector(environ) };
                throw success;
            },
        },
    });
    assert.throws(() => wasi.start(instance), e => e === success);
    return request;
}

assert.deepEqual(launch("echo_source", { KEEP: "yes" }), {
    file: "/bin/echo",
    args: ["/bin/echo", "hello", "héllo", "forwarded", ""],
    env: ["KEEP=yes"],
});

for (const [operation, search] of [["prepend", "./embedded:/bin"], ["append", "/bin:./embedded"]]) {
    const request = launch(operation + "_source", { PATH: "/bin" });
    assert.equal(request.file, search.split(":")[0] + "/test-executable");
    assert.deepEqual(request.env, ["PATH=" + search]);
}

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "launcher-"));
try {
    const preopens = { "/test": dir };
    const config = "/test/owner's data.txt";
    fs.writeFileSync(path.join(dir, "manifest"), " _main/owner's\\sdata.txt " + config + "\n");
    const request = launch("spaces_auto",
        { RUNFILES_MANIFEST_FILE: "/test/manifest", PATH: "/bin" }, preopens);
    assert.equal(request.file, "/bin/python");
    assert.deepEqual(request.args.slice(3), [
        "_main/owner's data.txt", "'literal'=" + config + "," + config,
        "'unchanged'", "forwarded", "",
    ]);
    assert.ok(request.env.includes("WHOLE=" + config));
    assert.ok(request.env.includes("PAIR=file=" + config));
    const custom = launch("adopted.exe", { RUNFILES_DIR: "/test" }, preopens);
    assert.equal(custom.file, "/test/_main/config.txt");
    assert.ok(custom.env.includes("JAVA_RUNFILES=/test"));
} finally {
    fs.rmSync(dir, { recursive: true });
}
