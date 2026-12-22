// node compile_governance.js  ->  build/Governance.json {abi, bytecode}   (same compiler settings as compile.js)
const solc = require("solc"), fs = require("fs");
const input = { language: "Solidity", sources: { "Governance.sol": { content: fs.readFileSync("Governance.sol", "utf8") } },
  settings: { evmVersion: "paris", optimizer: { enabled: true, runs: 200 }, outputSelection: { "*": { "*": ["abi", "evm.bytecode.object"] } } } };
const out = JSON.parse(solc.compile(JSON.stringify(input)));
const errs = (out.errors || []).filter(e => e.severity === "error");
(out.errors || []).forEach(e => console.log(e.severity + ": " + e.formattedMessage));
if (errs.length) process.exit(1);
const c = out.contracts["Governance.sol"].Governance;
fs.mkdirSync("build", { recursive: true });
fs.writeFileSync("build/Governance.json", JSON.stringify({ abi: c.abi, bytecode: "0x" + c.evm.bytecode.object, solc: solc.version() }, null, 1));
console.log("compiled, bytecode bytes:", c.evm.bytecode.object.length / 2, "solc", solc.version());
