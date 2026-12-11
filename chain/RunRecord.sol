// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// The record of every run. Entries can only be added, in an allowed order. There is no function that edits or removes one.
/// Big data is NOT stored here: only a hash and an IPFS CID of each entry's small JSON payload.
contract RunRecord {
    uint8 constant STARTED = 1;
    uint8 constant LOCKED = 2;
    uint8 constant ROWS_PICKED = 3;
    uint8 constant SEED_MADE = 4;
    uint8 constant LOG_PIECE = 5;
    uint8 constant CHECKPOINT = 6;
    uint8 constant FINISHED = 7;
    uint8 constant SUBMITTED = 8;
    uint8 constant VERDICT = 9;
    uint8 constant CHECKER_FAILED = 10;
    uint8 constant CLOSED = 11;
    uint8 constant DELETED = 12;

    address public immutable server;               // the only account that may write

    struct Run { bytes32 owner; bytes32 head; uint64 seq; uint8 kind; }
    mapping(bytes32 => Run) public runs;           // runId => state of the run (kind = its last entry)
    mapping(bytes32 => bool) public users;         // owner id (hash of the user's secret token) => allowed to Start
    mapping(bytes32 => bytes32) public openRun;    // owner id => the run that is still open, or 0
    mapping(bytes32 => bytes32[]) private runsOfOwner;

    event UserAdded(bytes32 indexed owner);
    event Entry(bytes32 indexed runId, uint64 seq, uint8 kind, bytes32 payloadHash, string cid, bytes32 head);

    constructor() { server = msg.sender; }
    modifier onlyServer() { require(msg.sender == server, "only the server"); _; }

    function addUser(bytes32 owner) external onlyServer {
        users[owner] = true;
        emit UserAdded(owner);
    }

    function runsOf(bytes32 owner) external view returns (bytes32[] memory) { return runsOfOwner[owner]; }

    /// Bit k of the answer is 1 when kind k may follow `from`.
    function nextMask(uint8 from) public pure returns (uint16) {
        uint16 loop = uint16(1) << LOG_PIECE | uint16(1) << CHECKPOINT | uint16(1) << FINISHED | uint16(1) << CLOSED;
        if (from == STARTED)        return uint16(1) << LOCKED | uint16(1) << CLOSED;
        if (from == LOCKED)         return uint16(1) << ROWS_PICKED | uint16(1) << CLOSED;
        if (from == ROWS_PICKED)    return uint16(1) << SEED_MADE | uint16(1) << CLOSED;
        if (from == SEED_MADE)      return uint16(1) << LOG_PIECE | uint16(1) << CLOSED;
        if (from == LOG_PIECE || from == CHECKPOINT) return loop;
        if (from == FINISHED)       return uint16(1) << SUBMITTED | uint16(1) << DELETED;
        if (from == SUBMITTED)      return uint16(1) << VERDICT | uint16(1) << CHECKER_FAILED;
        if (from == CHECKER_FAILED) return uint16(1) << VERDICT | uint16(1) << CHECKER_FAILED | uint16(1) << DELETED;
        if (from == VERDICT || from == CLOSED) return uint16(1) << DELETED;
        return 0;                                  // DELETED is the end
    }

    /// The first entry of a run. A user may have only one open run.
    function start(bytes32 runId, bytes32 owner, bytes32 payloadHash, string calldata cid) external onlyServer {
        require(users[owner], "unknown user");
        require(openRun[owner] == bytes32(0), "this user already has an open run");
        require(runs[runId].seq == 0, "run id already used");
        runs[runId].owner = owner;
        openRun[owner] = runId;
        runsOfOwner[owner].push(runId);
        _add(runId, STARTED, payloadHash, cid);
    }

    function append(bytes32 runId, uint8 kind, bytes32 payloadHash, string calldata cid) external onlyServer {
        Run storage r = runs[runId];
        require(r.seq > 0, "unknown run");
        require(kind >= 2 && kind <= 12, "bad kind");
        require(nextMask(r.kind) & (uint16(1) << kind) != 0, "this step is not allowed now");
        if ((kind == CLOSED || kind == VERDICT || kind == DELETED) && openRun[r.owner] == runId) openRun[r.owner] = bytes32(0);
        _add(runId, kind, payloadHash, cid);
    }

    function _add(bytes32 runId, uint8 kind, bytes32 payloadHash, string calldata cid) private {
        Run storage r = runs[runId];
        r.seq += 1;
        r.kind = kind;
        r.head = keccak256(abi.encodePacked(r.head, runId, r.seq, kind, payloadHash));
        emit Entry(runId, r.seq, kind, payloadHash, cid, r.head);
    }
}
