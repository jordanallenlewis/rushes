// Loaded before HyperFrames (NODE_OPTIONS=--require, set by rushes/closed.py): Node may connect to this computer only.
// CommonJS, so that worker threads get it too, whatever kind of code they start with.
// Every connection Node makes (http, https, http2, fetch, WebSocket) goes through net.Socket.connect. The browser and
// ffmpeg are separate programs with their own settings. A Node that this one starts gets this file too, whatever
// environment it is given. On Windows a path can be a connection as well (\\server\share, a pipe of another computer):
// Windows opens it itself and offers the user's sign-in there, so such a path does not exist here, for Node or as an
// argument of a program it starts, unless Rushes itself was given a folder on that share.
// This holds the renderer to what a template may ask of it. It is no sandbox for hostile code inside Node.
const childProcess = require("node:child_process");
const dgram = require("node:dgram");
const dns = require("node:dns");
const fs = require("node:fs");
const { registerHooks, syncBuiltinESMExports } = require("node:module");
const net = require("node:net");
const { fileURLToPath } = require("node:url");
const { promisify } = require("node:util");
const workers = require("node:worker_threads");

const refuse = (what) =>
  Object.assign(new Error(`Rushes renders without a network: refused ${what}`), { code: "ENETUNREACH" });

const isLocal = (host) => {
  const h = String(host ?? "localhost").toLowerCase().replace(/^\[|\]$/g, "");
  if (h === "" || h === "localhost" || h === "::1") return true;
  return net.isIPv4(h) && h.startsWith("127.");
};

const lastCallback = (args) => args.findLast((a) => typeof a === "function");

// ---- paths that are connections (Windows)
const SHARES = "RUSHES_RENDER_SHARES"; // the shares of the first process, for the ones it starts
const share = (path) => /^\\\\(?:\?\\UNC\\)?([^\\?.][^\\]*\\[^\\]+)/i.exec(path)?.[1].toLowerCase();
const backslashes = (path) => path.replaceAll("/", "\\");
if (process.platform === "win32" && process.env[SHARES] === undefined) {
  // What Rushes gave this process: its folder, its command line and its environment (PATH, the home folder, ...).
  const given = [process.cwd(), process.execPath, ...process.argv, ...Object.values(process.env).flatMap((v) => v.split(";"))];
  process.env[SHARES] = [...new Set(given.map((v) => share(backslashes(v))).filter(Boolean))].join("|");
}
const shares = new Set((process.env[SHARES] ?? "").split("|"));

