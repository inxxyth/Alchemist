import { enterpriseRequest } from "./client";
import type { ApprovalDecisionResponse, ApprovalsResponse } from "../types";

export function fetchApprovals(): Promise<ApprovalsResponse> {
  return enterpriseRequest<ApprovalsResponse>("/approvals");
}

export function approveApproval(
  approvalId: string,
  reason = "",
): Promise<ApprovalDecisionResponse> {
  return enterpriseRequest<ApprovalDecisionResponse>(
    `/approvals/${encodeURIComponent(approvalId)}/approve`,
    {
      method: "POST",
      body: JSON.stringify({ reason }),
    },
  );
}

export function rejectApproval(
  approvalId: string,
  reason: string,
): Promise<ApprovalDecisionResponse> {
  return enterpriseRequest<ApprovalDecisionResponse>(
    `/approvals/${encodeURIComponent(approvalId)}/reject`,
    {
      method: "POST",
      body: JSON.stringify({ reason }),
    },
  );
}

export function setApprovalDeferred(
  approvalId: string,
  deferred: boolean,
): Promise<ApprovalDecisionResponse> {
  return enterpriseRequest<ApprovalDecisionResponse>(
    `/approvals/${encodeURIComponent(approvalId)}/defer`,
    {
      method: "POST",
      body: JSON.stringify({ deferred }),
    },
  );
}
