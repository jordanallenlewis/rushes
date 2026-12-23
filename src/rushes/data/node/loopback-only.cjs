// Loaded before HyperFrames (NODE_OPTIONS=--require, set by rushes/closed.py): Node may connect to this computer only.
// CommonJS, so that worker threads get it too, whatever kind of code they start with.
// Every connection Node makes (http, https, http2, fetch, WebSocket) goes through net.Socket.connect. The browser and
// ffmpeg are separate programs with their own settings.
const dgram = require("node:dgram");
const dns = require("node:dns");
const { syncBuiltinESMExports } = require("node:module");
const net = require("node:net");

const refuse = (what) =>
  Object.assign(new Error(`Rushes renders without a network: refused ${what}`), { code: "ENETUNREACH" });

const isLocal = (host) => {
  const h = String(host ?? "localhost").toLowerCase().replace(/^\[|\]$/g, "");
  if (h === "" || h === "localhost" || h === "::1") return true;
  return net.isIPv4(h) && h.startsWith("127.");
};

const lastCallback = (args) => args.findLast((a) => typeof a === "function");

const connect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function (...args) {
  // connect(options), connect(path), connect(port, host), or Node's own connect([options, callback])
  const first = Array.isArray(args[0]) ? args[0][0] : args[0];
  const options = first !== null && typeof first === "object" ? first : undefined;
  const isPort = typeof first === "number" || (typeof first === "string" && /^\d+$/.test(first));
  const host = options ? (options.path ? undefined : options.host) : isPort && typeof args[1] === "string" ? args[1] : undefined;
  if (isLocal(host)) return connect.apply(this, args);
  // Fail where a name that cannot be found fails, so that every client handles it as it handles that.
  const lookup = (_name, _options, callback) => process.nextTick(callback, refuse(host));
  const refused = { ...(options ?? { port: first }), host: "refused.invalid", lookup };
  return connect.call(this, refused, lastCallback(Array.isArray(args[0]) ? args[0] : args));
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
