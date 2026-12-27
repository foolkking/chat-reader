"use strict";

// Standalone Next accepts a port and hostname, but no inherited descriptor.
// Adapt its first loopback listen only. All HTTP handling stays with Next.
const { Server } = require("node:http");
const fd = Number(process.env.READER_LISTENER_FD);
delete process.env.READER_LISTENER_FD;
if (!Number.isSafeInteger(fd) || fd < 3) throw new Error("Invalid Web listener");
process.stdin.on("end", () => process.exit(3));
let requested = false;
let onPressure;
process.stdin.on("data", () => {
  requested = true;
  onPressure?.();
});

const listen = Server.prototype.listen;
const prior = Object.getOwnPropertyDescriptor(Server.prototype, "listen");
Server.prototype.listen = function (port, host, ...args) {
  if (port !== 3000 || host !== "127.0.0.1") return listen.apply(this, arguments);
  if (prior) Object.defineProperty(Server.prototype, "listen", prior);
  else delete Server.prototype.listen;

  let timer;
  let draining = false;
  let active = 0;
  const drain = () => {
    if (draining) return;
    draining = true;
    clearTimeout(timer);
    // Stop accepting new work, then let every active response finish.
    this.close(error => process.exit(error ? 3 : 42));
  };
  const idle = () => {
    clearTimeout(timer);
    if (!draining && active === 0) timer = setTimeout(drain, 750);
  };
  let connected = false;
  onPressure = () => {
    if (connected) drain();
  };
  this.prependListener("connection", socket => {
    connected = true;
    active++;
    clearTimeout(timer);
    if (requested) setImmediate(drain);
    socket.once("close", () => {
      active--;
      idle();
    });
  });
  this.once("listening", idle);
  return listen.call(this, { fd }, ...args);
};
