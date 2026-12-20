// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// The constitution's versions, changed only by signed member votes. A member is a team, or a governance caucus.
/// The decision rule is fixed at deployment: the default (two thirds of the votes cast, with at least half the members
/// voting) or unanimous (every member votes yes; used for the two CCAI-derived caucuses, where any no or any missing
/// vote stops the proposal).
/// The constructor seeds the teams and version 1 in one transaction (the start is centralised: the deployer chooses them).
/// After that nobody has special power: there is no owner, no upgrade, no selfdestruct, and the team list never changes.
/// Teams sign; anyone may send the transaction (the server only relays and pays gas). The contract checks every signature.
/// The deployer is the immutable `server`, and the server may only call anchor(), which stores nothing and emits an event.
contract Governance {
    // what a proposal is: Proposed -> (Withdrawn | Rejected | Approved -> Activated)
    uint8 constant NONE = 0;
    uint8 constant PROPOSED = 1;
    uint8 constant WITHDRAWN = 2;
    uint8 constant REJECTED = 3;
    uint8 constant APPROVED = 4;
    uint8 constant ACTIVATED = 5;

    // stage(), for people and the website
    uint8 constant S_NONE = 0;
    uint8 constant S_DISCUSSION = 1;
    uint8 constant S_VOTING = 2;
    uint8 constant S_VOTING_ENDED = 3;     // waiting for finish()
    uint8 constant S_WITHDRAWN = 4;
    uint8 constant S_REJECTED = 5;
    uint8 constant S_APPROVED_WAITING = 6; // waiting for the activation delay
    uint8 constant S_APPROVED_READY = 7;   // waiting for activate()
    uint8 constant S_ACTIVATED = 8;

    bytes32 constant PROPOSE = keccak256("V-AIS/governance/propose");
    bytes32 constant VOTE = keccak256("V-AIS/governance/vote");
    bytes32 constant WITHDRAW = keccak256("V-AIS/governance/withdraw");
    // half the order of secp256k1: a signature with a larger s is the malleable twin of a valid one
    uint256 constant HALF_N = 0x7fffffffffffffffffffffffffffffff5d576e7357a4501ddfe92f46681b20a0;

    struct Version { bytes32 fileHash; string cid; uint256 proposalId; uint64 effectiveAt; }
    struct Proposal {
        address proposer; uint64 baseVersion; bytes32 fileHash; string cid;
        uint64 createdAt; uint64 votingStarts; uint64 votingEnds; uint64 approvedAt;
        uint32 yes; uint32 no; uint8 status;
    }

    address public immutable server;
    uint64 public immutable discussionSeconds;
    uint64 public immutable votingSeconds;
    uint64 public immutable activationDelay;
    bool public immutable unanimous;

    address[] private teamList;
    mapping(address => bool) public isTeam;
    uint256 public activeVersion;
    mapping(uint256 => Version) private versions;
    uint256 public proposalCount;
    mapping(uint256 => Proposal) private proposals;
    mapping(uint256 => mapping(address => uint8)) public voteOf;   // 0 not voted, 1 yes, 2 no
    mapping(address => uint256) public nonce;                     // per team, used by propose and withdraw
    uint256 public openProposal;                                  // 0: none open

    event VersionActivated(uint256 indexed version, uint256 indexed proposalId, bytes32 fileHash, string cid, uint64 effectiveAt);
    event Proposed(uint256 indexed proposalId, address indexed team, uint64 baseVersion, bytes32 fileHash, string cid,
                   uint64 votingStarts, uint64 votingEnds);
    event Voted(uint256 indexed proposalId, address indexed team, bool yes);
    event Withdrawn(uint256 indexed proposalId, address indexed team);
    event Finished(uint256 indexed proposalId, bool approved, uint32 yes, uint32 no);
    event Anchored(bytes32 indexed kind, bytes32 hash, string cid, uint64 at);

    constructor(address[] memory teams_, bytes32 v1Hash, string memory v1Cid, uint64 discussion, uint64 voting, uint64 delay,
                bool unanimous_) {
        if (unanimous_) require(teams_.length >= 1 && teams_.length <= 50, "1 to 50 members");
        else require(teams_.length >= 3 && teams_.length <= 50, "3 to 50 teams");
        require(v1Hash != bytes32(0) && bytes(v1Cid).length > 0, "version 1 is missing");
        require(discussion > 0 && voting > 0, "durations must be above 0");
        for (uint256 i = 0; i < teams_.length; i++) {
            require(teams_[i] != address(0), "zero address");
            require(!isTeam[teams_[i]], "team listed twice");
            isTeam[teams_[i]] = true;
            teamList.push(teams_[i]);
        }
        server = msg.sender;
        discussionSeconds = discussion;
        votingSeconds = voting;
        activationDelay = delay;
        unanimous = unanimous_;
        activeVersion = 1;
        versions[1] = Version(v1Hash, v1Cid, 0, uint64(block.timestamp));
        emit VersionActivated(1, 0, v1Hash, v1Cid, uint64(block.timestamp));
    }

    // ---------- signatures ----------
    function _signer(bytes32 digest, bytes calldata sig) internal pure returns (address) {
        require(sig.length == 65, "signature must be 65 bytes");
        bytes32 r = bytes32(sig[0:32]);
        bytes32 s = bytes32(sig[32:64]);
        uint8 v = uint8(sig[64]);
        require(v == 27 || v == 28, "bad signature v");
        require(uint256(s) <= HALF_N, "malleable signature");
        bytes32 signed = keccak256(abi.encodePacked("\x19Ethereum Signed Message:\n32", digest));
        address who = ecrecover(signed, v, r, s);
        require(who != address(0), "bad signature");
        return who;
    }

    function _team(bytes32 digest, address team, bytes calldata sig) internal view {
        require(isTeam[team], "not a team");
        require(_signer(digest, sig) == team, "signature is not from this team");
    }

    function proposeDigest(address team, uint256 teamNonce, uint64 baseVersion, bytes32 fileHash, string memory cid)
        public view returns (bytes32) {
        return keccak256(abi.encode(PROPOSE, address(this), block.chainid, team, teamNonce, baseVersion, fileHash,
                                    keccak256(bytes(cid))));
    }

    function voteDigest(address team, uint256 proposalId, bool yes, bytes32 fileHash) public view returns (bytes32) {
        return keccak256(abi.encode(VOTE, address(this), block.chainid, team, proposalId, yes, fileHash));
    }

    function withdrawDigest(address team, uint256 teamNonce, uint256 proposalId) public view returns (bytes32) {
        return keccak256(abi.encode(WITHDRAW, address(this), block.chainid, team, teamNonce, proposalId));
    }

    // ---------- the three signed actions ----------
    function propose(uint64 baseVersion, bytes32 fileHash, string calldata cid, address team, bytes calldata sig)
        external returns (uint256 id) {
        _team(proposeDigest(team, nonce[team], baseVersion, fileHash, cid), team, sig);
        require(openProposal == 0, "another proposal is open");
        require(baseVersion == activeVersion, "the proposal is not based on the active version");
        require(fileHash != bytes32(0) && bytes(cid).length > 0, "file is missing");
        nonce[team] += 1;
        id = ++proposalCount;
        uint64 start = uint64(block.timestamp) + discussionSeconds;
        proposals[id] = Proposal(team, baseVersion, fileHash, cid, uint64(block.timestamp), start, start + votingSeconds,
                                 0, 0, 0, PROPOSED);
        openProposal = id;
        emit Proposed(id, team, baseVersion, fileHash, cid, start, start + votingSeconds);
    }

    function vote(uint256 proposalId, bool yes, address team, bytes calldata sig) external {
        Proposal storage p = proposals[proposalId];
        require(p.status == PROPOSED, "the proposal is not open for votes");
        _team(voteDigest(team, proposalId, yes, p.fileHash), team, sig);
        require(block.timestamp >= p.votingStarts && block.timestamp < p.votingEnds, "outside the voting window");
        require(voteOf[proposalId][team] == 0, "this team already voted");
        voteOf[proposalId][team] = yes ? 1 : 2;
        if (yes) p.yes += 1; else p.no += 1;
        emit Voted(proposalId, team, yes);
    }

    function withdraw(uint256 proposalId, address team, bytes calldata sig) external {
        Proposal storage p = proposals[proposalId];
        require(p.status == PROPOSED, "the proposal is not open");
        _team(withdrawDigest(team, nonce[team], proposalId), team, sig);
        require(team == p.proposer, "only the proposer may withdraw");
        require(block.timestamp < p.votingStarts, "voting has started");
        nonce[team] += 1;
        p.status = WITHDRAWN;
        openProposal = 0;
        emit Withdrawn(proposalId, team);
    }

    // ---------- anyone, when due ----------
    function finish(uint256 proposalId) external {
        Proposal storage p = proposals[proposalId];
        require(p.status == PROPOSED, "the proposal is not open");
        require(block.timestamp >= p.votingEnds, "voting has not ended");
        uint256 cast = uint256(p.yes) + uint256(p.no);
        bool approved;
        if (unanimous) approved = uint256(p.yes) == teamList.length;
        else approved = cast * 2 >= teamList.length && cast > 0 && uint256(p.yes) * 3 >= cast * 2;
        if (approved) {
            p.status = APPROVED;
            p.approvedAt = uint64(block.timestamp);
        } else {
            p.status = REJECTED;
            openProposal = 0;
        }
        emit Finished(proposalId, approved, p.yes, p.no);
    }

    function activate(uint256 proposalId) external {
        Proposal storage p = proposals[proposalId];
        require(p.status == APPROVED, "the proposal is not approved");
        require(block.timestamp >= uint256(p.approvedAt) + activationDelay, "the activation delay has not passed");
        p.status = ACTIVATED;
        openProposal = 0;
        uint256 n = ++activeVersion;
        versions[n] = Version(p.fileHash, p.cid, proposalId, uint64(block.timestamp));
        emit VersionActivated(n, proposalId, p.fileHash, p.cid, uint64(block.timestamp));
    }

    // ---------- the server's only power ----------
    function anchor(bytes32 kind, bytes32 hash, string calldata cid) external {
        require(msg.sender == server, "only the server may anchor");
        emit Anchored(kind, hash, cid, uint64(block.timestamp));
    }

    // ---------- views ----------
    function getVersion(uint256 n) external view returns (bytes32 fileHash, string memory cid, uint256 proposalId, uint64 effectiveAt) {
        require(n >= 1 && n <= activeVersion, "no such version");
        Version storage v = versions[n];
        return (v.fileHash, v.cid, v.proposalId, v.effectiveAt);
    }

    function getProposal(uint256 id) external view returns (Proposal memory) {
        require(id >= 1 && id <= proposalCount, "no such proposal");
        return proposals[id];
    }

    function stage(uint256 id) external view returns (uint8) {
        if (id == 0 || id > proposalCount) return S_NONE;
        Proposal storage p = proposals[id];
        if (p.status == WITHDRAWN) return S_WITHDRAWN;
        if (p.status == REJECTED) return S_REJECTED;
        if (p.status == ACTIVATED) return S_ACTIVATED;
        if (p.status == APPROVED)
            return block.timestamp >= uint256(p.approvedAt) + activationDelay ? S_APPROVED_READY : S_APPROVED_WAITING;
        if (block.timestamp < p.votingStarts) return S_DISCUSSION;
        if (block.timestamp < p.votingEnds) return S_VOTING;
        return S_VOTING_ENDED;
    }

    function teams() external view returns (address[] memory) {
        return teamList;
    }

    function teamCount() external view returns (uint256) {
        return teamList.length;
    }
}
