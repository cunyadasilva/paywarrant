// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {ERC721} from "@openzeppelin/contracts/token/ERC721/ERC721.sol";
import {ERC721URIStorage} from "@openzeppelin/contracts/token/ERC721/extensions/ERC721URIStorage.sol";
import {Ownable} from "@openzeppelin/contracts/access/Ownable.sol";

/**
 * @title PayeeRegistry
 * @notice ERC-8004-style payee identity registry expressed as ERC-721 identities.
 *         A payee is a business handle bound to a legal-entity hash and a payout wallet.
 *         PayWarrant invoices snapshot these fields and re-check them before settlement.
 */
contract PayeeRegistry is ERC721URIStorage, Ownable {
    struct Profile {
        string handle;
        bytes32 handleHash;
        bytes32 legalEntityHash;
        address payout;
        bool revoked;
        uint64 updatedAt;
    }

    bytes32 public constant REASON_OK = keccak256("OK");
    bytes32 public constant REASON_UNKNOWN_AGENT = keccak256("UNKNOWN_AGENT");
    bytes32 public constant REASON_HANDLE_MISMATCH = keccak256("HANDLE_MISMATCH");
    bytes32 public constant REASON_LEGAL_MISMATCH = keccak256("LEGAL_MISMATCH");
    bytes32 public constant REASON_PAYOUT_MISMATCH = keccak256("PAYOUT_MISMATCH");
    bytes32 public constant REASON_REVOKED = keccak256("REVOKED");

    error EmptyHandle();
    error InvalidHandle();
    error HandleTaken(bytes32 handleHash);
    error EmptyLegalEntityHash();
    error ZeroPayout();
    error UnknownAgent(uint256 agentId);
    error NotAgentOwner(uint256 agentId, address caller);

    uint256 private _nextAgentId = 1;
    mapping(uint256 => Profile) private _profiles;
    mapping(bytes32 => uint256) private _handleToAgent;

    event PayeeRegistered(
        uint256 indexed agentId,
        address indexed controller,
        string handle,
        bytes32 handleHash,
        bytes32 legalEntityHash,
        address payout
    );
    event PayeeUpdated(
        uint256 indexed agentId,
        string handle,
        bytes32 handleHash,
        bytes32 legalEntityHash,
        address payout
    );
    event PayeeRevoked(uint256 indexed agentId);
    event PayeeReinstated(uint256 indexed agentId);

    constructor() ERC721("PayWarrant Payee Identity", "PWID") Ownable(msg.sender) {}

    function registerPayee(
        string calldata handle,
        bytes32 legalEntityHash,
        address payout,
        string calldata uri
    ) external returns (uint256 agentId) {
        if (legalEntityHash == bytes32(0)) revert EmptyLegalEntityHash();
        if (payout == address(0)) revert ZeroPayout();
        (string memory normalized, bytes32 handleHash) = _normalizeHandle(handle);
        if (_handleToAgent[handleHash] != 0) revert HandleTaken(handleHash);

        agentId = _nextAgentId++;
        _profiles[agentId] = Profile({
            handle: normalized,
            handleHash: handleHash,
            legalEntityHash: legalEntityHash,
            payout: payout,
            revoked: false,
            updatedAt: uint64(block.timestamp)
        });
        _handleToAgent[handleHash] = agentId;
        _mint(msg.sender, agentId);
        _setTokenURI(agentId, uri);

        emit PayeeRegistered(agentId, msg.sender, normalized, handleHash, legalEntityHash, payout);
    }

    function updatePayee(
        uint256 agentId,
        string calldata handle,
        bytes32 legalEntityHash,
        address payout
    ) external {
        _requireAgentOwner(agentId);
        if (legalEntityHash == bytes32(0)) revert EmptyLegalEntityHash();
        if (payout == address(0)) revert ZeroPayout();
        (string memory normalized, bytes32 handleHash) = _normalizeHandle(handle);

        Profile storage profile = _profiles[agentId];
        if (profile.handleHash != handleHash) {
            uint256 existing = _handleToAgent[handleHash];
            if (existing != 0 && existing != agentId) revert HandleTaken(handleHash);
            delete _handleToAgent[profile.handleHash];
            _handleToAgent[handleHash] = agentId;
        }

        profile.handle = normalized;
        profile.handleHash = handleHash;
        profile.legalEntityHash = legalEntityHash;
        profile.payout = payout;
        profile.updatedAt = uint64(block.timestamp);

        emit PayeeUpdated(agentId, normalized, handleHash, legalEntityHash, payout);
    }

    function revokePayee(uint256 agentId) external {
        _requireAgentOwner(agentId);
        _profiles[agentId].revoked = true;
        _profiles[agentId].updatedAt = uint64(block.timestamp);
        emit PayeeRevoked(agentId);
    }

    function reinstatePayee(uint256 agentId) external {
        _requireAgentOwner(agentId);
        _profiles[agentId].revoked = false;
        _profiles[agentId].updatedAt = uint64(block.timestamp);
        emit PayeeReinstated(agentId);
    }

    function verifyPayee(
        uint256 agentId,
        bytes32 expectedHandleHash,
        bytes32 expectedLegalHash,
        address expectedPayout
    ) external view returns (bool ok, bytes32 reason) {
        if (_ownerOf(agentId) == address(0)) return (false, REASON_UNKNOWN_AGENT);
        Profile storage profile = _profiles[agentId];
        if (profile.revoked) return (false, REASON_REVOKED);
        if (profile.handleHash != expectedHandleHash) return (false, REASON_HANDLE_MISMATCH);
        if (profile.legalEntityHash != expectedLegalHash) return (false, REASON_LEGAL_MISMATCH);
        if (profile.payout != expectedPayout) return (false, REASON_PAYOUT_MISMATCH);
        return (true, REASON_OK);
    }

    function getProfile(uint256 agentId) external view returns (Profile memory) {
        if (_ownerOf(agentId) == address(0)) revert UnknownAgent(agentId);
        return _profiles[agentId];
    }

    function agentByHandle(string calldata handle) external view returns (uint256) {
        (, bytes32 handleHash) = _normalizeHandle(handle);
        return _handleToAgent[handleHash];
    }

    function nextAgentId() external view returns (uint256) {
        return _nextAgentId;
    }

    function _requireAgentOwner(uint256 agentId) internal view {
        address owner = _ownerOf(agentId);
        if (owner == address(0)) revert UnknownAgent(agentId);
        if (owner != msg.sender) revert NotAgentOwner(agentId, msg.sender);
    }

    function _normalizeHandle(string calldata handle)
        internal
        pure
        returns (string memory normalized, bytes32 handleHash)
    {
        bytes calldata raw = bytes(handle);
        if (raw.length < 3) revert EmptyHandle();
        if (raw.length > 48) revert InvalidHandle();

        bytes memory out = new bytes(raw.length);
        for (uint256 i = 0; i < raw.length; i++) {
            bytes1 c = raw[i];
            bool allowed = (c >= 0x61 && c <= 0x7a) || (c >= 0x30 && c <= 0x39) || c == 0x2e
                || c == 0x2d || c == 0x5f;
            if (!allowed) revert InvalidHandle();
            out[i] = c;
        }
        normalized = string(out);
        handleHash = keccak256(out);
    }
}
