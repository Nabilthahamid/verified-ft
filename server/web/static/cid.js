"use strict";
// Check an IPFS address against the bytes behind it, in the browser. An address (CID) is made from the SHA-256 of
// its block. A large file is a tree of blocks: each block lists the addresses of its parts, and each part is checked too.
const CID = (() => {
  const B32 = "abcdefghijklmnopqrstuvwxyz234567";

  function decode32(text) {
    const out = [];
    let bits = 0, value = 0;
    for (const c of text) {
      const i = B32.indexOf(c);
      if (i < 0) throw new Error("not a base32 address");
      value = ((value << 5) | i) & 0xffffff;
      bits += 5;
      if (bits >= 8) { bits -= 8; out.push((value >> bits) & 255); }
    }
    return Uint8Array.from(out);
  }

  function encode32(bytes) {
    let out = "", bits = 0, value = 0;
    for (const b of bytes) {
      value = ((value << 8) | b) & 0xffffff;
      bits += 8;
      while (bits >= 5) { bits -= 5; out += B32[(value >> bits) & 31]; }
    }
    return bits ? out + B32[(value << (5 - bits)) & 31] : out;
  }

  const hex = (bytes) => Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  const sha256 = async (bytes) => hex(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)));

  // "bafk..." = version 1, codec raw (0x55) or tree (0x70), SHA-256 (0x12) of 32 bytes (0x20)
  function parse(cid) {
    if (cid.startsWith("mem")) return { tree: false, digest: cid.slice(3) };        // the in-memory demo storage
    const b = decode32(cid.slice(1));
    if (cid[0] !== "b" || b.length !== 36 || b[0] !== 1 || ![0x55, 0x70].includes(b[1]) || b[2] !== 0x12 || b[3] !== 0x20)
      throw new Error("unknown kind of address");
    return { tree: b[1] === 0x70, digest: hex(b.slice(4)) };
  }

  function fields(bytes) {                         // the few protobuf pieces a tree block is made of
    const out = [];
    let i = 0;
    const number = () => {
      let n = 0, shift = 1;
      for (;;) { const b = bytes[i++]; n += (b & 127) * shift; shift *= 128; if (!(b & 128)) return n; }
    };
    while (i < bytes.length) {
      const tag = number(), wire = tag & 7;
      if (wire === 2) { const length = number(); out.push([tag >> 3, bytes.slice(i, i + length)]); i += length; }
      else if (wire === 0) number();
      else throw new Error("unreadable tree block");
    }
    return out;
  }

  const links = (block) => fields(block).filter(([n]) => n === 2)
    .map(([, link]) => "b" + encode32(fields(link).find(([n]) => n === 1)[1]));

  /** getBlock(cid) -> Uint8Array. Returns {blocks, bytes, sha256 of the first block}; throws if anything differs. */
  async function verify(cid, getBlock) {
    let blocks = 0, bytes = 0, first = "";
    const queue = [cid];
    while (queue.length) {
      const next = queue.shift(), want = parse(next), block = await getBlock(next);
      const got = await sha256(block);
      if (got !== want.digest) throw new Error(`the content of ${next} does not match its address`);
      if (!blocks) first = got;
      blocks += 1;
      bytes += block.length;
      if (want.tree) queue.push(...links(block));
    }
    return { blocks, bytes, sha256: first };
  }

  return { verify, parse, links, sha256 };
})();
if (typeof module !== "undefined") module.exports = CID;