const text = (path) => {
  if (typeof path === "string") return path;
  if (path instanceof Uint8Array) return Buffer.from(path).toString();
  try {
    return path instanceof URL ? fileURLToPath(path) : "";
  } catch {
    return "";
  }
};
const isRemote = (path) => {
  if (process.platform !== "win32") return false;
  const p = backslashes(text(path));
  if (/^\\\?\?\\/.test(p)) return true;
  if (!p.startsWith("\\\\")) return false;
  const on = share(p);
  if (on !== undefined) return !shares.has(on);
  // \\?\ and \\.\ name devices: a drive, a volume and a pipe of this computer are fine, a way back up is not
  return !/^\\\\[?.]\\(?:[a-z]:|pipe\\|volume\{|nul$)/i.test(p) || /\\\.\.(?:\\|$)/.test(p);
};
const missing = (path) =>
  Object.assign(new Error(`ENOENT: Rushes renders without a network: refused ${text(path)}`), { code: "ENOENT", errno: -4058 });

const TWO_PATHS = /^(?:rename|copyFile|cp|link|symlink)(?:Sync)?$/;
const closePaths = (owner, asPromise) => {
  for (const key of Object.getOwnPropertyNames(owner)) {
    if (/^[A-Z_]|^create/.test(key)) continue; // classes and constants; a stream opens its file with fs.open
    const original = owner[key];
    if (typeof original !== "function") continue;
    const closed = function (...args) {
      const path = args.slice(0, TWO_PATHS.test(key) ? 2 : 1).find(isRemote);
      if (path === undefined) return original.apply(this, args);
      if (key === "existsSync") return false;
      const callback = asPromise || key.endsWith("Sync") ? undefined : lastCallback(args);
      if (callback) return void process.nextTick(callback, key === "exists" ? false : missing(path));
      if (asPromise && key !== "watch" && key !== "glob") return Promise.reject(missing(path));
      if (key === "statSync" || key === "lstatSync") if (args[1]?.throwIfNoEntry === false) return undefined;
      throw missing(path);
    };
    const own = Object.getOwnPropertyDescriptors(original);
    if (key === "exists") own[promisify.custom] = { value: (path) => Promise.resolve(fs.existsSync(path)) };
    Object.defineProperties(closed, own);
    if (typeof original.native === "function") {
      const inner = { [key]: original.native };
      closePaths(inner, false);
      closed.native = inner[key];
    }
    owner[key] = closed;
  }
};
if (process.platform === "win32") {
  closePaths(fs, false);
  closePaths(fs.promises, true);
  registerHooks({ // import and require read files without fs
    resolve(name, context, next) {
      if (isRemote(/^file:/i.test(name) && URL.canParse(name) ? new URL(name) : name)) throw missing(name);
      return next(name, context);
    },
  });
}

// ---- programs and threads that Node starts
// Puppeteer normally detaches Chrome on macOS. Keep the whole managed render in the adapter's
// process group or Windows job, including workers that supply an environment of their own.
const job = process.env.RUSHES_RENDER_JOB === "1";
const launch = job ? { detached: false, windowsHide: true } : {};
const GUARD = `--require "${__filename.replaceAll("\\", process.platform === "win32" ? "/" : "\\\\").replaceAll('"', '\\"')}"`;
const guarded = (env) => {
  const out = { ...env };
  const names = Object.keys(out).filter((k) => (process.platform === "win32" ? k.toUpperCase() : k) === "NODE_OPTIONS");
  const options = names.map((k) => out[k] ?? "").join(" ");
  for (const k of names) delete out[k];
  out.NODE_OPTIONS = options.includes(GUARD) ? options : `${GUARD} ${options}`.trim();
  if (process.env[SHARES] !== undefined) out[SHARES] = process.env[SHARES];
  if (job) out.RUSHES_RENDER_JOB = "1";
  return out;
};
// ffmpeg reads "file:" and "subfile,,...,,:" before a path
const remoteArgument = (args) =>
  args.find((a) => typeof a === "string" && isRemote(a.replace(/^(?:subfile,.*?,,?:)?(?:file:)?/is, "")));

const spawn = childProcess.ChildProcess.prototype.spawn;
childProcess.ChildProcess.prototype.spawn = function (options) {
  const path = remoteArgument([options.file, options.cwd, ...(options.args ?? [])]);
  if (path !== undefined) throw missing(path);
  const env = Object.fromEntries((options.envPairs ?? []).map((pair) => {
    const at = pair.indexOf("=", 1); // Windows keeps names such as "=C:"
    return [pair.slice(0, at), pair.slice(at + 1)];
  }));
  const envPairs = Object.entries(guarded(env)).map(([k, v]) => `${k}=${v}`);
  return spawn.call(this, { ...options, ...launch, envPairs });
};
for (const key of ["spawnSync", "execFileSync", "execSync"]) {
  const original = childProcess[key];
  childProcess[key] = function (file, ...rest) {
    const args = Array.isArray(rest[0]) ? rest.shift() : undefined;
    const options = rest.find((o) => o !== null && typeof o === "object") ?? {};
    const path = remoteArgument([file, text(options.cwd), ...(args ?? [])]);
    if (path !== undefined) throw missing(path);
    const closed = { ...options, ...launch, env: guarded(options.env ?? process.env) };
    return key === "execSync" ? original(file, closed) : original(file, args ?? [], closed);
  };
}
const { Worker } = workers;
workers.Worker = class extends Worker {
  constructor(file, options) {
    const env = options?.env;
    super(file, env !== null && typeof env === "object" ? { ...options, env: guarded(env) } : options);
  }
};

// ---- connections
const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function (...args) {
  // connect(options), connect(path), connect(port, host), or Node's own connect([options, callback])
  const first = Array.isArray(args[0]) ? args[0][0] : args[0];
  const options = first !== null && typeof first === "object" ? first : undefined;
  const isPort = typeof first === "number" || (typeof first === "string" && /^\d+$/.test(first));
  const callback = lastCallback(Array.isArray(args[0]) ? args[0] : args);
  const pipe = options ? options.path : isPort ? undefined : first;
  if (pipe && !isRemote(pipe)) return connect.apply(this, args);
  const host = pipe || (options ? options.host : typeof args[1] === "string" ? args[1] : undefined);
  if (!pipe && isLocal(host)) {
    if (!options) return connect.apply(this, args);
    return connect.call(this, { ...options, host, lookup: undefined }, callback); // a lookup of its own could answer anything
  }
  // Fail where a name that cannot be found fails, so that every client handles it as it handles that.
  const lookup = (_name, _options, answer) => process.nextTick(answer, refuse(host));
  const refused = { ...(options ?? { port: isPort ? first : 1 }), path: undefined, host: "refused.invalid", lookup };
  if (pipe) refused.port = 1;
  return connect.call(this, refused, callback);
};
const asks = (key) => key.startsWith("lookup") || key.startsWith("resolve") || key === "reverse";
const closeLookups = (owner, asPromise) => {
  for (const key of Object.getOwnPropertyNames(owner)) {
    const original = owner[key];
    if (!asks(key) || typeof original !== "function") continue;
    owner[key] = function (name, ...rest) {
      if (isLocal(name)) return original.call(this, name, ...rest);
      const error = Object.assign(refuse(name), { code: "ENOTFOUND" });
      if (asPromise) return Promise.reject(error);
      const callback = lastCallback(rest);
      if (!callback) throw error;
      process.nextTick(callback, error);
      return undefined;
    };
  }
};
closeLookups(dns, false);
closeLookups(dns.promises, true);
closeLookups(dns.Resolver.prototype, false);
closeLookups(dns.promises.Resolver.prototype, true);

dgram.Socket.prototype.send = function (...args) {
  const error = refuse("a UDP message");
  const callback = lastCallback(args);
  if (callback) process.nextTick(callback, error);
  else process.nextTick(() => this.emit("error", error));
};
dgram.Socket.prototype.connect = function () {
  throw refuse("a UDP connection");
};

syncBuiltinESMExports();
