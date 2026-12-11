// node compile.js  ->  build/RunRecord.json {abi, bytecode}
const solc = require("solc"), fs = require("fs");
const input = { language: "Solidity", sources: { "RunRecord.sol": { content: fs.readFileSync("RunRecord.sol", "utf8") } },
  settings: { evmVersion: "paris", optimizer: { enabled: true, runs: 200 }, outputSelection: { "*": { "*": ["abi", "evm.bytecode.object"] } } } };
const out = JSON.parse(solc.compile(JSON.stringify(input)));
const errs = (out.errors || []).filter(e => e.severity === "error");
(out.errors || []).forEach(e => console.log(e.severity + ": " + e.formattedMessage));
if (errs.length) process.exit(1);
const c = out.contracts["RunRecord.sol"].RunRecord;
fs.mkdirSync("build", { recursive: true });
fs.writeFileSync("build/RunRecord.json", JSON.stringify({ abi: c.abi, bytecode: "0x" + c.evm.bytecode.object }, null, 1));
console.log("compiled, bytecode bytes:", c.evm.bytecode.object.length / 2, "solc", solc.version());
