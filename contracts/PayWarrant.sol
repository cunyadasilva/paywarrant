// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

import {IERC20} from "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import {SafeERC20} from "@openzeppelin/contracts/token/ERC20/utils/SafeERC20.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {PayeeRegistry} from "./PayeeRegistry.sol";

/**
 * @title PayWarrant
 * @notice Exact-amount tUSD8 invoice settlement gated by a live Confirmation-of-Payee
 *         check. The invoice snapshots the payee identity at creation time; settlement
 *         fails if the registry handle, legal entity, or payout wallet changes.
 */
contract PayWarrant is ReentrancyGuard {
    using SafeERC20 for IERC20;

    struct Invoice {
        address payer;
        uint256 agentId;
        uint256 amount;
        bytes32 paymentRef;
        bytes32 expectedHandleHash;
        bytes32 expectedLegalHash;
        address expectedPayout;
        uint64 createdAt;
        uint64 dueAt;
        bool paid;
        bool cancelled;
    }

    uint8 public constant STATUS_BLOCKED = 0;
    uint8 public constant STATUS_READY = 1;

    bytes32 public constant REASON_READY = keccak256("READY");
    bytes32 public constant REASON_UNKNOWN_INVOICE = keccak256("UNKNOWN_INVOICE");
    bytes32 public constant REASON_PAID = keccak256("PAID");
    bytes32 public constant REASON_CANCELLED = keccak256("CANCELLED");
    bytes32 public constant REASON_EXPIRED = keccak256("EXPIRED");
    bytes32 public constant REASON_PAYEE_REVOKED = keccak256("PAYEE_REVOKED");
    bytes32 public constant REASON_HANDLE_CHANGED = keccak256("HANDLE_CHANGED");
    bytes32 public constant REASON_LEGAL_CHANGED = keccak256("LEGAL_CHANGED");
    bytes32 public constant REASON_PAYOUT_CHANGED = keccak256("PAYOUT_CHANGED");

    error ZeroAmount();
    error DueInPast();
    error UnknownInvoice(uint256 invoiceId);
    error NotPayer(uint256 invoiceId, address caller);
    error InvoiceAlreadyPaid(uint256 invoiceId);
    error InvoiceAlreadyCancelled(uint256 invoiceId);
    error PaymentNotReady(uint256 invoiceId, bytes32 reason);
    error PayeeRevoked(uint256 agentId);

    IERC20 public immutable token;
    PayeeRegistry public immutable registry;
    uint256 private _nextInvoiceId = 1;

    mapping(uint256 => Invoice) private _invoices;
    mapping(uint256 => bytes32) private _receipts;

    event InvoiceCreated(
        uint256 indexed invoiceId,
        address indexed payer,
        uint256 indexed agentId,
        uint256 amount,
        bytes32 paymentRef,
        uint64 dueAt
    );
    event InvoiceSettled(
        uint256 indexed invoiceId,
        address indexed payer,
        address indexed payout,
        uint256 amount,
        bytes32 receiptHash
    );
    event InvoiceCancelled(uint256 indexed invoiceId);

    constructor(IERC20 token_, PayeeRegistry registry_) {
        token = token_;
        registry = registry_;
    }

    function createInvoice(
        uint256 agentId,
        uint256 amount,
        bytes32 paymentRef,
        uint64 dueAt
    ) external returns (uint256 invoiceId) {
        if (amount == 0) revert ZeroAmount();
        if (dueAt <= block.timestamp) revert DueInPast();

        PayeeRegistry.Profile memory profile = registry.getProfile(agentId);
        if (profile.revoked) revert PayeeRevoked(agentId);

        invoiceId = _nextInvoiceId++;
        _invoices[invoiceId] = Invoice({
            payer: msg.sender,
            agentId: agentId,
            amount: amount,
            paymentRef: paymentRef,
            expectedHandleHash: profile.handleHash,
            expectedLegalHash: profile.legalEntityHash,
            expectedPayout: profile.payout,
            createdAt: uint64(block.timestamp),
            dueAt: dueAt,
            paid: false,
            cancelled: false
        });

        emit InvoiceCreated(invoiceId, msg.sender, agentId, amount, paymentRef, dueAt);
    }

    function preflight(uint256 invoiceId) external view returns (uint8 status, bytes32 reason) {
        return _preflight(invoiceId);
    }

    function payInvoice(uint256 invoiceId) external nonReentrant {
        Invoice storage invoice = _invoices[invoiceId];
        if (invoice.payer == address(0)) revert UnknownInvoice(invoiceId);
        if (invoice.payer != msg.sender) revert NotPayer(invoiceId, msg.sender);

        (uint8 status, bytes32 reason) = _preflight(invoiceId);
        if (status != STATUS_READY) revert PaymentNotReady(invoiceId, reason);

        invoice.paid = true;
        address payout = invoice.expectedPayout;
        uint256 amount = invoice.amount;
        token.safeTransferFrom(invoice.payer, payout, amount);

        bytes32 receipt = keccak256(
            abi.encode(
                block.chainid,
                address(this),
                invoiceId,
                invoice.payer,
                payout,
                invoice.agentId,
                amount,
                invoice.paymentRef,
                block.timestamp
            )
        );
        _receipts[invoiceId] = receipt;

        emit InvoiceSettled(invoiceId, invoice.payer, payout, amount, receipt);
    }

    function cancelInvoice(uint256 invoiceId) external {
        Invoice storage invoice = _invoices[invoiceId];
        if (invoice.payer == address(0)) revert UnknownInvoice(invoiceId);
        if (invoice.payer != msg.sender) revert NotPayer(invoiceId, msg.sender);
        if (invoice.paid) revert InvoiceAlreadyPaid(invoiceId);
        if (invoice.cancelled) revert InvoiceAlreadyCancelled(invoiceId);

        invoice.cancelled = true;
        emit InvoiceCancelled(invoiceId);
    }

    function getInvoice(uint256 invoiceId) external view returns (Invoice memory) {
        if (_invoices[invoiceId].payer == address(0)) revert UnknownInvoice(invoiceId);
        return _invoices[invoiceId];
    }

    function receiptHash(uint256 invoiceId) external view returns (bytes32) {
        return _receipts[invoiceId];
    }

    function nextInvoiceId() external view returns (uint256) {
        return _nextInvoiceId;
    }

    function _preflight(uint256 invoiceId) internal view returns (uint8 status, bytes32 reason) {
        Invoice storage invoice = _invoices[invoiceId];
        if (invoice.payer == address(0)) return (STATUS_BLOCKED, REASON_UNKNOWN_INVOICE);
        if (invoice.cancelled) return (STATUS_BLOCKED, REASON_CANCELLED);
        if (invoice.paid) return (STATUS_BLOCKED, REASON_PAID);
        if (block.timestamp > invoice.dueAt) return (STATUS_BLOCKED, REASON_EXPIRED);

        PayeeRegistry.Profile memory profile = registry.getProfile(invoice.agentId);
        if (profile.revoked) return (STATUS_BLOCKED, REASON_PAYEE_REVOKED);
        if (profile.handleHash != invoice.expectedHandleHash) {
            return (STATUS_BLOCKED, REASON_HANDLE_CHANGED);
        }
        if (profile.legalEntityHash != invoice.expectedLegalHash) {
            return (STATUS_BLOCKED, REASON_LEGAL_CHANGED);
        }
        if (profile.payout != invoice.expectedPayout) {
            return (STATUS_BLOCKED, REASON_PAYOUT_CHANGED);
        }
        return (STATUS_READY, REASON_READY);
    }
}
