import { enterpriseRequest } from "./client";
import type {
  AskResponse,
  HistoryItem,
  WorkConnectorsResponse,
  WorkResponse,
} from "../types";

export function runAsk(
  question: string,
  history: HistoryItem[] = [],
  clarifications: Record<string, string> = {},
): Promise<AskResponse> {
  return enterpriseRequest<AskResponse>("/ask", {
    method: "POST",
    body: JSON.stringify({ question, history, clarifications }),
  });
}

export function runWork(goal: string, history: HistoryItem[] = []): Promise<WorkResponse> {
  return enterpriseRequest<WorkResponse>("/work", {
    method: "POST",
    body: JSON.stringify({ goal, history }),
  });
}

export function fetchWorkConnectors(): Promise<WorkConnectorsResponse> {
  return enterpriseRequest<WorkConnectorsResponse>("/connectors");
}
